import hashlib
import hmac
import unittest

from live.kernel_hardened_sign import CODE_MAP, hardened_sign


class HardenedSignTests(unittest.TestCase):
    def setUp(self):
        self.secret = b"NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j"

    def test_canonical_sorted_binance_signature_vector(self):
        params = {
            "symbol": "LTCBTC",
            "side": "BUY",
            "type": "LIMIT",
            "timeInForce": "GTC",
            "quantity": 1,
            "price": 0.1,
            "recvWindow": 5000,
            "timestamp": 1499827319559,
        }
        expected = (
            "price=0.1&quantity=1&recvWindow=5000&side=BUY&symbol=LTCBTC"
            "&timeInForce=GTC&timestamp=1499827319559&type=LIMIT"
            "&signature=70fd30433bc3a2e3b5ff17d075e50538dde3734841da6dc28d79113dd37fa9c7"
        )
        self.assertEqual(hardened_sign(self.secret, params), expected)

    def test_none_parameters_are_omitted(self):
        result = hardened_sign(self.secret, {"a": 1, "b": None})
        query = "a=1"
        signature = hmac.new(self.secret, query.encode("utf-8"), hashlib.sha256).hexdigest()
        self.assertEqual(result, query + "&signature=" + signature)

    def test_parameter_order_is_deterministic(self):
        first = hardened_sign(self.secret, {"b": 2, "a": 1})
        second = hardened_sign(self.secret, {"a": 1, "b": 2})
        self.assertEqual(first, second)

    def test_duplicate_order_code_is_not_blindly_retried(self):
        self.assertFalse(CODE_MAP[-4056][0])

    def test_invalid_api_key_code_is_not_retried(self):
        self.assertFalse(CODE_MAP[-2015][0])

    def test_empty_secret_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "SECRET EMPTY"):
            hardened_sign(b"", {"a": 1})


if __name__ == "__main__":
    unittest.main()
