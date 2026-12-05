import unittest
from unittest.mock import patch

from live.kernel import LiveKernel


class AlgoOrderContractTests(unittest.TestCase):
    def make_kernel(self, venue="usdt"):
        env = {
            "EXECUTION_MODE": "TESTNET",
            "TESTNET_ARMED": "1",
            "LIVE_ARMED": "0",
            "BINANCE_TESTNET_API_KEY": "test-key",
            "BINANCE_TESTNET_API_SECRET": "test-secret",
        }
        with patch.object(LiveKernel, "sync_time", lambda self: None):
            return LiveKernel(venue=venue, env=env)

    def test_protection_uses_algo_endpoint_and_tick_aligned_trigger_prices(self):
        kernel = self.make_kernel()
        calls = []
        kernel.position_mode = lambda: False
        kernel.get_filters = lambda symbol: {"tickSize": 0.01}

        def fake_http(method, path, params=None, **kwargs):
            calls.append((method, path, params or {}, kwargs))
            return {"algoId": len(calls), "algoStatus": "NEW"}

        kernel._http = fake_http
        result = kernel.place_protect("BTCUSDT", "LONG", 100.0, 102.009, 98.009, "LONG")

        self.assertEqual(len(result), 2)
        self.assertEqual([item[1] for item in calls], ["/fapi/v1/algoOrder", "/fapi/v1/algoOrder"])
        self.assertEqual(calls[0][2]["algoType"], "CONDITIONAL")
        self.assertEqual(calls[0][2]["type"], "TAKE_PROFIT_MARKET")
        self.assertEqual(calls[0][2]["triggerPrice"], "102.00")
        self.assertEqual(calls[1][2]["type"], "STOP_MARKET")
        self.assertEqual(calls[1][2]["triggerPrice"], "98.01")
        self.assertEqual(calls[0][2]["closePosition"], "true")
        self.assertEqual(calls[0][2]["workingType"], "MARK_PRICE")
        self.assertNotIn("stopPrice", calls[0][2])
        self.assertNotIn("positionSide", calls[0][2])
        self.assertEqual(result[0]["algoId"], 1)

    def test_hedge_mode_protection_includes_position_side(self):
        kernel = self.make_kernel()
        calls = []
        kernel.position_mode = lambda: True
        kernel.get_filters = lambda symbol: {"tickSize": 0.01}

        def fake_http(method, path, params=None, **kwargs):
            calls.append(params or {})
            return {"algoId": len(calls), "algoStatus": "NEW"}

        kernel._http = fake_http
        kernel.place_protect("BTCUSDT", "SHORT", 100.0, 98.0, 102.0, "SHORT")
        self.assertEqual(calls[0]["positionSide"], "SHORT")
        self.assertEqual(calls[1]["positionSide"], "SHORT")

    def test_protection_rejects_unknown_position_mode(self):
        kernel = self.make_kernel()
        kernel.position_mode = lambda: None
        kernel.get_filters = lambda symbol: {"tickSize": 0.01}
        with self.assertRaisesRegex(RuntimeError, "position mode is unknown"):
            kernel.place_protect("BTCUSDT", "LONG", 100.0, 102.0, 98.0, "LONG")

    def test_cancel_all_cancels_regular_and_algo_orders(self):
        kernel = self.make_kernel()
        calls = []

        def fake_http(method, path, params=None, **kwargs):
            calls.append((method, path, params or {}))
            return {"code": 200}

        kernel._http = fake_http
        result = kernel.cancel_all("BTCUSDT")
        self.assertEqual(calls[0], ("DELETE", "/fapi/v1/allOpenOrders", {"symbol": "BTCUSDT"}))
        self.assertEqual(calls[1], ("DELETE", "/fapi/v1/algoOpenOrders", {"symbol": "BTCUSDT"}))
        self.assertIn("conditional", result)

    def test_resolve_algo_fill_uses_actual_order_id_without_cancelling_open_order(self):
        kernel = self.make_kernel()
        calls = []

        def fake_http(method, path, params=None, **kwargs):
            calls.append((method, path, params or {}))
            if path == "/fapi/v1/algoOrder":
                return {"algoId": 44, "algoStatus": "TRIGGERED", "actualOrderId": "9001"}
            return {"status": "NEW", "executedQty": "0"}

        kernel._http = fake_http
        result = kernel.resolve_algo_fill("BTCUSDT", 44)
        self.assertTrue(result["triggered"])
        self.assertFalse(result["filled"])
        self.assertEqual(result["actualOrderId"], "9001")
        self.assertEqual(calls[1][1], "/fapi/v1/order")

    def test_resolve_algo_fill_reconciles_terminal_fill(self):
        kernel = self.make_kernel()
        kernel.resolve_fill = lambda symbol, order_id: {"orderId": order_id, "executedQty": 0.01}

        def fake_http(method, path, params=None, **kwargs):
            if path == "/fapi/v1/algoOrder":
                return {"algoId": 44, "algoStatus": "FINISHED", "actualOrderId": "9001"}
            return {"status": "FILLED", "executedQty": "0.01"}

        kernel._http = fake_http
        result = kernel.resolve_algo_fill("BTCUSDT", 44)
        self.assertTrue(result["filled"])
        self.assertEqual(result["fill"]["orderId"], "9001")

    def test_exchange_info_failure_blocks_filter_lookup(self):
        kernel = self.make_kernel()

        def fail_http(*args, **kwargs):
            raise OSError("network unavailable")

        kernel._http = fail_http
        with self.assertRaisesRegex(RuntimeError, "exchangeInfo unavailable"):
            kernel.get_filters("BTCUSDT")

    def test_unknown_symbol_blocks_filter_lookup(self):
        kernel = self.make_kernel()
        kernel._http = lambda *args, **kwargs: {"symbols": []}
        with self.assertRaisesRegex(ValueError, "absent from Binance exchangeInfo"):
            kernel.get_filters("NOTREALUSDT")

    def test_decimal_quantity_rounding_uses_market_step(self):
        kernel = self.make_kernel()
        self.assertEqual(kernel.round_step(0.39, 0.1), 0.3)

    def test_usdt_and_coin_algo_paths_are_configured(self):
        usdt = self.make_kernel("usdt")
        coin = self.make_kernel("coin")
        self.assertEqual(usdt.v["algoOrder"], "/fapi/v1/algoOrder")
        self.assertEqual(usdt.v["allAlgoOpen"], "/fapi/v1/algoOpenOrders")
        self.assertEqual(coin.v["algoOrder"], "/dapi/v1/algoOrder")
        self.assertEqual(coin.v["allAlgoOpen"], "/dapi/v1/algoOpenOrders")


if __name__ == "__main__":
    unittest.main()
