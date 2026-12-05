import importlib
import sys
import types


def test_scan_symbol_missing_allow_is_fail_closed(monkeypatch, capsys):
    fake_alpha = types.SimpleNamespace(
        DEFENSE_ENABLED=True,
        get_technical_decision=lambda symbol, equity, positions: {
            "side": "LONG",
            "confidence": 80,
        },
    )

    class FakeKernel:
        def load_exchange_info(self, symbols):
            return None

        def balance_usdt(self):
            return 1000.0

        def book(self, *args, **kwargs):
            raise AssertionError("book must not be queried when allow is missing")

        def open_market(self, *args, **kwargs):
            raise AssertionError("no order may be sent when allow is missing")

    fake_kernel = types.SimpleNamespace(
        LiveKernel=lambda *a, **k: FakeKernel(),
        load_env=lambda: {},
        CircuitBreaker=lambda: None,
    )
    monkeypatch.setitem(sys.modules, "alpha_core", fake_alpha)
    monkeypatch.setitem(sys.modules, "live.kernel", fake_kernel)
    sys.modules.pop("sovereign_parliament_engine", None)

    mod = importlib.import_module("sovereign_parliament_engine")
    mod.scan_symbol("BTCUSDT")

    output = capsys.readouterr()
    combined = output.out + output.err
    assert "allow=False" in combined
    assert "side=LONG" in combined
    assert mod._decision_log[0]["opened"] is False
    assert mod._decision_log[0]["allow"] is False
    assert mod._decision_log[0]["side"] == "LONG"
