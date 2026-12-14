#!/usr/bin/env python3
"""Один файл для запуска всего: Хин-мир и РКШ (серверы и Telegram-боты) с панелью управления.

    python start.py            (Windows, Linux, Mac)
    python3 start.py           (Termux на телефоне)

Положите этот файл рядом с папками hin-world и rksh. После запуска откройте в браузере адрес,
который он напечатает (обычно http://127.0.0.1:8090). Вход в панель: логин admin, пароль admin123123123
(смените в самой панели, раздел «Доступ к панели»). В панели можно:
  - ввести токены ботов Telegram и Max, секретное слово, логин и пароль администратора, прокси для Telegram;
  - запускать, останавливать и перезапускать каждую систему;
  - смотреть журнал и проверять связь с Telegram.
Настройки хранятся в файле launcher.json рядом с этим файлом (доступ только владельцу).
Панель слушает только этот же телефон или компьютер (127.0.0.1), снаружи она недоступна.
"""
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CFG_FILE = HERE / "launcher.json"
LOGS = HERE / "logs"
PANEL_PORT = int(os.environ.get("PANEL_PORT", "8090"))

PROJECTS = {
    "hin": {"title": "Хин-мир", "dir": "hin-world", "prefix": "HIN", "port": 8081, "icon": "paw"},
    "rksh": {"title": "РКШ", "dir": "rksh", "prefix": "RKSH", "port": 8080, "icon": "school"},
}
DEFAULTS = {
    "panel_login": "admin", "panel_hash": "", "panel_default": True,
    "secret_word": "", "tg_proxy": "", "tg_api": "", "max_api": "",
    "hin": {"token": "", "max_token": "", "port": 8081, "pay_token": "", "autostart": True},
    "rksh": {"token": "", "max_token": "", "port": 8080, "autostart": True},
}

procs = {}      # имя -> subprocess.Popen
lock = threading.Lock()


# ---------------------------------------------------------------- настройки

def load_cfg():
    try:
        saved = json.loads(CFG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    cfg = json.loads(json.dumps(DEFAULTS))
    for k, v in saved.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    if not cfg["panel_hash"]:
        cfg["panel_hash"] = hash_pw("admin123123123")
        cfg["panel_default"] = True
        save_cfg(cfg)
    return cfg


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$%s$%s" % (salt.hex(), h.hex())


def check_pw(pw, stored):
    try:
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode("utf-8"), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return secrets.compare_digest(got.hex(), h)
    except (ValueError, TypeError):
        return False


def save_cfg(cfg):
    CFG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(CFG_FILE, 0o600)
    except OSError:
        pass


def derive_secret(word, name):
    """Из секретного слова получается длинный ключ для каждой системы; слово нигде не хранится в данных."""
    return hashlib.sha256(("%s|%s|hin-rksh" % (word, name)).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- запуск процессов

def log_path(name):
    LOGS.mkdir(exist_ok=True)
    return LOGS / (name + ".log")


def running(name):
    p = procs.get(name)
    return bool(p) and p.poll() is None


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.4):
            return True
    except OSError:
        return False


def env_for(name, cfg):
    meta, pc = PROJECTS[name], cfg[name]
    pre = meta["prefix"]
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PORT"] = str(pc["port"])
    env[pre + "_DATA"] = str(HERE / meta["dir"] / "data")
    if cfg["secret_word"]:
        env[pre + "_SECRET"] = derive_secret(cfg["secret_word"], name)
    if pc["token"]:
        env[pre + "_BOT_TOKEN"] = pc["token"].strip()
    if pc.get("max_token"):
        env[pre + "_MAX_TOKEN"] = pc["max_token"].strip()
    if cfg.get("max_api"):
        env["MAX_API"] = cfg["max_api"].strip()
    if name == "hin" and pc.get("pay_token"):
        env["HIN_PAY_TOKEN"] = pc["pay_token"].strip()
    if cfg["tg_proxy"]:
        env["TG_PROXY"] = cfg["tg_proxy"].strip()
    if cfg["tg_api"]:
        env["TG_API"] = cfg["tg_api"].strip()
    return env


def missing_modules(folder):
    need = []
    for mod in ("flask", "cryptography"):
        try:
            __import__(mod)
        except ImportError:
            need.append(mod)
    return need


def start(name, cfg):
    with lock:
        if running(name):
            return "Уже запущено"
        folder = HERE / PROJECTS[name]["dir"]
        if not (folder / "run.py").exists():
            return "Не найдена папка %s рядом с start.py" % PROJECTS[name]["dir"]
        lacking = missing_modules(folder)
        if lacking:
            print("Устанавливаю недостающее: " + ", ".join(lacking))
            subprocess.call([sys.executable, "-m", "pip", "install", "--quiet", "--break-system-packages", "flask", "cryptography", "waitress"])
            if missing_modules(folder):
                return "Не хватает пакетов Python: %s. Выполните: pip install flask cryptography waitress" % ", ".join(lacking)
        f = open(log_path(name), "ab")
        f.write(("\n--- запуск %s ---\n" % time.strftime("%H:%M:%S")).encode("utf-8"))
        procs[name] = subprocess.Popen([sys.executable, "run.py"], cwd=str(folder), env=env_for(name, cfg), stdout=f, stderr=subprocess.STDOUT)
    return "Запускаю..."


def stop(name):
    with lock:
        p = procs.get(name)
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=6)
            except subprocess.TimeoutExpired:
                p.kill()
    return "Остановлено"


def run_state_file(name):
    return HERE / PROJECTS[name]["dir"] / "data" / "run-state.json"


def admin_hint(name):
    """Первый администратор создаётся автоматически; его пароль лежит в run-state.json, показываем его в панели."""
    try:
        st = json.loads(run_state_file(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {"login": "admin", "password": st["admin_pw"]} if st.get("admin_pw") else None


def set_admin(name, login, password, cfg):
    folder = HERE / PROJECTS[name]["dir"]
    tool = folder / "server" / "admin_tool.py"
    if not tool.exists():
        return False, "Не найден server/admin_tool.py: обновите папку проекта из нового архива."
    env = env_for(name, cfg)
    pre = PROJECTS[name]["prefix"]
    env[pre + "_DATA"] = str(folder / "data")
    try:
        st = json.loads(run_state_file(name).read_text(encoding="utf-8"))
        for k in (pre + "_SECRET", pre + "_BOT_KEY"):
            if k not in env and st.get(k):
                env[k] = st[k]
    except (OSError, ValueError):
        pass
    try:
        r = subprocess.run([sys.executable, str(tool), login, password], cwd=str(tool.parent), env=env,
                           capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return False, "Не удалось выполнить за минуту"
    out = (r.stdout.decode("utf-8", "replace").strip().splitlines() or [""])[-1]
    if r.returncode != 0:
        return False, out or ("Ошибка: " + r.stderr.decode("utf-8", "replace").strip()[-300:])
    try:
        f = run_state_file(name)
        st = json.loads(f.read_text(encoding="utf-8"))
        st.pop("admin_pw", None); st.pop("admin_new", None)
        f.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass
    return True, out


def tail(name, n=60):
    try:
        data = log_path(name).read_bytes()[-12000:].decode("utf-8", "replace")
    except OSError:
        return ""
    return "\n".join(data.splitlines()[-n:])


def lan_ips():
    found = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        found.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith(("127.", "169.254.")) and ip not in found:
                found.append(ip)
    except OSError:
        pass
    return found


def site_build(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/site" % port, timeout=1.5) as r:
            return json.loads(r.read().decode()).get("build", "")
    except Exception:
        return ""


def telegram_check(cfg):
    base = (cfg["tg_api"] or "https://api.telegram.org").rstrip("/")
    token = cfg["hin"]["token"] or cfg["rksh"]["token"]
    if not token:
        return False, "Сначала введите токен бота и нажмите «Сохранить»."
    handlers = []
    if cfg["tg_proxy"]:
        handlers.append(urllib.request.ProxyHandler({"http": cfg["tg_proxy"], "https": cfg["tg_proxy"]}))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open("%s/bot%s/getMe" % (base, token.strip()), timeout=12) as r:
            d = json.loads(r.read().decode())
        return True, "Связь есть. Бот: @%s" % d["result"]["username"]
    except urllib.error.HTTPError as e:
        return False, "Telegram ответил ошибкой %d: токен неверный или бот удалён." % e.code
    except Exception as e:
        return False, "Нет связи с Telegram (%s). Если он заблокирован, укажите прокси или зеркало ниже." % type(e).__name__


def state(cfg):
    out = {"projects": {}, "ips": lan_ips(), "word_set": bool(cfg["secret_word"]), "tg_proxy": cfg["tg_proxy"], "tg_api": cfg["tg_api"], "max_api": cfg.get("max_api", ""),
           "panel_login": cfg["panel_login"], "panel_default": bool(cfg.get("panel_default"))}
    for name, meta in PROJECTS.items():
        pc = cfg[name]
        up = running(name)
        out["projects"][name] = {
            "title": meta["title"], "icon": meta["icon"], "exists": (HERE / meta["dir"] / "run.py").exists(),
            "running": up, "ready": up and port_open(pc["port"]), "port": pc["port"], "token_set": bool(pc["token"]),
            "token": pc["token"], "max_token": pc.get("max_token", ""), "admin_hint": admin_hint(name),
            "autostart": pc["autostart"], "pay_token": pc.get("pay_token", ""), "build": site_build(pc["port"]) if up else "",
            "log": tail(name, 40),
        }
    return out


# ---------------------------------------------------------------- панель

STYLE = r"""
:root{--bg:#0d1020;--card:#171b34;--card2:#1e2342;--line:#2a3058;--ink:#eef0fb;--muted:#9aa1c4;--acc:#7f8cf0;--acc2:#ef6a93;--gold:#e3a31b;--ok:#3fb27f;--warn:#e8a33d;--bad:#ef6a6a}
@media(prefers-color-scheme:light){:root{--bg:#f1f0f8;--card:#fff;--card2:#f6f5fc;--line:#dedcec;--ink:#141a33;--muted:#646a86;--acc:#3446b4}}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;color:var(--ink);font:16px/1.5 ui-rounded,"SF Pro Rounded","Avenir Next","Segoe UI Variable Display","Trebuchet MS",system-ui,sans-serif;
background:radial-gradient(900px 420px at 90% -8%,rgba(239,106,147,.22),transparent 70%),radial-gradient(800px 500px at -10% 0%,rgba(127,140,240,.2),transparent 70%),var(--bg)}
main{max-width:820px;margin:0 auto;padding:18px 16px 70px}
header.top{display:flex;align-items:center;gap:14px;padding:8px 0 4px}
.mark{width:46px;height:46px;border-radius:15px;background:linear-gradient(135deg,var(--acc),var(--acc2));display:grid;place-items:center;cursor:pointer;flex:none;user-select:none}
.mark svg{width:28px;height:28px}
h1{font-size:26px;margin:0;letter-spacing:-.02em;font-weight:800}h2{font-size:19px;margin:0;font-weight:750}p{margin:6px 0}
.muted{color:var(--muted);font-size:14px}.grow{flex:1;min-width:0}
.card{background:var(--card);border:1px solid var(--line);border-radius:24px;padding:20px;margin:16px 0;box-shadow:0 18px 40px -26px rgba(0,0,0,.6)}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}.sp{justify-content:space-between}
label{display:block;font-size:13px;color:var(--muted);margin:14px 0 5px}
input{width:100%;padding:12px 14px;border-radius:14px;border:1px solid var(--line);background:var(--card2);color:var(--ink);font:inherit}
input:focus{outline:2px solid var(--acc);outline-offset:1px}
button,.btn{appearance:none;border:0;border-radius:14px;padding:11px 18px;font:inherit;font-weight:650;background:linear-gradient(180deg,var(--acc),#5967d6);color:#fff;cursor:pointer;text-decoration:none;display:inline-flex;gap:8px;align-items:center;justify-content:center;transition:transform .12s}
button:hover,.btn:hover{transform:translateY(-1px)}
button.ghost,.btn.ghost{background:transparent;color:var(--ink);border:1px solid var(--line)}button.ok{background:linear-gradient(180deg,#46c18c,#2f9a6c)}button.pink{background:linear-gradient(180deg,#f27ea3,#e0507a)}button:disabled{opacity:.5}
svg.i{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.chip{display:inline-flex;gap:6px;align-items:center;padding:3px 11px;border-radius:99px;font-size:13px;font-weight:650;background:var(--line);color:var(--muted)}
.chip::before{content:"";width:8px;height:8px;border-radius:50%;background:currentColor}
.chip.on{background:rgba(63,178,127,.18);color:var(--ok)}.chip.wait{background:rgba(232,163,61,.18);color:var(--warn)}
.pic{width:56px;height:56px;border-radius:18px;display:grid;place-items:center;flex:none;background:linear-gradient(135deg,rgba(127,140,240,.35),rgba(239,106,147,.35))}
.pic svg{width:32px;height:32px}
pre{background:rgba(0,0,0,.3);color:#d7dae6;border-radius:14px;padding:12px;font-size:12px;line-height:1.4;max-height:240px;overflow:auto;white-space:pre-wrap;word-break:break-all}
details{margin-top:14px;border-top:1px solid var(--line);padding-top:10px}summary{cursor:pointer;font-weight:650;font-size:15px}
.toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:var(--ink);color:var(--bg);padding:12px 18px;border-radius:14px;font-weight:650;max-width:92%;display:none;z-index:9}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}@media(max-width:560px){.grid{grid-template-columns:1fr}}
.warn{border-color:var(--warn);background:rgba(232,163,61,.1)}
.stat{display:flex;gap:18px;flex-wrap:wrap;margin-top:10px}.stat div{background:var(--card2);border-radius:14px;padding:8px 14px}.stat b{display:block;font-size:18px}
.login{max-width:420px;margin:12vh auto 0}
#petals{position:fixed;inset:0;pointer-events:none;z-index:20;overflow:hidden}
.petal{position:absolute;top:-20px;width:14px;height:10px;border-radius:14px 0 14px 0;background:#f4a3bd;opacity:.9;animation:fall linear forwards}
@keyframes fall{to{transform:translate(var(--dx),110vh) rotate(540deg);opacity:.2}}
@media(prefers-reduced-motion:reduce){.petal{animation:none;display:none}}
"""

ICONS_JS = r"""
const IC={
paw:'<svg viewBox="0 0 64 64"><ellipse cx="32" cy="42" rx="11" ry="9" fill="#f4c6d6"/><ellipse cx="16" cy="31" rx="5" ry="6.5" fill="#f4c6d6" transform="rotate(-20 16 31)"/><ellipse cx="48" cy="31" rx="5" ry="6.5" fill="#f4c6d6" transform="rotate(20 48 31)"/><ellipse cx="25" cy="20" rx="5" ry="6.5" fill="#f4c6d6" transform="rotate(-8 25 20)"/><ellipse cx="39" cy="20" rx="5" ry="6.5" fill="#f4c6d6" transform="rotate(8 39 20)"/></svg>',
school:'<svg viewBox="0 0 64 64"><path d="M32 8L4 22l28 14 22-11v16h4V22z" fill="#cfd5ff"/><path d="M14 34v12c0 4 8 8 18 8s18-4 18-8V34L32 43z" fill="#9aa6f5"/></svg>',
play:'<svg class="i" viewBox="0 0 24 24"><path d="M7 4l13 8-13 8z"/></svg>',
stop:'<svg class="i" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>',
redo:'<svg class="i" viewBox="0 0 24 24"><path d="M20 12a8 8 0 1 1-2.3-5.7M20 4v5h-5"/></svg>',
out:'<svg class="i" viewBox="0 0 24 24"><path d="M14 4h5v16h-5M10 8l-4 4 4 4M6 12h10"/></svg>',
link:'<svg class="i" viewBox="0 0 24 24"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></svg>',
key:'<svg class="i" viewBox="0 0 24 24"><circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M16 7l3 3"/></svg>',
save:'<svg class="i" viewBox="0 0 24 24"><path d="M5 4h11l3 3v13H5zM8 4v5h7V4M8 20v-6h8v6"/></svg>'};
"""

LOGO = '<svg viewBox="0 0 64 64"><circle cx="32" cy="32" r="12" fill="#fff"/><circle cx="32" cy="32" r="5" fill="#ef6a93"/><path d="M32 4v10M32 50v10M4 32h10M50 32h10" stroke="#fff" stroke-width="5" stroke-linecap="round"/></svg>'

LOGIN_PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Вход в панель</title>
<style>%s</style></head><body><main><div class="login"><div class="card">
<header class="top"><div class="mark">%s</div><div><h1>Панель запуска</h1><div class="muted">Хин-мир и РКШ</div></div></header>
<label for="u">Логин</label><input id="u" autocomplete="username" autofocus>
<label for="p">Пароль</label><input id="p" type="password" autocomplete="current-password">
<p class="muted" id="msg" style="color:var(--bad);min-height:20px"></p>
<div class="row"><button id="go">Войти</button></div>
</div></div></main>
<script>
const $=s=>document.querySelector(s);
async function go(){const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json','X-Panel':'1'},body:JSON.stringify({login:$('#u').value,password:$('#p').value})});
const d=await r.json().catch(()=>({}));if(r.ok)location.href='/';else $('#msg').textContent=d.message||'Ошибка'}
$('#go').onclick=go;$('#p').addEventListener('keydown',e=>{if(e.key==='Enter')go()});$('#u').addEventListener('keydown',e=>{if(e.key==='Enter')$('#p').focus()});
</script></body></html>""" % (STYLE, LOGO)

PAGE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Панель запуска</title>
<style>__STYLE__</style></head><body><main>
<header class="top"><div class="mark" id="mark">__LOGO__</div><div class="grow"><h1>Панель запуска</h1><div class="muted">Хин-мир и РКШ в одном месте. Доступна только на этом устройстве.</div></div>
<button class="ghost" id="logout"><svg class="i" viewBox="0 0 24 24"><path d="M14 4h5v16h-5M10 8l-4 4 4 4M6 12h10"/></svg>Выйти</button></header>
<div id="warn"></div><div id="app"></div>
<div class="card"><h2>Общие настройки</h2>
<label for="word">Секретное слово (из него строятся ключи шифрования переписки)</label>
<div class="row" style="flex-wrap:nowrap"><input id="word" type="password" autocomplete="off" placeholder="Придумайте длинное слово или фразу"><button class="ghost" id="eye" type="button">Показать</button></div>
<p class="muted" id="wordnote"></p>
<p class="muted">Если уже есть данные, меняйте слово осторожно: старая переписка при другом слове не расшифруется.</p>
<div class="grid"><div><label for="proxy">Прокси для Telegram, например socks5://127.0.0.1:1080</label><input id="proxy" autocomplete="off"></div>
<div><label for="api">Зеркало Telegram API, например https://tg.example.com</label><input id="api" autocomplete="off"></div></div>
<label for="mapi">Адрес API Max (оставьте пустым, если не знаете зачем)</label><input id="mapi" autocomplete="off" placeholder="https://platform-api.max.ru">
<div class="row" style="margin-top:14px"><button id="saveAll">Сохранить всё</button><button class="ghost" id="tgcheck">Проверить связь с Telegram</button></div>
<p class="muted" id="tgres"></p></div>
<div class="card"><h2>Доступ к панели</h2><p class="muted">Логин и пароль для входа на эту страницу. Хранится только хэш пароля.</p>
<div class="grid"><div><label for="pl">Логин</label><input id="pl" autocomplete="username"></div><div><label for="pp">Новый пароль (от 8 знаков)</label><input id="pp" type="password" autocomplete="new-password"></div></div>
<div class="row" style="margin-top:14px"><button id="savePanel">Сменить доступ</button></div></div>
<p class="muted">Совет: после сохранения нажмите «Перезапустить» у нужной системы, чтобы настройки вступили в силу.</p>
</main><div class="toast" id="toast"></div><div id="petals"></div>
<script>
__ICONS__
const $=s=>document.querySelector(s);
const toast=t=>{const e=$('#toast');e.textContent=t;e.style.display='block';clearTimeout(toast.t);toast.t=setTimeout(()=>e.style.display='none',3800)};
async function api(path,body){const r=await fetch(path,{method:body?'POST':'GET',headers:{'X-Panel':'1','Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});
 if(r.status===401){location.href='/';throw new Error('auth')}return r.json()}
let st=null,editing=false;const opened={};
document.addEventListener('toggle',e=>{const d=e.target;if(d.tagName!=='DETAILS')return;const c=d.closest('.card[data-n]');if(!c)return;const i=[...c.querySelectorAll('details')].indexOf(d);opened[c.dataset.n+i]=d.open},true);
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function card(n,p){
 const chip=!p.running?'<span class="chip">остановлено</span>':p.ready?'<span class="chip on">работает</span>':'<span class="chip wait">запускается</span>';
 const links=p.ready?`<a class="btn ghost" target="_blank" rel="noopener" href="http://127.0.0.1:${p.port}/">${IC.link}Сайт</a><a class="btn ghost" target="_blank" rel="noopener" href="http://127.0.0.1:${p.port}/admin">${IC.key}Админка</a>`+(st.ips||[]).map(ip=>`<a class="btn ghost" target="_blank" rel="noopener" href="http://${ip}:${p.port}/">${ip}:${p.port}</a>`).join(''):'';
 return `<div class="card" data-n="${n}"><div class="row sp"><div class="row"><div class="pic">${IC[p.icon]}</div><div><h2>${esc(p.title)}</h2><div class="muted">порт ${p.port}${p.build?' · сборка '+esc(p.build):''}</div></div></div>${chip}</div>
 ${p.exists?'':'<p class="muted" style="color:var(--warn)">Папка не найдена рядом с start.py.</p>'}
 <div class="row" style="margin-top:14px">${p.running?`<button class="ghost" data-a="restart">${IC.redo}Перезапустить</button><button class="ghost" data-a="stop">${IC.stop}Остановить</button>`:`<button class="ok" data-a="start">${IC.play}Запустить</button>`}${links}</div>
 ${p.ready?'<p class="muted">С другого устройства в этой же Wi-Fi сети открывайте адрес из кнопок выше (не 127.0.0.1). Не открывается: инструкция, раздел 25.</p>':''}
 <details ${p.token_set?'':'open'}><summary>Боты и порт</summary>
 <label>Токен бота Telegram (от @BotFather)</label><input data-f="token" autocomplete="off" value="${esc(p.token)}" placeholder="123456:ABC...">
 <label>Токен бота Max (из кабинета платформы Max для ботов)</label><input data-f="max_token" autocomplete="off" value="${esc(p.max_token||'')}" placeholder="токен бота Max">
 ${n==='hin'?`<label>Платёжный токен для оплаты картой (не нужен для звёзд)</label><input data-f="pay_token" autocomplete="off" value="${esc(p.pay_token||'')}">`:''}
 <label>Порт</label><input data-f="port" inputmode="numeric" value="${p.port}">
 <div class="row" style="margin-top:12px"><button data-a="save">${IC.save}Сохранить</button></div></details>
 <details ${p.admin_hint?'open':''}><summary>Администратор сайта: логин и пароль</summary>
 ${p.admin_hint?`<p>Сейчас вход: логин <b>${esc(p.admin_hint.login)}</b>, пароль <b style="user-select:all">${esc(p.admin_hint.password)}</b>. Лучше задать свой пароль ниже.</p>`:'<p class="muted">Задайте логин и пароль администратора. Работает сразу, перезапуск не нужен, подходит и если вы забыли пароль.</p>'}
 <div class="grid"><div><label>Логин</label><input data-a-login autocomplete="off" placeholder="admin" value="admin"></div>
 <div><label>Новый пароль (от 8 знаков)</label><input data-a-pass type="password" autocomplete="new-password" placeholder="придумайте пароль"></div></div>
 <div class="row" style="margin-top:12px"><button data-a="admin">Задать администратора</button><button class="ghost" data-a="admin-default">Вернуть admin / admin12345</button></div></details>
 <details><summary>Журнал</summary><pre>${esc(p.log||'пока пусто')}</pre></details></div>`}
async function refresh(){
 try{st=await api('/api/state')}catch(e){return}
 $('#warn').innerHTML=st.panel_default?'<div class="card warn"><b>Пароль панели стандартный.</b> Смените его внизу страницы, в разделе «Доступ к панели».</div>':'';
 if(!editing){
  const keep={};document.querySelectorAll('#app .card[data-n]').forEach(c=>c.querySelectorAll('details').forEach((d,i)=>{keep[c.dataset.n+i]={open:d.open,top:(d.querySelector('pre')||{}).scrollTop}}));
  $('#app').innerHTML=Object.entries(st.projects).map(([n,p])=>card(n,p)).join('');
  document.querySelectorAll('#app .card[data-n]').forEach(c=>c.querySelectorAll('details').forEach((d,i)=>{const k=keep[c.dataset.n+i]||(opened[c.dataset.n+i]===undefined?null:{open:opened[c.dataset.n+i]});if(k){d.open=k.open;const pre=d.querySelector('pre');if(pre&&k.top!==undefined&&!k.stick)pre.scrollTop=k.top}}));
  if(!$('#proxy').dataset.t){$('#proxy').value=st.tg_proxy;$('#api').value=st.tg_api;$('#mapi').value=st.max_api||'';$('#pl').value=st.panel_login;$('#proxy').dataset.t=1}
  $('#wordnote').textContent=st.word_set?'Слово задано. Чтобы заменить, введите новое и сохраните.':'Слово не задано: ключи создаются автоматически и хранятся в папке data каждой системы.'}}
document.addEventListener('focusin',e=>{if(e.target.matches('#app input'))editing=true});
document.addEventListener('focusout',e=>{if(e.target.matches('#app input'))setTimeout(()=>{if(!document.activeElement.matches||!document.activeElement.matches('#app input'))editing=false},300)});
$('#eye').onclick=()=>{const w=$('#word');w.type=w.type==='password'?'text':'password';$('#eye').textContent=w.type==='password'?'Показать':'Скрыть'};
$('#logout').onclick=async()=>{await api('/api/logout',{});location.href='/'};
function collect(card){const o={};card.querySelectorAll('[data-f]').forEach(i=>{o[i.dataset.f]=i.value});return o}
async function saveCommon(){const b={secret_word:$('#word').value,tg_proxy:$('#proxy').value,tg_api:$('#api').value,max_api:$('#mapi').value};if(!b.secret_word)delete b.secret_word;return api('/api/save',{common:b})}
document.addEventListener('click',async e=>{
 const b=e.target.closest('button[data-a]');if(!b)return;const c=b.closest('.card'),n=c.dataset.n,a=b.dataset.a;
 b.disabled=true;
 try{let r;
  if(a==='save'){r=await api('/api/save',{project:n,values:collect(c)});editing=false}
  else if(a==='admin'||a==='admin-default'){const def=a==='admin-default';r=await api('/api/admin/'+n,{login:def?'admin':c.querySelector('[data-a-login]').value,password:def?'admin12345':c.querySelector('[data-a-pass]').value});if(r.ok){c.querySelector('[data-a-pass]').value='';editing=false}}
  else{r=await api('/api/'+a+'/'+n,{})}
  toast(r.message||'Готово')}catch(x){toast('Ошибка связи с панелью')}
 b.disabled=false;refresh()});
$('#saveAll').onclick=async()=>{const r=await saveCommon();$('#word').value='';toast(r.message||'Сохранено');refresh()};
$('#savePanel').onclick=async()=>{const r=await api('/api/panel_creds',{login:$('#pl').value,password:$('#pp').value});$('#pp').value='';toast(r.message);refresh()};
$('#tgcheck').onclick=async()=>{$('#tgres').textContent='Проверяю...';await saveCommon();const r=await api('/api/telegram_check',{});$('#tgres').textContent=r.message;$('#tgres').style.color=r.ok?'var(--ok)':'var(--warn)'};
function petals(n){const box=$('#petals');for(let i=0;i<n;i++){const p=document.createElement('i');p.className='petal';p.style.left=Math.random()*100+'vw';p.style.setProperty('--dx',(Math.random()*160-80)+'px');p.style.animationDuration=(4+Math.random()*4)+'s';p.style.animationDelay=Math.random()*1.5+'s';box.append(p);setTimeout(()=>p.remove(),9500)}}
const seq=['ArrowUp','ArrowUp','ArrowDown','ArrowDown','ArrowLeft','ArrowRight','ArrowLeft','ArrowRight','b','a'];let pos=0;
document.addEventListener('keydown',e=>{pos=(e.key===seq[pos]||e.key.toLowerCase()===seq[pos])?pos+1:(e.key===seq[0]?1:0);if(pos===seq.length){pos=0;petals(70);toast('Сакура зацвела')}});
let clicks=0;$('#mark').onclick=()=>{clicks++;clearTimeout($('#mark').t);$('#mark').t=setTimeout(()=>clicks=0,1500);if(clicks>=7){clicks=0;petals(30);toast('Ван!')}};
refresh();setInterval(refresh,2500);
</script></body></html>""".replace("__STYLE__", STYLE).replace("__ICONS__", ICONS_JS).replace("__LOGO__", LOGO)


class Panel(BaseHTTPRequestHandler):
    cfg = None
    sessions = {}      # токен сессии -> время окончания
    fails = []         # времена неудачных входов
    server_version = "Panel"

    def log_message(self, *a):
        pass

    def _host_ok(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0] if not (self.headers.get("Host") or "").startswith("[") else "[::1]"
        return host in ("127.0.0.1", "localhost", "[::1]")

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _token(self):
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return c["ps"].value if "ps" in c else ""

    def _authed(self):
        tok = self._token()
        exp = Panel.sessions.get(tok)
        if not tok or not exp or exp < time.time():
            Panel.sessions.pop(tok, None)
            return False
        return True

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, "forbidden", "text/plain")
        path = urllib.parse.urlparse(self.path).path
        if path == "/":
            if not self._authed():
                return self._send(200, LOGIN_PAGE, "text/html; charset=utf-8")
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if path == "/api/state" and self._authed():
            return self._send(200, json.dumps(state(Panel.cfg), ensure_ascii=False))
        self._send(401 if path.startswith("/api/") else 404, "{}")

    def _login(self, body):
        cfg = Panel.cfg
        now = time.time()
        Panel.fails = [t for t in Panel.fails if now - t < 300]
        if len(Panel.fails) >= 8:
            return self._send(429, json.dumps({"message": "Слишком много попыток. Подождите пять минут."}, ensure_ascii=False))
        good_login = secrets.compare_digest(str(body.get("login", "")).strip().lower(), cfg["panel_login"].lower())
        good_pw = check_pw(str(body.get("password", "")), cfg["panel_hash"])
        if not (good_login and good_pw):
            Panel.fails.append(now)
            return self._send(403, json.dumps({"message": "Неверный логин или пароль"}, ensure_ascii=False))
        tok = secrets.token_urlsafe(32)
        Panel.sessions[tok] = now + 12 * 3600
        self._send(200, '{"ok":true}', extra={"Set-Cookie": "ps=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200" % tok})

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-Panel") != "1":
            return self._send(403, '{"message":"Нет доступа"}')
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 20000)).decode("utf-8") or "{}")
        except ValueError:
            body = {}
        path = self.path
        if path == "/api/login":
            return self._login(body)
        if not self._authed():
            return self._send(401, '{"message":"Войдите заново"}')
        cfg = Panel.cfg
        msg = "Готово"
        ok = True
        if path == "/api/logout":
            Panel.sessions.pop(self._token(), None)
        elif path == "/api/panel_creds":
            login, pw = str(body.get("login", "")).strip(), str(body.get("password", ""))
            if not (3 <= len(login) <= 30):
                ok, msg = False, "Логин: от 3 до 30 знаков"
            elif len(pw) < 8:
                ok, msg = False, "Пароль: не короче 8 знаков"
            else:
                cfg["panel_login"], cfg["panel_hash"], cfg["panel_default"] = login, hash_pw(pw), False
                save_cfg(cfg)
                Panel.sessions = {self._token(): time.time() + 12 * 3600}
                msg = "Доступ к панели изменён"
        elif path == "/api/save":
            if "common" in body:
                for k in ("secret_word", "tg_proxy", "tg_api", "max_api"):
                    if k in body["common"]:
                        cfg[k] = str(body["common"][k]).strip()
                msg = "Сохранено. Перезапустите системы, чтобы применить."
            if body.get("project") in PROJECTS:
                pc = cfg[body["project"]]
                for k, v in (body.get("values") or {}).items():
                    if k == "port":
                        try:
                            pc["port"] = max(1024, min(65535, int(v)))
                        except ValueError:
                            msg = "Порт должен быть числом от 1024 до 65535"
                    elif k in ("token", "pay_token", "max_token"):
                        pc[k] = str(v).strip()
                if msg == "Готово":
                    msg = "Сохранено. Нажмите «Перезапустить», чтобы применить."
            save_cfg(cfg)
        elif path.startswith("/api/start/") and path.split("/")[-1] in PROJECTS:
            msg = start(path.split("/")[-1], cfg)
        elif path.startswith("/api/stop/") and path.split("/")[-1] in PROJECTS:
            msg = stop(path.split("/")[-1])
        elif path.startswith("/api/restart/") and path.split("/")[-1] in PROJECTS:
            name = path.split("/")[-1]
            stop(name)
            msg = start(name, cfg)
        elif path.startswith("/api/admin/") and path.split("/")[-1] in PROJECTS:
            ok, msg = set_admin(path.split("/")[-1], str(body.get("login", "")), str(body.get("password", "")), cfg)
        elif path == "/api/telegram_check":
            ok, msg = telegram_check(cfg)
        else:
            return self._send(404, "{}")
        self._send(200, json.dumps({"ok": ok, "message": msg}, ensure_ascii=False))


def main():
    cfg = load_cfg()
    Panel.cfg = cfg
    port = PANEL_PORT
    while True:
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", port), Panel)
            break
        except OSError:
            port += 1
            if port > PANEL_PORT + 20:
                print("Не удалось занять порт для панели.")
                return 1
    url = "http://127.0.0.1:%d" % port
    for name in PROJECTS:
        pc = cfg[name]
        if pc.get("autostart") and (HERE / PROJECTS[name]["dir"] / "run.py").exists():
            print(PROJECTS[name]["title"] + ":", start(name, cfg))
    print("\n" + "=" * 64)
    print("Панель управления готова. Откройте этот адрес в браузере:")
    print("  " + url)
    print("Вход: логин и пароль панели (по умолчанию admin / admin123123123, смените в панели).")
    print("Остановить всё: Ctrl+C")
    print("=" * 64 + "\n", flush=True)
    try:
        if os.name == "nt" or os.environ.get("DISPLAY"):
            webbrowser.open(url)
    except Exception:
        pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for name in list(procs):
            stop(name)
    return 0


def safe_main():
    """Окно не должно закрываться молча: любую ошибку показываем и ждём Enter."""
    try:
        code = main()
    except KeyboardInterrupt:
        return 0
    except Exception:
        import traceback
        print("\n" + "=" * 64)
        print("Программа остановилась из-за ошибки. Покажите этот текст разработчику:\n")
        traceback.print_exc()
        print("=" * 64)
        code = 1
    if code:
        try:
            input("\nНажмите Enter, чтобы закрыть окно...")
        except (EOFError, OSError):
            pass
    return code


if __name__ == "__main__":
    sys.exit(safe_main())
