#!/data/data/com.termux/files/usr/bin/python3
# -*- coding: utf-8 -*-
"""α-HONEYCOMB LiveKernel — HARDENED SIGNATURE (Termux-safe)"""
from __future__ import annotations
import hashlib, hmac, json, os, time, urllib.error, urllib.parse, urllib.request
from typing import Any, Dict, Optional, Union

# (retry_allowed, operator_message). Duplicate-order and auth failures are
# never blindly retried; callers must reconcile order state or stop execution.
CODE_MAP = {
    -4056: (False, "Duplicate order response; reconcile by client order ID before any retry."),
    -2015: (False, "Invalid API key, IP or permissions; hard stop and disable live arming."),
}

def hardened_sign(secret: Union[bytes, str], params: Dict[str, Any]) -> str:
    if not secret:
        raise RuntimeError("SECRET EMPTY — imza üretilemez.")
    key = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    clean = {str(k): str(v) for k, v in params.items() if v is not None}
    qs = urllib.parse.urlencode(sorted(clean.items()), doseq=True)
    sig = hmac.new(key, qs.encode("utf-8"), hashlib.sha256).hexdigest()
    return qs + "&signature=" + sig

def hardened_http(self, method, path, params=None, signed=False, weight=1, is_order=False, retries=3):
    if time.time() < getattr(self, "_stale_until", 0.0):
        raise RuntimeError("stale-halt active")
    if hasattr(self, "bucket"):
        self.bucket.take(weight, is_order)
    params = dict(params or {})
    if signed:
        if not self.secret:
            raise RuntimeError("API SECRET boş")
        params["timestamp"] = int(time.time() * 1000) + getattr(self, "_off", 0)
        params["recvWindow"] = getattr(self, "recv", 10000)
        body = hardened_sign(self.secret, params)
    else:
        body = urllib.parse.urlencode({str(k): str(v) for k, v in params.items() if v is not None}, doseq=True)
    url = self.v["rest"] + path + (("?" + body) if method.upper() == "GET" and body else "")
    data = body.encode("utf-8") if method.upper() != "GET" else None
    headers = {"X-MBX-APIKEY": self.key, "Content-Type": "application/x-www-form-urlencoded"}
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = resp.read().decode()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read().decode() if e.fp else str(e)
            try: err = json.loads(raw)
            except: err = {"msg": raw}
            code = err.get("code")
            if code in (-1021, -1022):
                if hasattr(self, "sync_time"): self.sync_time()
                time.sleep(0.15 * (attempt + 1))
                if signed:
                    params["timestamp"] = int(time.time() * 1000) + getattr(self, "_off", 0)
                    body = hardened_sign(self.secret, params)
                    url = self.v["rest"] + path + (("?" + body) if method.upper() == "GET" and body else "")
                    data = body.encode("utf-8") if method.upper() != "GET" else None
                continue
            if code in CODE_MAP:
                retry_allowed, message = CODE_MAP[code]
                if not retry_allowed:
                    raise RuntimeError("BINANCE %s: %s" % (code, message))
            raise RuntimeError("HTTP %s: %s" % (e.code, err))
        except Exception as e:
            last_err = e
            self._stale_until = time.time() + min(30, 2 ** attempt + 1)
            time.sleep(0.3 * (attempt + 1))
    raise RuntimeError("net fail after retries: %s" % last_err)

def apply_hardened_sign(kernel_instance):
    kernel_instance._sign = lambda p: hardened_sign(kernel_instance.secret, p)
    kernel_instance._http = lambda *a, **kw: hardened_http(kernel_instance, *a, **kw)
    return kernel_instance
