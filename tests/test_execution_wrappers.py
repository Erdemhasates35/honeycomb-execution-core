import io
import json

import pytest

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


def test_open_wrapper_propagates_guard_failure_without_raw_fallback():
    kernel = FailingKernel()
    with pytest.raises(RuntimeError, match="mutation guard denied"):
        wrappers.safe_open_market(kernel, "BTCUSDT", "LONG", 0.01, 3, 1.0, 0.5, 100)
    assert kernel.market_order_called is False


def test_close_wrapper_propagates_fill_failure_without_raw_fallback():
    kernel = FailingKernel()
    with pytest.raises(RuntimeError, match="fill reconciliation denied"):
        wrappers.safe_close_market(kernel, "BTCUSDT", "LONG", 0.01)
    assert kernel.market_order_called is False


def test_price_fallback_uses_selected_testnet_endpoint(monkeypatch):
    class Kernel:
        venue = "usdt"
        v = {"rest": "https://demo-fapi.binance.com"}

        def mark(self, symbol):
            raise RuntimeError("mark unavailable")

    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        return io.BytesIO(json.dumps({"price": "123.45"}).encode())

    monkeypatch.setattr(wrappers.urllib.request, "urlopen", fake_urlopen)
    assert wrappers.get_live_price(Kernel(), "btcusdt") == 123.45
    assert seen["url"].startswith("https://demo-fapi.binance.com/fapi/v1/ticker/price?")


def test_price_fallback_never_invents_mainnet_base_url(monkeypatch):
    class Kernel:
        venue = "usdt"
        v = {}

        def mark(self, symbol):
            raise RuntimeError("mark unavailable")

    def forbidden_urlopen(*args, **kwargs):
        raise AssertionError("network must not be called without selected base URL")

    monkeypatch.setattr(wrappers.urllib.request, "urlopen", forbidden_urlopen)
    assert wrappers.get_live_price(Kernel(), "BTCUSDT") == 0.0


def test_legacy_quantity_fallback_is_disabled():
    with pytest.raises(RuntimeError, match="Legacy auto-quantity fallback is disabled"):
        wrappers.legacy_auto_qty_disabled({}, object(), "BTCUSDT")
