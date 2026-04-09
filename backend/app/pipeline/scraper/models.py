from __future__ import annotations

import enum


class ChallengeType(str, enum.Enum):
    CLOUDFLARE = "cloudflare"
    DATADOME = "datadome"
    PRESS_AND_HOLD = "press_and_hold"
    RECAPTCHA_V2 = "recaptcha_v2"
    RECAPTCHA_V2_ENTERPRISE = "recaptcha_v2_enterprise"
    HCAPTCHA = "hcaptcha"


class ChallengeStatus(str, enum.Enum):
    SOLVED = "solved"
    FAILED = "failed"


class ChallengeProvider(str, enum.Enum):
    CAPSOLVER = "capsolver"
    TWOCAPTCHA = "2captcha"
