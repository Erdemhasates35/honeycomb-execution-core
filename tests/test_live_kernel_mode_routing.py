import pytest

from live.kernel import LiveKernel, VENUES


def make_kernel(monkeypatch, env, venue="usdt", **kwargs):
    monkeypatch.setattr(LiveKernel, "sync_time", lambda self: None)
    return LiveKernel(venue=venue, env=env, **kwargs)


def test_testnet_uses_demo_endpoint_and_testnet_credentials(monkeypatch):
    env = {
        "EXECUTION_MODE": "TESTNET",
        "TESTNET_ARMED": "1",
        "LIVE_ARMED": "0",
        "BINANCE_TESTNET_API_KEY": "testnet-key",
        "BINANCE_TESTNET_API_SECRET": "testnet-secret",
    }
    kernel = make_kernel(monkeypatch, env)
    assert kernel.mode == "TESTNET"
    assert kernel.v["rest"] == "https://demo-fapi.binance.com"
    assert kernel.key == "testnet-key"
    assert kernel.secret == b"testnet-secret"
    assert VENUES["usdt"]["rest"] == "https://fapi.binance.com"
    assert kernel._assert_mutation_authorized("POST", True) is None


def test_coin_testnet_uses_coin_demo_endpoint(monkeypatch):
    env = {
        "EXECUTION_MODE": "TESTNET",
        "TESTNET_ARMED": "1",
        "BINANCE_TESTNET_API_KEY": "testnet-key",
        "BINANCE_TESTNET_API_SECRET": "testnet-secret",
    }
    kernel = make_kernel(monkeypatch, env, venue="coin")
    assert kernel.v["rest"] == "https://demo-dapi.binance.com"


def test_testnet_does_not_fall_back_to_live_credentials(monkeypatch):
    env = {
        "EXECUTION_MODE": "TESTNET",
        "TESTNET_ARMED": "1",
        "LIVE_ARMED": "1",
        "BINANCE_API_KEY": "production-key",
        "BINANCE_API_SECRET": "production-secret",
    }
    with pytest.raises(RuntimeError, match="TESTNET requires"):
        make_kernel(monkeypatch, env)


def test_testnet_rejects_mainnet_endpoint_override(monkeypatch):
    env = {
        "EXECUTION_MODE": "TESTNET",
        "TESTNET_ARMED": "1",
        "BINANCE_TESTNET_API_KEY": "testnet-key",
        "BINANCE_TESTNET_API_SECRET": "testnet-secret",
        "BINANCE_TESTNET_URL": "https://fapi.binance.com",
    }
    with pytest.raises(ValueError, match="non-testnet"):
        make_kernel(monkeypatch, env)


def test_testnet_arm_is_independent_of_live_arm(monkeypatch):
    env = {
        "EXECUTION_MODE": "TESTNET",
        "TESTNET_ARMED": "0",
        "LIVE_ARMED": "1",
        "BINANCE_TESTNET_API_KEY": "testnet-key",
        "BINANCE_TESTNET_API_SECRET": "testnet-secret",
    }
    kernel = make_kernel(monkeypatch, env)
    with pytest.raises(RuntimeError, match="TESTNET_ARMED"):
        kernel._assert_mutation_authorized("POST", True)


def test_live_uses_production_endpoint_and_live_arm(monkeypatch):
    env = {
        "EXECUTION_MODE": "LIVE",
        "LIVE_ARMED": "1",
        "TESTNET_ARMED": "0",
        "BINANCE_API_KEY": "production-key",
        "BINANCE_API_SECRET": "production-secret",
    }
    kernel = make_kernel(monkeypatch, env)
    assert kernel.mode == "LIVE"
    assert kernel.v["rest"] == "https://fapi.binance.com"
    assert kernel.key == "production-key"
    assert kernel.secret == b"production-secret"
    assert kernel._assert_mutation_authorized("POST", True) is None


def test_live_cannot_be_armed_by_testnet_flag(monkeypatch):
    env = {
        "EXECUTION_MODE": "LIVE",
        "LIVE_ARMED": "0",
        "TESTNET_ARMED": "1",
        "BINANCE_API_KEY": "production-key",
        "BINANCE_API_SECRET": "production-secret",
    }
    kernel = make_kernel(monkeypatch, env)
    with pytest.raises(RuntimeError, match="LIVE_ARMED"):
        kernel._assert_mutation_authorized("POST", True)


def test_paper_mode_never_mutates_even_if_live_arm_is_set(monkeypatch):
    env = {
        "EXECUTION_MODE": "PAPER",
        "LIVE_ARMED": "1",
        "BINANCE_API_KEY": "production-key",
        "BINANCE_API_SECRET": "production-secret",
    }
    kernel = make_kernel(monkeypatch, env)
    with pytest.raises(RuntimeError, match="disabled"):
        kernel._assert_mutation_authorized("POST", True)


def test_signed_request_without_credentials_fails_before_network(monkeypatch):
    kernel = make_kernel(monkeypatch, {"EXECUTION_MODE": "PAPER"})
    with pytest.raises(RuntimeError, match="require credentials"):
        kernel._http("GET", "/fapi/v2/balance", {}, signed=True)


def test_testnet_rejects_explicit_production_key_override(monkeypatch):
    env = {
        "EXECUTION_MODE": "TESTNET",
        "TESTNET_ARMED": "1",
        "BINANCE_TESTNET_API_KEY": "testnet-key",
        "BINANCE_TESTNET_API_SECRET": "testnet-secret",
    }
    with pytest.raises(RuntimeError, match="does not match TESTNET"):
        make_kernel(monkeypatch, env, api_key="production-key")
