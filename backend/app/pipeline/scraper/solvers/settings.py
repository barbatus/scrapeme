from __future__ import annotations

_capsolver_api_key: str | None = None
_captcha_token: str | None = None
_proxy_username: str | None = None
_proxy_pwd: str | None = None


def configure(
    *,
    capsolver_api_key: str,
    captcha_token: str,
    proxy_username: str | None = None,
    proxy_pwd: str | None = None,
) -> None:
    global _capsolver_api_key, _captcha_token, _proxy_username, _proxy_pwd
    _capsolver_api_key = capsolver_api_key
    _captcha_token = captcha_token
    _proxy_username = proxy_username
    _proxy_pwd = proxy_pwd


def get_capsolver_api_key() -> str:
    if _capsolver_api_key is None:
        raise RuntimeError("Solver settings not configured — call configure() or pass solver_settings on ScraperConfig")
    return _capsolver_api_key


def get_captcha_token() -> str:
    if _captcha_token is None:
        raise RuntimeError("Solver settings not configured — call configure() or pass solver_settings on ScraperConfig")
    return _captcha_token


def get_proxy_username() -> str | None:
    return _proxy_username


def get_proxy_pwd() -> str | None:
    return _proxy_pwd
