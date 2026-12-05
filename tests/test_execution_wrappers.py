import io
import json
import unittest
from unittest.mock import patch

from live import execution_wrappers as wrappers


class FailingKernel:
    def __init__(self):
        self.market_order_called = False

    def open_market(self, *args, **kwargs):
        raise RuntimeError("mutation guard denied")

    def close_market(self, *args, **kwargs):
        raise RuntimeError("fill reconciliation denied")

    def market_order(self, *args, **kwargs):
        self.market_order_called = True
        return {"orderId": 1}


class ExecutionWrapperTests(unittest.TestCase):
    def test_open_wrapper_propagates_guard_failure_without_raw_fallback(self):
        kernel = FailingKernel()
        with self.assertRaisesRegex(RuntimeError, "mutation guard denied"):
            wrappers.safe_open_market(kernel, "BTCUSDT", "LONG", 0.01, 3, 1.0, 0.5, 100)
        self.assertFalse(kernel.market_order_called)

    def test_close_wrapper_propagates_fill_failure_without_raw_fallback(self):
        kernel = FailingKernel()
        with self.assertRaisesRegex(RuntimeError, "fill reconciliation denied"):
            wrappers.safe_close_market(kernel, "BTCUSDT", "LONG", 0.01)
        self.assertFalse(kernel.market_order_called)

    def test_price_fallback_uses_selected_testnet_endpoint(self):
        class Kernel:
            venue = "usdt"
            v = {"rest": "https://demo-fapi.binance.com"}

            def mark(self, symbol):
                raise RuntimeError("mark unavailable")

        seen = {}

        def fake_urlopen(request, timeout):
            seen["url"] = request.full_url
            return io.BytesIO(json.dumps({"price": "123.45"}).encode())

        with patch.object(wrappers.urllib.request, "urlopen", side_effect=fake_urlopen):
            self.assertEqual(wrappers.get_live_price(Kernel(), "btcusdt"), 123.45)
        self.assertTrue(seen["url"].startswith("https://demo-fapi.binance.com/fapi/v1/ticker/price?"))

    def test_price_fallback_never_invents_mainnet_base_url(self):
        class Kernel:
            venue = "usdt"
            v = {}

            def mark(self, symbol):
                raise RuntimeError("mark unavailable")

        with patch.object(wrappers.urllib.request, "urlopen") as urlopen:
            with self.assertRaisesRegex(RuntimeError, "no valid Binance REST base URL"):
                wrappers.get_live_price(Kernel(), "BTCUSDT")
            urlopen.assert_not_called()

    def test_legacy_quantity_fallback_is_disabled(self):
        with self.assertRaisesRegex(RuntimeError, "Legacy auto-quantity fallback is disabled"):
            wrappers.legacy_auto_qty_disabled({}, object(), "BTCUSDT")


if __name__ == "__main__":
    unittest.main()
