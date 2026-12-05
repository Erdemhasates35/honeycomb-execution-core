#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LiveKernel hardened-signature contract tests."""
import hashlib
import hmac
import os
import sys
import urllib.parse
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from live.kernel_hardened_sign import hardened_sign, CODE_MAP  # noqa: E402

FAILS = []


def check(name, condition):
    print(("PASS" if condition else "FAIL"), "-", name)
    if not condition:
        FAILS.append(name)


# Binance request signing contract: sorted, None-free query string followed
# by its HMAC-SHA256 signature. LiveKernel stores the secret as bytes.
secret = "NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j".encode("utf-8")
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
expected_query = (
    "price=0.1&quantity=1&recvWindow=5000&side=BUY&symbol=LTCBTC"
    "&timeInForce=GTC&timestamp=1499827319559&type=LIMIT"
)
expected_signature = "70fd30433bc3a2e3b5ff17d075e50538dde3734841da6dc28d79113dd37fa9c7"
got = hardened_sign(secret, params)
check(
    "Canonical sorted HMAC-SHA256 signing vector",
    got == expected_query + "&signature=" + expected_signature,
)

# None parameters must be removed before signing.
got2 = hardened_sign(secret, {"a": 1, "b": None})
query2 = "a=1"
signature2 = hmac.new(secret, query2.encode("utf-8"), hashlib.sha256).hexdigest()
check("None-free query signing", got2 == query2 + "&signature=" + signature2)

# Sorting must make signatures independent of input dictionary order.
g1 = hardened_sign(secret, {"b": 2, "a": 1})
g2 = hardened_sign(secret, {"a": 1, "b": 2})
check("Deterministic parameter ordering", g1 == g2)

# Error codes that must stop retries remain fail-closed.
check("-4056 duplicate/order state is not blindly retried", CODE_MAP[-4056][0] is False)
check("-2015 invalid API key is a hard stop", CODE_MAP[-2015][0] is False)

# Empty signing material must never produce a signature.
try:
    hardened_sign(b"", {"a": 1})
    check("Empty secret rejected", False)
except RuntimeError:
    check("Empty secret rejected", True)

if FAILS:
    print("RESULT: %d tests FAILED -> %s" % (len(FAILS), FAILS))
    sys.exit(1)

print("RESULT: all hardened-signature contract checks passed")
