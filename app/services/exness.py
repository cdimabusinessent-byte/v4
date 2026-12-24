from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.config import Settings

# Cache discovered access points per (gateway host, account) to avoid repeated discovery.
_ACCESS_POINT_CACHE: dict[tuple[str, str], str] = {}

EXNESS_TIMEFRAME_MAP = {
    "1m": "M1",
    "3m": "M3",
    "5m": "M5",
    "10m": "M10",
    "15m": "M15",
    "30m": "M30",
    "1h": "H1",
    "4h": "H4",
    "1d": "D1",
    "1w": "W1",
}


class ExnessMarketDataClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def configured(self) -> bool:
        return bool(
            self.settings.exness_account_id
            and self.settings.exness_api_key
            and self.settings.exness_private_key
            and self.settings.exness_gateway_host
        )

    def _load_private_key(self) -> Ed25519PrivateKey:
        raw = (self.settings.exness_private_key or "").strip()
        # Hex-encoded seed (32 bytes) or full key (use first 32 bytes).
        try:
            if len(raw) in (64, 128):
                return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(raw)[:32])
        except ValueError:
            pass
        # Base64-encoded raw seed.
        try:
            seed = base64.b64decode(raw, validate=True)
            if len(seed) >= 32:
                return Ed25519PrivateKey.from_private_bytes(seed[:32])
        except Exception:
            pass
        raise RuntimeError("Exness private key is not a valid Ed25519 seed.")

    @staticmethod
    def _raise_if_forbidden(resp: Any, account_id: str) -> None:
        if resp.status_code == 403:
            raise RuntimeError(
                "Exness API key lacks the required 'Trading' scope "
                "(AUTH_PERMISSION_DENIED). Grant Trading scope to the key and "
                f"link account {account_id} in the Exness API portal."
            )

    def _b64url(self, data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    def _sign(self, method: str, path_with_query: str) -> dict[str, str]:
        api_key = self.settings.exness_api_key
        timestamp_ms = int(time.time() * 1000)
        body_hash = self._b64url(hashlib.sha256(b"").digest())
        payload = {
            "api_key": api_key,
            "idempotency_key": "",
            "timestamp": timestamp_ms,
            "sign_version": 1,
            "method": method.upper(),
            "path": path_with_query,
            "body_hash": body_hash,
        }
        data_bytes = json.dumps(payload, separators=(",", ":")).encode()
        data_b64 = self._b64url(data_bytes)
        private_key = self._load_private_key()
        signature = private_key.sign(data_bytes)
        return {
            "EXN-API-KEY": api_key,
            "EXN-IDEMPOTENCY-KEY": "",
            "EXN-TIMESTAMP": str(timestamp_ms),
            "EXN-SIGN-VERSION": "1",
            "EXN-DATA": data_b64,
            "EXN-SIGN": self._b64url(signature),
        }

    async def _discover_access_point(self, client: httpx.AsyncClient) -> str:
        account_id = self.settings.exness_account_id
        host = self.settings.exness_gateway_host.strip().rstrip("/")
        if host and not host.startswith("http"):
            host = "https://" + host
        cache_key = (host, account_id)
        cached = _ACCESS_POINT_CACHE.get(cache_key)
        if cached:
            return cached
        path = f"/v1/trading/access-point?account_id={account_id}"
        headers = self._sign("GET", path)
        headers["User-Agent"] = "Beacon/1.0"
        resp = await client.get(host + path, headers=headers, timeout=10.0)
        self._raise_if_forbidden(resp, account_id)
        resp.raise_for_status()
        data = resp.json()
        ap = data.get("access_point") or data.get("accessPoint") or data.get("host")
        if not ap:
            raise RuntimeError("Exness access point not found in response.")
        if not ap.startswith("http"):
            ap = "https://" + ap
        ap = ap.rstrip("/")
        _ACCESS_POINT_CACHE[cache_key] = ap
        return ap

    async def get_klines(self, symbol: str, interval: str, limit: int) -> list[list[Any]]:
        if not self.configured:
            raise RuntimeError("Exness credentials not configured.")
        timeframe = EXNESS_TIMEFRAME_MAP.get(interval.lower())
        if timeframe is None:
            raise ValueError(f"Unsupported Exness interval '{interval}'.")
        interval_seconds = {
            "1m": 60, "3m": 180, "5m": 300, "10m": 600, "15m": 900,
            "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800,
        }.get(interval.lower(), 3600)
        now = int(time.time())
        from_ts = now - limit * interval_seconds
        async with httpx.AsyncClient() as client:
            access_point = await self._discover_access_point(client)
            account_id = self.settings.exness_account_id
            path = (
                f"/v1/market-data/accounts/{account_id}/candles"
                f"?instrument={symbol}&timeframe={timeframe}&from={from_ts}&count={limit}"
            )
            headers = self._sign("GET", path)
            headers["User-Agent"] = "Beacon/1.0"
            resp = await client.get(access_point + path, headers=headers, timeout=10.0)
            self._raise_if_forbidden(resp, account_id)
            resp.raise_for_status()
            data = resp.json()
        candles = data.get("candles") or data.get("data") or data.get("result") or []
        out: list[list[Any]] = []
        for c in candles:
            if isinstance(c, dict):
                t = c.get("time") or c.get("timestamp") or c.get("open_time")
                o = c.get("open") or c.get("o")
                h = c.get("high") or c.get("h")
                l = c.get("low") or c.get("l")
                cl = c.get("close") or c.get("c")
                v = c.get("volume") or c.get("v") or 0
            elif isinstance(c, (list, tuple)) and len(c) >= 6:
                t, o, h, l, cl, v = c[0], c[1], c[2], c[3], c[4], c[5]
            else:
                continue
            try:
                ts = int(t)
                if ts > 10_000_000_000:
                    ts = ts // 1000
                out.append([ts, float(o), float(h), float(l), float(cl), float(v)])
            except (TypeError, ValueError):
                continue
        return out
