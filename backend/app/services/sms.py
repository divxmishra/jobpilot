"""SMS delivery for phone verification / recovery codes.

No SMS provider is integrated: as of this release no provider offers a genuinely free,
permanent tier for OTP delivery in India (providers give one-off test credits, then charge
per message, and Indian OTP traffic requires DLT registration). SMS features therefore stay
disabled and everything else (registration, email verification, email recovery, manual
recovery) works without them. Adding a provider later means implementing `send()` and
returning True from `configured()` once its credentials are present - never a silent paid fallback.
"""
from __future__ import annotations


def configured() -> bool:
    return False


def send(to: str, text: str) -> bool:  # pragma: no cover - no provider integrated
    return False
