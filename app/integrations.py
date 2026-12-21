"""Signed channel for devices and services: insoles, camera analysis, a coach's planning system.

Each request carries:
    X-Thryve-Source:     the integration, for example pressure_wearable
    X-Thryve-Key-Id:     which key signed it (optional while the integration has one key)
    X-Thryve-Timestamp:  Unix seconds at signing
    X-Thryve-Signature:  hex HMAC-SHA256 of "<timestamp>.<exact request body>"

Refused: a missing or wrong signature, a timestamp more than five minutes off, or an event from another
source. A replay inside the window is harmless because event ids are idempotent. Payload claims such as
"verified_by" are dropped. A valid signature does not authorize writes for an athlete; the device must also be
registered to that athlete (app/devices.py).

Keys come from THRYVE_INTEGRATION_KEY_<SOURCE>: one secret, or "kid:secret,kid:secret" for rotation.
THRYVE_INTEGRATION_REVOKED="source:kid,..." revokes keys at start-up and revoke() does it at run time.
An integration without a configured key gets a random one, which closes its channel.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time

from .trust import CHANNELS

WINDOW_SECONDS = 300
INTEGRATED = {"device", "camera_service", "coach_system"}  # channels that never come from a person's own session


class BadSignature(Exception):
    pass


def _parse(configured: str) -> dict[str, bytes]:
    """"secret" or "kid:secret,kid:secret"."""
    keys = {}
    for part in filter(None, (p.strip() for p in configured.split(","))):
        kid, _, secret = part.rpartition(":")
        keys[kid or "default"] = secret.encode()
    return keys


class Integrations:
    def __init__(self, keys: dict[str, str] | None = None, clock=time.time):
        self._clock = clock
        self._keys: dict[str, dict[str, bytes]] = {}
        for source, channel in CHANNELS.items():
            if channel in INTEGRATED:
                configured = (keys or {}).get(source) or os.getenv(f"THRYVE_INTEGRATION_KEY_{source.upper()}")
                self._keys[source] = _parse(configured) if configured else {"default": secrets.token_hex(32).encode()}
        for item in filter(None, os.getenv("THRYVE_INTEGRATION_REVOKED", "").split(",")):
            self.revoke(*item.strip().split(":", 1))

    def sources(self) -> list[str]:
        return sorted(self._keys)

    def key_ids(self, source: str) -> list[str]:
        return sorted(self._keys.get(source, {}))

    def revoke(self, source: str, kid: str) -> bool:
        """Credential revocation: requests signed with this key are refused from now on."""
        return self._keys.get(source, {}).pop(kid, None) is not None

    def sign(self, source: str, body: bytes, timestamp: int | None = None, kid: str | None = None) -> tuple[str, str]:
        """For tests and for a device simulator: the timestamp and signature headers for this body."""
        stamp = str(int(self._clock()) if timestamp is None else timestamp)
        key = self._keys[source][kid or next(iter(self._keys[source]))]
        return stamp, hmac.new(key, stamp.encode() + b"." + body, hashlib.sha256).hexdigest()

    def verify(self, source: str | None, timestamp: str | None, signature: str | None, body: bytes,
               kid: str | None = None) -> str:
        """The authenticated source, or BadSignature. Every failure gives the same message, so a caller learns nothing."""
        keys = self._keys.get(source or "", {})
        if kid is None and len(keys) == 1:
            kid = next(iter(keys))
        if not source or kid not in keys or not timestamp or not signature:
            raise BadSignature("The request is not signed by a known integration.")
        try:
            stamp = int(timestamp)
        except ValueError:
            raise BadSignature("The request is not signed by a known integration.") from None
        if abs(self._clock() - stamp) > WINDOW_SECONDS:
            raise BadSignature("The request is not signed by a known integration.")
        expected = hmac.new(keys[kid], timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), signature.encode()):
            raise BadSignature("The request is not signed by a known integration.")
        return source
