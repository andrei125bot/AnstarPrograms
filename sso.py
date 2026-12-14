"""Единый вход. РКШ выдаёт короткий подписанный пропуск, Хин-мир и Облако его принимают.
Обратной дороги нет: у Хин-мира и Облака нет ни выдачи пропусков, ни входа в РКШ.
Ключ общий для сервисов на одном устройстве: переменная ANSTAR_SSO_KEY или файл ~/.anstar/sso.key (создаётся сам).
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

ISSUER = "rksh"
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


def issue(sub, name, aud, ttl=90, key=None):
    """Выдаёт пропуск для сервиса aud ('hin' или 'cloud'). Вызывается только из РКШ."""
    body = _b64(json.dumps({"i": ISSUER, "s": str(sub), "n": str(name)[:60], "a": aud, "e": int(time.time()) + ttl, "j": secrets.token_hex(8)}, ensure_ascii=False).encode())
    sig = _b64(hmac.new(key or secret(), body.encode(), hashlib.sha256).digest())
    return body + "." + sig


def verify(token, aud, key=None):
    """Возвращает {'sub','name'} или None. Пропуск одноразовый и живёт 90 секунд."""
    try:
        body, sig = str(token).split(".")
        good = _b64(hmac.new(key or secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        d = json.loads(_unb64(body))
    except Exception:
        return None
    now = time.time()
    if d.get("i") != ISSUER or d.get("a") != aud or d.get("e", 0) < now:
        return None
    for j in [j for j, e in _seen.items() if e < now]:
        _seen.pop(j, None)
    if d["j"] in _seen:
        return None
    _seen[d["j"]] = d["e"]
    return {"sub": d["s"], "name": d.get("n") or d["s"]}
