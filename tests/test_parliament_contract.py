import importlib
import sys
import types


def test_scan_symbol_missing_allow_is_fail_closed(monkeypatch):
    class FakeKernel:
        def __init__(self, *args, **kwargs):
            self.v = {"rest": "https://invalid.local"}
        def load_exchange_info(self, symbols):
            return {}
        def _http(self, *args, **kwargs):
            return [{"asset": "USDT", "balance": "100"}]
        def balance_usdt(self):
            return 100.0

    fake_alpha = types.SimpleNamespace(
        get_technical_decision=lambda *args: {
            "allow": False,
            "side": "LONG",
            "confidence": 80.0,
            "defense": 0,
            "regime": "DEATH",
            "atr_pct": 0.01,
            "tech_score": 0.0,
        },
    )
    fake_kernel = types.SimpleNamespace(LiveKernel=FakeKernel)
    monkeypatch.setitem(sys.modules, "alpha_core", fake_alpha)
    monkeypatch.setitem(sys.modules, "live.kernel", fake_kernel)
    monkeypatch.delitem(sys.modules, "sovereign_parliament_engine", raising=False)

    mod = importlib.import_module("sovereign_parliament_engine")
    try:
        mod.scan_symbol("BTCUSDT")
        decision = mod._decision_log[0]
        assert decision["symbol"] == "BTCUSDT"
        assert decision["opened"] is False
        assert "Piyasa çok durgun" in decision["reason"]
        assert "BTCUSDT" not in mod._open_meta
    finally:
        sys.modules.pop("sovereign_parliament_engine", None)
