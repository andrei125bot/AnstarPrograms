"""Пропуск портала администратора. Выдаёт только панель keeper, принимают Хин-мир, Anmed games и Проверка.
РКШ не участвует: пропуск для него не выдаётся и от него не принимается.
Ключ тот же, что у единого входа: ANSTAR_SSO_KEY или файл ~/.anstar/sso.key. Пропуск одноразовый и живёт 90 секунд."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

ISSUER = "portal"
AUDIENCES = ("hin", "termuxgui", "provera")
_seen = {}


def _b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def secret():
    v = os.environ.get("ANSTAR_SSO_KEY", "").strip()
    if len(v) >= 16:
        return v.encode()
    p = Path(os.environ.get("ANSTAR_SSO_FILE") or Path.home() / ".anstar" / "sso.key")
    try:
        k = p.read_bytes().strip()
        if len(k) >= 32:
            return k
    except OSError:
        pass
    p.parent.mkdir(parents=True, exist_ok=True)
    k = secrets.token_hex(32).encode()
    p.write_bytes(k)
    try:
        p.chmod(0o600)
    except OSError:
        pass
    return k


def issue(aud, ttl=90, key=None):
    if aud not in AUDIENCES:
        raise ValueError("Для этого сайта пропуск не выдаётся")
    body = _b64(json.dumps({"i": ISSUER, "a": aud, "e": int(time.time()) + ttl, "j": secrets.token_hex(8)}).encode())
    return body + "." + _b64(hmac.new(key or secret(), body.encode(), hashlib.sha256).digest())


def verify(token, aud, key=None):
    """True, если пропуск подлинный, для этого сайта, свежий и ещё не использован."""
    try:
        body, sig = str(token).split(".")
        good = _b64(hmac.new(key or secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return False
        d = json.loads(_unb64(body))
    except Exception:
        return False
    now = time.time()
    if d.get("i") != ISSUER or d.get("a") != aud or d.get("e", 0) < now:
        return False
    for j in [j for j, e in _seen.items() if e < now]:
        _seen.pop(j, None)
    if d["j"] in _seen:
        return False
    _seen[d["j"]] = d["e"]
    return True
