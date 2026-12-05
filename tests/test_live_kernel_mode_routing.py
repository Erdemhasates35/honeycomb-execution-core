import unittest
from unittest.mock import patch

from live.kernel import LiveKernel, VENUES


class LiveKernelModeRoutingTests(unittest.TestCase):
    def make_kernel(self, env, venue="usdt", **kwargs):
        with patch.object(LiveKernel, "sync_time", lambda self: None):
            return LiveKernel(venue=venue, env=env, **kwargs)

    def test_testnet_uses_demo_endpoint_and_testnet_credentials(self):
        env = {
            "EXECUTION_MODE": "TESTNET", "TESTNET_ARMED": "1", "LIVE_ARMED": "0",
            "BINANCE_TESTNET_API_KEY": "testnet-key",
            "BINANCE_TESTNET_API_SECRET": "testnet-secret",
        }
        kernel = self.make_kernel(env)
        self.assertEqual(kernel.mode, "TESTNET")
        self.assertEqual(kernel.v["rest"], "https://demo-fapi.binance.com")
        self.assertEqual(kernel.key, "testnet-key")
        self.assertEqual(kernel.secret, b"testnet-secret")
        self.assertEqual(VENUES["usdt"]["rest"], "https://fapi.binance.com")
        self.assertIsNone(kernel._assert_mutation_authorized("POST", True))

    def test_coin_testnet_uses_coin_demo_endpoint(self):
        env = {
            "EXECUTION_MODE": "TESTNET", "TESTNET_ARMED": "1",
            "BINANCE_TESTNET_API_KEY": "testnet-key",
            "BINANCE_TESTNET_API_SECRET": "testnet-secret",
        }
        kernel = self.make_kernel(env, venue="coin")
        self.assertEqual(kernel.v["rest"], "https://demo-dapi.binance.com")

    def test_testnet_does_not_fall_back_to_live_credentials(self):
        env = {
            "EXECUTION_MODE": "TESTNET", "TESTNET_ARMED": "1", "LIVE_ARMED": "1",
            "BINANCE_API_KEY": "production-key", "BINANCE_API_SECRET": "production-secret",
        }
        with self.assertRaisesRegex(RuntimeError, "TESTNET requires"):
            self.make_kernel(env)

    def test_testnet_rejects_mainnet_endpoint_override(self):
        env = {
            "EXECUTION_MODE": "TESTNET", "TESTNET_ARMED": "1",
            "BINANCE_TESTNET_API_KEY": "testnet-key",
            "BINANCE_TESTNET_API_SECRET": "testnet-secret",
            "BINANCE_TESTNET_URL": "https://fapi.binance.com",
        }
        with self.assertRaisesRegex(ValueError, "non-testnet"):
            self.make_kernel(env)

    def test_testnet_arm_is_independent_of_live_arm(self):
        env = {
            "EXECUTION_MODE": "TESTNET", "TESTNET_ARMED": "0", "LIVE_ARMED": "1",
            "BINANCE_TESTNET_API_KEY": "testnet-key",
            "BINANCE_TESTNET_API_SECRET": "testnet-secret",
        }
        kernel = self.make_kernel(env)
        with self.assertRaisesRegex(RuntimeError, "TESTNET_ARMED"):
            kernel._assert_mutation_authorized("POST", True)

    def test_live_uses_production_endpoint_and_live_arm(self):
        env = {
            "EXECUTION_MODE": "LIVE", "LIVE_ARMED": "1", "TESTNET_ARMED": "0",
            "BINANCE_API_KEY": "production-key", "BINANCE_API_SECRET": "production-secret",
        }
        kernel = self.make_kernel(env)
        self.assertEqual(kernel.mode, "LIVE")
        self.assertEqual(kernel.v["rest"], "https://fapi.binance.com")
        self.assertEqual(kernel.key, "production-key")
        self.assertEqual(kernel.secret, b"production-secret")
        self.assertIsNone(kernel._assert_mutation_authorized("POST", True))

    def test_live_cannot_be_armed_by_testnet_flag(self):
        env = {
            "EXECUTION_MODE": "LIVE", "LIVE_ARMED": "0", "TESTNET_ARMED": "1",
            "BINANCE_API_KEY": "production-key", "BINANCE_API_SECRET": "production-secret",
        }
        kernel = self.make_kernel(env)
        with self.assertRaisesRegex(RuntimeError, "LIVE_ARMED"):
            kernel._assert_mutation_authorized("POST", True)

    def test_live_rejects_testnet_endpoint(self):
        env = {
            "EXECUTION_MODE": "LIVE", "LIVE_ARMED": "1",
            "BINANCE_API_KEY": "production-key", "BINANCE_API_SECRET": "production-secret",
            "BINANCE_BASE_URL": "https://demo-fapi.binance.com",
        }
        with self.assertRaisesRegex(ValueError, "official Binance host"):
            self.make_kernel(env)

    def test_live_rejects_non_binance_endpoint(self):
        env = {
            "EXECUTION_MODE": "LIVE", "LIVE_ARMED": "1",
            "BINANCE_API_KEY": "production-key", "BINANCE_API_SECRET": "production-secret",
            "BINANCE_BASE_URL": "https://example.invalid",
        }
        with self.assertRaisesRegex(ValueError, "official Binance host"):
            self.make_kernel(env)

    def test_paper_mode_never_mutates_even_if_live_arm_is_set(self):
        env = {
            "EXECUTION_MODE": "PAPER", "LIVE_ARMED": "1",
            "BINANCE_API_KEY": "production-key", "BINANCE_API_SECRET": "production-secret",
        }
        kernel = self.make_kernel(env)
        with self.assertRaisesRegex(RuntimeError, "disabled"):
            kernel._assert_mutation_authorized("POST", True)

    def test_paper_rejects_non_binance_endpoint(self):
        env = {
            "EXECUTION_MODE": "PAPER",
            "BINANCE_API_KEY": "production-key", "BINANCE_API_SECRET": "production-secret",
            "BINANCE_BASE_URL": "https://example.invalid",
        }
        with self.assertRaisesRegex(ValueError, "official Binance HTTPS host"):
            self.make_kernel(env)

    def test_signed_request_without_credentials_fails_before_network(self):
        kernel = self.make_kernel({"EXECUTION_MODE": "PAPER"})
        with self.assertRaisesRegex(RuntimeError, "require credentials"):
            kernel._http("GET", "/fapi/v2/balance", {}, signed=True)

    def test_testnet_rejects_explicit_production_key_override(self):
        env = {
            "EXECUTION_MODE": "TESTNET", "TESTNET_ARMED": "1",
            "BINANCE_TESTNET_API_KEY": "testnet-key",
            "BINANCE_TESTNET_API_SECRET": "testnet-secret",
        }
        with self.assertRaisesRegex(RuntimeError, "does not match TESTNET"):
            self.make_kernel(env, api_key="production-key")


if __name__ == "__main__":
    unittest.main()
