"""anstar3200: сам запускает сайты (Хин-мир, РКШ) и туннели, следит за ними и перезапускает при сбоях.

    python keeper.py                 запустить всё
    python keeper.py --only hin      только Хин-мир (или rksh)
    python keeper.py --no-tunnel     без внешнего адреса, только свой сервер
    python keeper.py --install-boot  автозапуск (телефон: Termux:Boot; Windows, Linux, Mac: при входе в систему)
    python keeper.py --remove-boot   выключить автозапуск
    python keeper.py --tuzy-login    войти в аккаунт Tuzy
    python keeper.py --disk-code КОД подключить это устройство к Unmet Диску (дальше anstar3200 запускает его сам)
    python keeper.py --no-gui        в Termux не открывать окно Termux:GUI
    python keeper.py --plain         простой вывод без рамок (если терминал показывает мусор)

Работает в Termux и на компьютере (Windows, Linux, Mac). Настройки лежат в keeper.json рядом с программой.
Текущие внешние адреса пишутся в public_urls.txt и public_urls.json.
"""
import json
import os
import shlex
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONF = HERE / "keeper.json"
LOGS = HERE / "logs"
IS_WIN = os.name == "nt"
VERSION = "2.0"
BUILD = "2026-12-01"
IS_TERMUX = "com.termux" in os.environ.get("PREFIX", "") or Path("/data/data/com.termux").exists()

DEFAULT_CONF = {
    "projects": [
        {"id": "hin", "title": "Хин-мир", "dir": "hin-world", "port": 5000, "enabled": True, "tunnel": True, "tuzi": True, "tuzi_domain": "hin.tuzy.dev"},
        {"id": "rksh", "title": "РКШ", "dir": "rksh", "port": 5100, "enabled": True, "tunnel": True, "tuzi": True, "tuzi_domain": "rcsh.tuzy.dev"},
        {"id": "unmet", "title": "Unmet Диск", "dir": "unmet-disk", "port": 5200, "enabled": True, "tunnel": True, "tuzi": True, "tuzi_domain": "diskum.tuzy.dev"},
        {"id": "provera", "title": "Проверка", "dir": "provera", "port": 5300, "enabled": True, "tunnel": True, "tuzi": True, "tuzi_domain": "provera.tuzy.dev"},
        {"id": "termuxgui", "title": "TermuxGUI", "dir": "termuxgui", "port": 5400, "enabled": True, "tunnel": True, "tuzi": True, "tuzi_domain": "termuxgui.tuzy.dev"},
        {"id": "lego", "title": "Anstar OS (Lego)", "dir": "lego", "port": 5500, "enabled": True, "tunnel": True, "tuzi": True, "tuzi_domain": "lego.tuzy.dev"},
        {"id": "blebridge", "title": "Мост Bluetooth (Apitor)", "dir": "blebridge", "port": 5510, "enabled": True, "tunnel": False, "tuzi": False, "tuzi_domain": ""},
    ],
    "tuzi_cmd": "tuzy http {port} --name {name}",
    "panel_tuzy": "anmed.tuzy.dev",
    "panel_remote": True,
    "open_browser": True,
    "tunnel_order": ["ssh", "cloudflared"],
    "tunnel_choice": "auto",
    "tunnel_ask": True,
    "domain_url": "",
    "tunnel_cmd": "",
    "ngrok_token": "",
    "notify_tg_token": "",
    "notify_tg_chat": "",
    "tg_api": "",
    "check_every": 5,
    "panel_enabled": True,
    "panel_port": 8099,
    "panel_login": "Anmed",
    "max_upload_mb": 2048,
    "rotate_minutes": 0,
    "handoff_seconds": 120,
    "disk_agent": {"enabled": True, "folder": "", "readonly": False, "screen": False, "control": False, "code": ""},
}


# ---------------------------------------------------------------- вывод

def fix_console():
    """Кракозябры в терминале чаще всего из-за кодировки: включаем UTF-8 везде, где это возможно."""
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["PYTHONUTF8"] = "1"
    os.environ.setdefault("LANG", "C.UTF-8")
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if IS_WIN:
        try:
            os.system("chcp 65001 >NUL")
            import ctypes
            k = ctypes.windll.kernel32
            k.SetConsoleOutputCP(65001)
            k.SetConsoleMode(k.GetStdHandle(-11), 7)  # цвета ANSI в новых консолях Windows
        except Exception:
            pass


class Style:
    def __init__(self, plain):
        self.plain = plain
        self.on = not plain and sys.stdout.isatty()

    def c(self, code, text):
        return "\x1b[%sm%s\x1b[0m" % (code, text) if self.on else text

    def green(self, t): return self.c("38;5;78", t)
    def red(self, t): return self.c("38;5;203", t)
    def gold(self, t): return self.c("38;5;179", t)
    def blue(self, t): return self.c("38;5;111", t)
    def dim(self, t): return self.c("38;5;245", t)
    def bold(self, t): return self.c("1", t)


def vlen(s):
    return len(re.sub(r"\x1b\[[0-9;]*m", "", s))


def fit(s, n):
    """Обрезать/дополнить строку до n видимых символов (цветовые коды не считаются)."""
    out, seen, i = [], 0, 0
    while i < len(s) and seen < n:
        m = re.match(r"\x1b\[[0-9;]*m", s[i:])
        if m:
            out.append(m.group(0)); i += len(m.group(0)); continue
        out.append(s[i]); seen += 1; i += 1
    return "".join(out) + (("\x1b[0m" if "\x1b" in s else "") + " " * (n - seen))


# ---------------------------------------------------------------- настройки

def load_conf():
    conf = json.loads(json.dumps(DEFAULT_CONF))
    if CONF.exists():
        try:
            user = json.loads(CONF.read_text(encoding="utf-8-sig"))
            for k, v in user.items():
                conf[k] = v
            have = {x.get("id"): x for x in conf.get("projects", [])}
            for d in DEFAULT_CONF["projects"]:
                if d["id"] not in have:
                    conf["projects"].append(dict(d))
                else:
                    for k2 in ("tuzi", "tuzi_domain", "tunnel"):
                        have[d["id"]].setdefault(k2, d[k2])
            da = dict(DEFAULT_CONF["disk_agent"])
            da.update(conf.get("disk_agent") or {})
            conf["disk_agent"] = da
            if not conf.get("tuzi_cmd") or str(conf["tuzi_cmd"]).strip() in ("tuzi http {port}", "tuzy http {port}"):
                conf["tuzi_cmd"] = DEFAULT_CONF["tuzi_cmd"]
        except Exception as e:
            print("Файл keeper.json повреждён (%s), беру настройки по умолчанию." % e)
    else:
        try:
            CONF.write_text(json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    return conf


def log_to(name, line):
    try:
        LOGS.mkdir(exist_ok=True)
        f = LOGS / (name + ".log")
        if f.exists() and f.stat().st_size > 1_000_000:
            f.replace(LOGS / (name + ".old.log"))
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line.rstrip() + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- процессы

def kill_tree(p):
    if not p or p.poll() is not None:
        return
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(os.getpgid(p.pid), signal.SIGTERM)
            try:
                p.wait(3)
            except Exception:
                os.killpg(os.getpgid(p.pid), signal.SIGKILL)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def spawn(cmd, cwd, env=None, keep_stdin=False):
    # у туннеля ввод должен оставаться открытым: если он закрыт, сервер туннелей завершает сеанс через считанные секунды
    kw = {"cwd": str(cwd), "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
          "stdin": subprocess.PIPE if keep_stdin else subprocess.DEVNULL, "env": env or os.environ.copy()}
    if IS_WIN:
        kw["creationflags"] = 0x00000200  # CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw)


class Service:
    """Один процесс под присмотром: перезапуск при падении, пауза между попытками растёт, потом сбрасывается."""

    def __init__(self, name, make_cmd, cwd, env=None, on_line=None, keep_stdin=False, on_exit=None):
        self.name, self.make_cmd, self.cwd, self.env, self.on_line = name, make_cmd, cwd, env, on_line
        self.keep_stdin, self.on_exit = keep_stdin, on_exit
        self.proc = None
        self.started = 0.0
        self.restarts = 0
        self.fails = 0
        self.next_try = 0.0
        self.tail = deque(maxlen=40)
        self.state = "ожидание"
        self.stop = False
        self.paused = False

    def _reader(self, p):
        try:
            for raw in iter(p.stdout.readline, b""):
                line = raw.decode("utf-8", "replace").rstrip()
                if not line:
                    continue
                self.tail.append(line)
                log_to(self.name, line)
                if self.on_line:
                    try:
                        self.on_line(line)
                    except Exception:
                        pass
        except Exception:
            pass

    def tick(self):
        if self.stop:
            return
        now = time.time()
        if self.paused:
            self.state = "остановлен из панели"
            if self.proc and self.proc.poll() is None:
                kill_tree(self.proc)
            self.proc = None
            return
        if self.proc and self.proc.poll() is None:
            self.state = "работает"
            if now - self.started > 60:
                self.fails = 0
            return
        if self.proc is not None:
            code = self.proc.returncode
            self.proc = None
            self.fails += 1
            self.next_try = now + min(60, 2 ** min(self.fails, 6))
            self.state = "сбой (код %s), перезапуск через %d с" % (code, self.next_try - now)
            log_to(self.name, "процесс завершился с кодом %s" % code)
            if self.on_exit:
                try:
                    self.on_exit(code, list(self.tail)[-3:])
                except Exception:
                    pass
        if now >= self.next_try:
            try:
                cmd = self.make_cmd()
                if not cmd:
                    self.state = "нечего запускать"
                    self.next_try = now + 30
                    return
                self.proc = spawn(cmd, self.cwd, self.env, self.keep_stdin)
                self.started = now
                if self.fails:
                    self.restarts += 1
                threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
                self.state = "запускается"
            except Exception as e:
                self.fails += 1
                self.next_try = now + min(60, 2 ** min(self.fails, 6))
                self.state = "не удалось запустить: %s" % e
                log_to(self.name, self.state)

    def shutdown(self):
        self.stop = True
        kill_tree(self.proc)
        self.state = "остановлен"

    def restart(self):
        kill_tree(self.proc)


URL_RE = re.compile(r"https://[a-zA-Z0-9][a-zA-Z0-9.-]*\.(?:lhr\.life|localhost\.run|trycloudflare\.com|serveo\.net|pinggy\.link|pinggy\.io|loca\.lt)[^\s'\"]*")


# ---- выбор туннеля при запуске ----
TUN_LIST = [
    ("auto", "Автоматически", "", "перебор доступных способов"),
    ("tuzi", "Tuzy", "tuzy", "постоянный адрес tuzy.dev (нужен tuzy login)"),
    ("cloudflared", "Cloudflare", "cloudflared", "временный адрес trycloudflare.com"),
    ("ssh", "localhost.run", "ssh", "временный адрес, нужен только ssh"),
    ("serveo", "Serveo", "ssh", "временный адрес serveo, нужен только ssh"),
    ("pinggy", "Pinggy", "ssh", "временный адрес pinggy.link, нужен только ssh"),
    ("ngrok", "ngrok", "ngrok", "адрес ngrok (нужна программа и вход: ngrok config add-authtoken)"),
    ("custom", "Своя команда", "", "любая программа туннеля, адрес берётся из её вывода"),
    ("domain", "Свой домен", "", "ваш домен уже направлен на этот компьютер, туннель не нужен"),
]
TUN_IDS = [x[0] for x in TUN_LIST]
URL_ANY = re.compile(r"https?://[A-Za-z0-9._~:/?#@!$&'()*+,;=%-]+")
EXT_HOSTS = {
    "serveo": (".serveo.net", ".serveousercontent.com"),
    "pinggy": (".pinggy.link", ".pinggy.io", ".pinggy.online"),
    "ngrok": (".ngrok-free.app", ".ngrok-free.dev", ".ngrok.app", ".ngrok.dev", ".ngrok.io"),
}

def ext_cmd(m, port, token="", custom=""):
    """Команды новых способов туннеля или None, если способ не внешний."""
    if m == "serveo":
        return ["ssh", "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=20", "-o", "ExitOnForwardFailure=yes", "-R", "80:localhost:%d" % port, "serveo.net"]
    if m == "pinggy":
        return ["ssh", "-p", "443", "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=20", "-o", "ExitOnForwardFailure=yes", "-R0:localhost:%d" % port, "a.pinggy.io"]
    if m == "ngrok":
        return ["ngrok", "http", str(port), "--log=stdout"] + (["--authtoken", token] if token else [])
    if m == "custom" and custom:
        parts = custom.replace("{port}", str(port))
        return parts if os.name == "nt" else shlex.split(parts)
    return None

def ext_url(m, line):
    """Адрес из строки вывода туннеля для новых способов, иначе пусто."""
    for u in URL_ANY.findall(line):
        u = u.rstrip(".,)\"'")
        host = re.sub(r"^https?://", "", u).split("/")[0].split(":")[0].lower()
        if host in ("localhost", "127.0.0.1") or host.startswith("localhost"):
            continue
        if m in EXT_HOSTS:
            if host.endswith(EXT_HOSTS[m]) and not host.startswith(("dashboard.", "api.", "admin.", "www.")):
                return "https://" + host
            continue
        if m == "custom":
            return u
    return ""

def ask_timeout(prompt, sec):
    """Спросить строку; если никто не ответил за sec секунд, вернуть None (запуск без клавиатуры).
    Без фоновых потоков: поток, застрявший в input(), на Windows мог блокировать консоль после меню."""
    sys.stdout.write(prompt); sys.stdout.flush()
    end = time.time() + sec
    try:
        if os.name == "nt":
            import msvcrt
            buf = []
            while time.time() < end:
                if not msvcrt.kbhit():
                    time.sleep(0.05)
                    continue
                ch = msvcrt.getwch()
                if ch in ("\r", "\n"):
                    sys.stdout.write("\n"); sys.stdout.flush()
                    return "".join(buf)
                if ch == "\x03":
                    raise KeyboardInterrupt
                if ch in ("\x00", "\xe0"):
                    msvcrt.getwch()
                    continue
                if ch == "\x08":
                    if buf:
                        buf.pop(); sys.stdout.write("\b \b"); sys.stdout.flush()
                    continue
                buf.append(ch); sys.stdout.write(ch); sys.stdout.flush()
            sys.stdout.write("\n"); sys.stdout.flush()
            return None
        import select
        while time.time() < end:
            r, _, _ = select.select([sys.stdin], [], [], 0.2)
            if r:
                line = sys.stdin.readline()
                return line.rstrip("\r\n") if line else None
        sys.stdout.write("\n"); sys.stdout.flush()
        return None
    except (EOFError, OSError, ValueError):
        return None

def choose_tunnel(conf, save, force=False, wait=15):
    """Меню выбора туннеля. conf: tunnel_choice, tunnel_cmd, domain_url, ngrok_token. save() записывает настройки."""
    cur = conf.get("tunnel_choice") or ""
    if not sys.stdin or not sys.stdin.isatty():
        return
    if cur and not force and not conf.get("tunnel_ask", True):
        return
    print("\nВыберите туннель для внешнего адреса:")
    for i, (tid, name, prog, note) in enumerate(TUN_LIST, 1):
        ok = (not prog) or shutil.which(prog)
        print("  %d. %-14s %s%s%s" % (i, name, note, "  [выбран]" if tid == (cur or "auto") else "", "" if ok else "  (нет программы %s)" % prog))
    ans = ask_timeout("Номер или Enter, чтобы оставить «%s» (через %d с выберется само): " % (next(n for t, n, _, _ in TUN_LIST if t == (cur or "auto")), wait), wait)
    print()
    ans = (ans or "").strip()
    if ans.isdigit() and 1 <= int(ans) <= len(TUN_LIST):
        cur = TUN_IDS[int(ans) - 1]
    elif ans in TUN_IDS:
        cur = ans
    elif ans:
        print("Не понял выбор, оставляю прежний.")
    conf["tunnel_choice"] = cur or "auto"
    if cur == "custom":
        v = ask_timeout("Команда туннеля, {port} заменится портом сайта [%s]: " % (conf.get("tunnel_cmd") or ""), 60)
        if v and v.strip(): conf["tunnel_cmd"] = v.strip()
    if cur == "domain":
        v = ask_timeout("Ваш домен, например site.example.ru (для нескольких сайтов: {id}.example.ru) [%s]: " % (conf.get("domain_url") or ""), 60)
        if v and v.strip(): conf["domain_url"] = v.strip()
    if cur == "ngrok" and not conf.get("ngrok_token") and not shutil.which("ngrok"):
        print("Программа ngrok не найдена: скачайте с ngrok.com и выполните ngrok config add-authtoken ВАШ_ТОКЕН.")
    ask = ask_timeout("Спрашивать выбор при каждом запуске? [д/Н]: ", 10)
    conf["tunnel_ask"] = bool(ask and ask.strip().lower() in ("д", "y", "да", "yes", "1"))
    save()
    print("Туннель: %s\n" % next(n for t, n, _, _ in TUN_LIST if t == conf["tunnel_choice"]))


TUZI_WORDS = ("ready", "online", "connected", "forwarding", "started", "listening", "готов", "подключ")


class NullService:
    """Заглушка для внутренних адресов (сама панель): процесса нет, следить не за чем."""
    proc = None
    state = "работает"
    restarts = 0
    paused = False
    fails = 0
    next_try = 0

    def tick(self): pass
    def restart(self): pass
    def shutdown(self): pass


class Tunnel:
    GLOBAL = {}
    """Туннель наружу. Пробует способы по очереди; если один не даёт адрес за минуту, берёт следующий."""

    def __init__(self, project, order, on_url):
        self.project, self.order, self.on_url = project, order, on_url
        self.method_i = 0
        self.url = ""
        self.last_url_time = 0.0
        self.svc = Service("tunnel-" + project["id"], self._cmd, HERE, on_line=self._line, keep_stdin=True, on_exit=self._exited)
        self.method = ""
        self.exit_note = ""
        self.spare, self.spare_url, self.spare_t0, self.handoff_at = None, "", 0.0, 0

    def _available(self):
        out = []
        cfg = self.project
        order = list(self.order)
        if cfg.get("tuzi") and "tuzi" not in order:
            order = ["tuzi"] + order
        # постоянный домен: сначала именной туннель Cloudflare или статический домен ngrok, потом временные
        if cfg.get("domain") and cfg.get("ngrok_token"):
            order = ["ngrok"] + order
        if cfg.get("domain") and cfg.get("cloudflared_token"):
            order = ["named"] + order
        ch = self.GLOBAL.get("tunnel_choice") or "auto"
        if ch in ("serveo", "pinggy", "ssh", "cloudflared", "ngrok", "custom", "tuzi"):
            pick = {"ngrok": "ngrokf"}.get(ch, ch)
            if ch == "ngrok" and cfg.get("domain") and cfg.get("ngrok_token"): pick = "ngrok"
            order = [pick]
            cfg = dict(cfg, tuzi=(ch == "tuzi"), tuzi_fallback=True)
        if cfg.get("tuzi") and not cfg.get("tuzi_fallback"):
            # выбран Тузи: другие туннели не включаем, чтобы адрес не менялся
            order = ["tuzi"]
        for m in order:
            if m == "named" and cfg.get("cloudflared_token") and shutil.which("cloudflared"):
                out.append(m)
            elif m == "ngrok" and cfg.get("ngrok_token") and cfg.get("domain") and shutil.which("ngrok"):
                out.append(m)
            if m == "tuzi" and self._tuzi_cmd() and shutil.which(self._tuzi_cmd()[0]):
                out.append(m)
            if m in ("serveo", "pinggy", "ssh") and shutil.which("ssh"):
                out.append(m)
            elif m == "ngrokf" and shutil.which("ngrok"):
                out.append(m)
            elif m == "custom" and self.GLOBAL.get("tunnel_cmd"):
                out.append(m)
            elif m == "cloudflared" and shutil.which("cloudflared"):
                out.append(m)
        return out

    def _tuzi_cmd(self):
        raw = self.project.get("tuzi_cmd") or self.GLOBAL.get("tuzi_cmd") or "tuzy http {port} --name {name}"
        try:
            parts = shlex.split(str(raw), posix=not IS_WIN)
        except ValueError:
            return []
        dom = re.sub(r"^https?://", "", str(self.project.get("tuzi_domain") or "")).strip("/")
        name = (dom.split(".")[0] if dom else "") or str(self.project.get("id", ""))
        return [x.replace("{port}", str(self.project["port"])).replace("{domain}", dom).replace("{name}", name) for x in parts]

    def _cmd(self):
        av = self._available()
        if not av:
            return None
        self.method = av[self.method_i % len(av)]
        self.url = ""
        return self._build(self.method)

    def _build(self, method):
        port = self.project["port"]
        if method == "tuzi":
            return self._tuzi_cmd()
        if method == "named":
            return ["cloudflared", "tunnel", "--no-autoupdate", "run", "--token", self.project["cloudflared_token"]]
        if method == "ngrok":
            host = re.sub(r"^https?://", "", self.project["domain"]).strip("/")
            return ["ngrok", "http", "--authtoken", self.project["ngrok_token"], "--url=" + host, str(port), "--log=stdout"]
        if method in ("serveo", "pinggy", "ngrokf", "custom"):
            return ext_cmd({"ngrokf": "ngrok"}.get(method, method), port, self.GLOBAL.get("ngrok_token", ""), self.GLOBAL.get("tunnel_cmd", ""))
        if method == "ssh":
            return ["ssh", "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=20",
                    "-o", "ServerAliveCountMax=3", "-o", "ExitOnForwardFailure=yes", "-o", "UserKnownHostsFile=" + str(HERE / "known_hosts"),
                    "-R", "80:localhost:%d" % port, "nokey@localhost.run"]
        return ["cloudflared", "tunnel", "--no-autoupdate", "--url", "http://localhost:%d" % port]

    def _exited(self, code, lines):
        self.exit_note = "туннель %s завершился (код %s): %s" % (self.method, code, " | ".join(x[:80] for x in lines) or "без сообщений")
        self.url = ""

    def _line(self, line):
        if self.method in ("named", "ngrok"):
            if not self.url and (("Registered tunnel connection" in line) or ("started tunnel" in line)):
                self.url = self.project["domain"].rstrip("/")
                self.last_url_time = time.time()
                self.on_url(self.project, self.url)
            return
        if self.method == "tuzi":
            m = re.search(r"https?://[^\s'\"<>]+", line)
            url = m.group(0).rstrip(".,)") if m else ""
            if not url and self.project.get("tuzi_domain") and any(w in line.lower() for w in TUZI_WORDS):
                url = "https://" + re.sub(r"^https?://", "", self.project["tuzi_domain"]).strip("/")
            if url and not self.url and "localhost" not in url and "127.0.0.1" not in url:
                self.url = url
                self.last_url_time = time.time()
                self.on_url(self.project, url)
            return
        if self.method in ("serveo", "pinggy", "ngrokf", "custom"):
            url = ext_url({"ngrokf": "ngrok"}.get(self.method, self.method), line)
            if url and not self.url:
                self.url = url
                self.last_url_time = time.time()
                self.on_url(self.project, url)
            return
        m = URL_RE.search(line)
        if m:
            url = m.group(0).rstrip(".,)")
            if "admin.localhost.run" in url or "localhost.run/docs" in url or "api.trycloudflare" in url:
                return
            if not self.url:
                self.url = url
                self.last_url_time = time.time()
                self.on_url(self.project, url)

    @staticmethod
    def _pick_url(line):
        m = URL_RE.search(line)
        if not m:
            return ""
        url = m.group(0).rstrip(".,)")
        if "admin.localhost.run" in url or "localhost.run/docs" in url or "api.trycloudflare" in url:
            return ""
        return url

    def rotate(self, minutes, handoff):
        """Плавный переезд: поднимаем второй туннель, сообщаем сайту новый адрес, через handoff секунд закрываем старый."""
        now = time.time()
        if not minutes or not self.url:
            return None
        if self.spare is None:
            if now - self.last_url_time > minutes * 60 and self._available():
                self.spare_url, self.spare_t0, self.handoff_at = "", now, 0
                m = self.method or self._available()[0]

                def grab(line):
                    if not self.spare_url:
                        self.spare_url = self._pick_url(line)
                self.spare = Service("tunnel-" + self.project["id"] + "-new", lambda: self._build(m), HERE, on_line=grab, keep_stdin=True)
            return None
        self.spare.tick()
        if self.spare_url and not self.handoff_at:
            self.handoff_at = now + handoff
            self.on_url(self.project, self.spare_url)
            return "переезд на " + self.spare_url
        if not self.spare_url and now - self.spare_t0 > 90:
            self.spare.shutdown()
            self.spare = None
            self.last_url_time = now - minutes * 60 + 300  # повторим через 5 минут
            return "запасной туннель не дал адрес"
        if self.handoff_at and now >= self.handoff_at:
            self.svc.shutdown()
            self.svc, self.url, self.last_url_time = self.spare, self.spare_url, now
            self.svc.name = "tunnel-" + self.project["id"]
            self.svc.on_line, self.svc.on_exit = self._line, self._exited
            self.spare, self.handoff_at = None, 0
            return "старый адрес закрыт"
        return None

    def tick(self):
        self.svc.tick()
        # именной туннель живёт, но строки о подключении не было: считаем, что домен работает
        if self.svc.proc and self.method in ("named", "ngrok") and not self.url and time.time() - self.svc.started > 25 and self.svc.proc.poll() is None:
            self.url = self.project["domain"].rstrip("/")
            self.last_url_time = time.time()
            self.on_url(self.project, self.url)
        # если за 70 секунд после запуска адреса нет, пробуем другой способ
        if self.svc.proc and not self.url and time.time() - self.svc.started > 70 and len(self._available()) > 1:
            self.method_i += 1
            self.svc.restart()


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.5):
            return True
    except OSError:
        return False


def http_ok(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=3) as r:
            return r.status == 200
    except urllib.error.HTTPError:
        return True  # сайт отвечает, просто без адреса /healthz
    except Exception:
        return False


# ---------------------------------------------------------------- уведомление о новом адресе

def notify_tg(conf, text):
    token, chat = conf.get("notify_tg_token"), conf.get("notify_tg_chat")
    if not token or not chat:
        return
    base = (conf.get("tg_api") or os.environ.get("TG_API") or "https://api.telegram.org").rstrip("/")
    try:
        data = json.dumps({"chat_id": chat, "text": text}).encode()
        req = urllib.request.Request("%s/bot%s/sendMessage" % (base, token), data=data, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:
        log_to("keeper", "уведомление не отправлено: %s" % e)


# ---------------------------------------------------------------- anstar3200

class Keeper:
    def __init__(self, conf, only, no_tunnel, plain):
        self.conf = conf
        self.st = Style(plain)
        self.plain = plain
        self.started = time.time()
        self.urls = {}
        Tunnel.GLOBAL = conf
        self.items = []
        self.events = deque(maxlen=6)
        self.running = True
        self.panel = None
        self.panel_urls = []
        for p in conf["projects"]:
            if not p.get("enabled", True) or (only and p["id"] != only):
                continue
            d = HERE / p["dir"]
            if not (d / "run.py").exists():
                self.event("Папка %s не найдена, пропускаю %s" % (p["dir"], p["title"]))
                continue
            env = os.environ.copy()
            env["PORT"] = str(p["port"])
            env.setdefault(p["id"].upper() + "_DATA", str(d / "data"))
            if p.get("domain"):
                env[p["id"].upper() + "_SITE_URL"] = p["domain"].rstrip("/")
            def _addr(pr):
                v = (pr.get("domain") or "").rstrip("/")
                if not v and pr.get("tuzi_domain"):
                    v = "https://" + pr["tuzi_domain"]
                return v
            hin = next((x for x in self.conf["projects"] if x["id"] == "hin"), None)
            if hin and _addr(hin):
                env.setdefault("ANSTAR_HIN_URL", _addr(hin))
            if self.conf.get("panel_tuzy"):
                env.setdefault("ANSTAR_CLOUD_URL", "https://" + self.conf["panel_tuzy"])
            for k2, v2 in (p.get("env") or {}).items():
                env[str(k2)] = str(v2)
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUNBUFFERED"] = "1"
            env["PYTHONUTF8"] = "1"
            srv = Service("site-" + p["id"], lambda d=d: [sys.executable, "-u", str(d / "run.py")], d, env)
            tun = None
            own_route = p.get("domain") and not p.get("cloudflared_token") and not p.get("ngrok_token") and p.get("tunnel") is not True
            if p.get("tunnel", True) and not no_tunnel and not own_route:
                tun = Tunnel(p, conf.get("tunnel_order", ["ssh", "cloudflared"]), self.new_url)
            self.items.append({"p": p, "srv": srv, "tun": tun, "ok": False})
        self.agent = self._make_agent()
        self.load_urls()

    def _make_agent(self, quiet=False):
        """Программа устройства Unmet Диска под присмотром anstar3200 (после подключения по коду)."""
        da = self.conf.get("disk_agent") or {}
        un = next((x for x in self.items if x["p"]["id"] == "unmet"), None)
        if not da.get("enabled", True) or not un:
            return None
        d = HERE / un["p"]["dir"]
        if not (d / "agent.py").exists():
            return None
        paired = (Path.home() / ".unmet-device.json").exists()
        if not paired and not str(da.get("code") or "").strip():
            if not quiet:
                self.event("Диск: программа устройства ждёт код (python keeper.py --disk-code КОД)")
            return None
        folder = Path(da.get("folder") or (HERE / "Мои файлы диска")).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        keeper = self

        def cmd():
            c = [sys.executable, "-u", str(d / "agent.py"), "--hub", "http://127.0.0.1:%d" % un["p"]["port"], "--folder", str(folder)]
            code = str((keeper.conf.get("disk_agent") or {}).get("code") or "").strip()
            if code and not (Path.home() / ".unmet-device.json").exists():
                c += ["--code", code]
            for flag in ("readonly", "screen", "control"):
                if da.get(flag):
                    c.append("--" + flag)
            return c

        def on_line(line):
            if "подключено" in line:
                keeper.event("Диск: устройство подключено")
                try:
                    c2 = json.loads(CONF.read_text(encoding="utf-8-sig"))
                    if (c2.get("disk_agent") or {}).get("code"):
                        c2["disk_agent"]["code"] = ""
                        CONF.write_text(json.dumps(c2, ensure_ascii=False, indent=2), encoding="utf-8")
                    keeper.conf["disk_agent"]["code"] = ""
                except Exception:
                    pass

        env = os.environ.copy()
        env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"})
        return Service("disk-agent", cmd, d, env, on_line=on_line)

    def add_internal_tunnel(self, pid, title, port, domain):
        p = {"id": pid, "title": title, "dir": "", "port": port, "enabled": True, "tunnel": True, "tuzi": True,
             "tuzi_domain": domain, "internal": True}
        tun = Tunnel(p, self.conf.get("tunnel_order", ["ssh", "cloudflared"]), self.new_url)
        self.items.append({"p": p, "srv": NullService(), "tun": tun, "ok": True})

    def event(self, text):
        line = time.strftime("%H:%M:%S ") + text
        self.events.append(line)
        log_to("keeper", text)

    def load_urls(self):
        f = HERE / "public_urls.json"
        if f.exists():
            try:
                self.urls = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                self.urls = {}

    def new_url(self, project, url):
        self.urls[project["id"]] = url
        self.event("Новый адрес %s: %s" % (project["title"], url))
        try:
            (HERE / "public_urls.json").write_text(json.dumps(self.urls, ensure_ascii=False, indent=2), encoding="utf-8")
            lines = ["%s: %s" % (next((x["p"]["title"] for x in self.items if x["p"]["id"] == k), k), v) for k, v in self.urls.items()]
            (HERE / "public_urls.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception as e:
            self.event("Не удалось записать адреса: %s" % e)
        for it in self.items:
            if it["p"]["id"] == project["id"] and not it["p"].get("internal"):
                try:
                    data = HERE / it["p"]["dir"] / "data"
                    data.mkdir(exist_ok=True)
                    (data / "public_url.txt").write_text(url, encoding="utf-8")
                except Exception as e:
                    self.event("Не удалось сообщить сайту новый адрес: %s" % e)
        threading.Thread(target=notify_tg, args=(self.conf, "Новый адрес сайта %s:\n%s" % (project["title"], url)), daemon=True).start()

    # --- панель
    def render(self):
        st, W = self.st, 74
        try:
            W = max(50, min(86, shutil.get_terminal_size((74, 30)).columns - 1))
        except Exception:
            pass
        up = int(time.time() - self.started)
        h, m = up // 3600, up % 3600 // 60
        tl, tr, bl, br, hz, vt = ("╭", "╮", "╰", "╯", "─", "│") if not self.plain else ("+", "+", "+", "+", "-", "|")
        out = []

        def line(s=""):
            out.append(st.dim(vt) + " " + fit(s, W - 4) + " " + st.dim(vt))

        out.append(st.dim(tl + hz * (W - 2) + tr))
        line(st.gold(st.bold("anstar3200 сайтов")) + st.dim("   версия %s   работает %d ч %02d мин" % (VERSION, h, m)))
        out.append(st.dim("├" + hz * (W - 2) + "┤") if not self.plain else st.dim("+" + hz * (W - 2) + "+"))
        if not self.items:
            line("Нет проектов для запуска. Проверьте keeper.json.")
        for it in self.items:
            p, srv, tun = it["p"], it["srv"], it["tun"]
            ok = it["ok"]
            dot = st.green("●") if ok and not self.plain else st.green("[ok]") if ok else st.red("●") if not self.plain else st.red("[--]")
            line(dot + " " + st.bold(p["title"]) + st.dim("   порт %d" % p["port"]) + st.dim("   перезапусков: %d" % srv.restarts))
            line("  " + st.dim("сайт:   ") + (st.green("отвечает") if ok else st.gold(srv.state)))
            if tun:
                url = tun.url or self.urls.get(p["id"], "")
                if tun.url:
                    line("  " + st.dim("адрес:  ") + st.blue(tun.url))
                else:
                    line("  " + st.dim("адрес:  ") + st.gold("получаю (%s)..." % (tun.method or "ждите")))
                    if url:
                        line("  " + st.dim("был:    ") + st.dim(url))
                line("  " + st.dim("туннель: ") + st.dim(tun.method or "-") + " " + st.dim(tun.svc.state))
            line("  " + st.dim("локально: http://127.0.0.1:%d" % p["port"]))
            out.append(st.dim("├" + hz * (W - 2) + "┤") if not self.plain else st.dim("+" + hz * (W - 2) + "+"))
        if self.panel_urls:
            line(st.bold("Панель: ") + st.blue(self.panel_urls[0]) + st.dim("  Anmed / Admin12345" if self.conf.get("panel_default") else ""))
            out.append(st.dim("├" + hz * (W - 2) + "┤") if not self.plain else st.dim("+" + hz * (W - 2) + "+"))
        line(st.dim("События"))
        for e in list(self.events)[-5:] or ["пока тихо"]:
            line(st.dim(e))
        out.append(st.dim(bl + hz * (W - 2) + br))
        out.append(st.dim("Остановить: Ctrl+C. Журналы: папка logs. Адреса: public_urls.txt"))
        return "\n".join(out)

    def draw(self):
        if getattr(self, "gui", None):
            return
        txt = self.render()
        if txt == getattr(self, "_last_txt", None):
            return
        self._last_txt = txt
        if self.st.on:
            body = "\n".join(l + "\x1b[K" for l in txt.split("\n"))
            sys.stdout.write("\x1b[H" + body + "\x1b[J\n")
        else:
            sys.stdout.write(txt + "\n\n")
        sys.stdout.flush()

    def loop(self):
        if self.st.on:
            sys.stdout.write("\x1b[2J")
        every = max(2, int(self.conf.get("check_every", 5)))
        last_check = 0.0
        last_draw = 0.0
        while self.running:
            now = time.time()
            for it in self.items:
                try:
                    it["srv"].tick()
                    if it["tun"]:
                        it["tun"].tick()
                        if it["tun"].exit_note:
                            self.event(it["tun"].exit_note)
                            it["tun"].exit_note = ""
                        msg = it["tun"].rotate(float(self.conf.get("rotate_minutes", 0) or 0), int(self.conf.get("handoff_seconds", 120) or 120))
                        if msg:
                            self.event("%s: %s" % (it["p"]["title"], msg))
                except Exception as e:
                    self.event("Ошибка слежения: %s" % e)
            if getattr(self, "agent", None) is None and now - getattr(self, "_agent_chk", 0) > 5:
                self._agent_chk = now
                try:
                    self.conf["disk_agent"].update({k: v for k, v in (json.loads(CONF.read_text(encoding="utf-8-sig")).get("disk_agent") or {}).items() if k == "code"})
                    self.agent = self._make_agent(True)
                except Exception:
                    pass
            if getattr(self, "agent", None):
                try:
                    if self.items and any(x["p"]["id"] == "unmet" and x["ok"] for x in self.items):
                        self.agent.tick()
                except Exception as e:
                    self.event("Ошибка слежения (диск): %s" % e)
            if now - last_check > every:
                last_check = now
                for it in self.items:
                    was = it["ok"]
                    it["ok"] = http_ok(it["p"]["port"])
                    if it["srv"].proc and it["srv"].proc.poll() is None and not it["ok"] and was:
                        # сервер жив как процесс, но не отвечает
                        it["bad"] = it.get("bad", 0) + 1
                        if it["bad"] >= 4:
                            self.event("%s не отвечает, перезапускаю" % it["p"]["title"])
                            it["srv"].restart()
                            it["bad"] = 0
                    else:
                        it["bad"] = 0
                    if it["ok"] and not was:
                        self.event("%s запущен" % it["p"]["title"])
                    if was and not it["ok"] and not (it["srv"].proc and it["srv"].proc.poll() is None):
                        self.event("%s остановился" % it["p"]["title"])
            interval = 1.0 if self.st.on else 20.0
            if now - last_draw >= interval:
                last_draw = now
                try:
                    self.draw()
                except Exception:
                    pass
            time.sleep(0.5)

    def stop_all(self):
        self.running = False
        if getattr(self, "agent", None):
            self.agent.shutdown()
        for it in self.items:
            if it["tun"]:
                it["tun"].svc.shutdown()
                if it["tun"].spare:
                    it["tun"].spare.shutdown()
            it["srv"].shutdown()


# ---------------------------------------------------------------- веб-панель управления (по IP в локальной сети)

import hashlib
import ipaddress
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

FILES_DIR_NAME = "данные"
PANEL_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AnstarPrograms</title><link rel="stylesheet" href="/s.css"></head><body><div id="app"></div><script src="/s.js"></script></body></html>"""

LIQUID_CSS = r"""/* Жидкое стекло: общий слой для всех сайтов. Подключается последним. */
*, *::before, *::after { -webkit-tap-highlight-color: transparent; }
button, .btn, a.btn, [role=button], nav a, .bottom a, .seg-in button, .iconbtn, .acc-it, .acc-btn, .chip, .tab, .role-card, a.card, .card.tap, .r.tap, .r.act, .spot-row, .logo, label.sw {
  -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; touch-action: manipulation; }
:focus:not(:focus-visible) { outline: none !important; }
button:focus, a:focus, [role=button]:focus { outline: none; }
button::-moz-focus-inner { border: 0; }
img, svg { -webkit-user-drag: none; }

/* линза: искажение того, что лежит под стеклом (Chrome, Android) */
html.lq .top, html.lq .bottom, html.lq .acc-menu, html.lq .modal, html.lq .spot-box, html.lq .sheet {
  -webkit-backdrop-filter: blur(10px) saturate(190%); backdrop-filter: url(#lq-warp) blur(10px) saturate(190%); }
html.lq .card.lens, html.lq .role-card, html.lq .hero { backdrop-filter: url(#lq-warp) blur(12px) saturate(190%); }

/* блик следует за пальцем или курсором */
.card, .modal, .top, .bottom, .list, .acc-menu, .role-card, .msg, .spot-box, .sheet { position: relative; }
.top { position: sticky; }
.bottom, .acc-menu { position: fixed; }
.card::after, .modal::after, .top::after, .bottom::after, .list::after, .acc-menu::after, .role-card::after, .msg::after, .spot-box::after {
  content: ""; position: absolute; inset: 0; border-radius: inherit; pointer-events: none; opacity: 0; transition: opacity .45s ease;
  background: radial-gradient(240px circle at var(--mx, 50%) var(--my, 0%), rgba(255,255,255,.55), rgba(255,255,255,.12) 40%, transparent 70%); mix-blend-mode: soft-light; }
.card:hover::after, .modal:hover::after, .top:hover::after, .bottom:hover::after, .list:hover::after, .acc-menu:hover::after, .role-card:hover::after, .lq-lit::after { opacity: 1; }
@media (prefers-color-scheme: dark) { .card::after, .modal::after, .top::after, .bottom::after, .list::after, .acc-menu::after, .role-card::after, .msg::after, .spot-box::after { mix-blend-mode: screen; background: radial-gradient(240px circle at var(--mx, 50%) var(--my, 0%), rgba(255,255,255,.16), transparent 70%); } }

/* желе: сжимается под пальцем и качается на отпускание */
.lq-down { transform: scale(.93, .88) !important; transition: transform .14s cubic-bezier(.2,.8,.3,1) !important; border-radius: 26px; }
.lq-up { animation: lq-jelly .62s cubic-bezier(.2,.9,.3,1) both; }
@keyframes lq-jelly { 0% { transform: scale(.93,.88); } 22% { transform: scale(1.07,1.1); } 42% { transform: scale(.97,.95); } 62% { transform: scale(1.025,1.03); } 82% { transform: scale(.995,.99); } 100% { transform: scale(1); } }

/* капля от касания */
button, .btn, a.btn, .chip, .iconbtn, .seg-in button, .hp-acts button { position: relative; overflow: hidden; }
.lq-drop { position: absolute; border-radius: 50%; pointer-events: none; background: radial-gradient(circle, rgba(255,255,255,.55), rgba(255,255,255,.18) 45%, transparent 66%); transform: scale(0); opacity: 1; animation: lq-drop .75s cubic-bezier(.2,.7,.3,1) forwards; }
@keyframes lq-drop { to { transform: scale(1); opacity: 0; } }

/* фоновые капли живые: меняют форму и плывут */
body::before, body::after { border-radius: 42% 58% 63% 37% / 41% 44% 56% 59%; animation: lq-morph 19s ease-in-out infinite alternate, lq-float 31s ease-in-out infinite alternate; }
body::after { animation-duration: 23s, 37s; animation-direction: alternate-reverse; }
@keyframes lq-morph { 0% { border-radius: 42% 58% 63% 37% / 41% 44% 56% 59%; } 50% { border-radius: 60% 40% 38% 62% / 55% 62% 38% 45%; } 100% { border-radius: 38% 62% 52% 48% / 62% 38% 62% 38%; } }
@keyframes lq-float { to { transform: translate(8vmax, 6vmax) rotate(40deg) scale(1.14); } }

/* кромка перетекает */
.card::before, .modal::before, .role-card::before { background-size: 220% 220%; animation: lq-sheen 9s ease-in-out infinite alternate; }
@keyframes lq-sheen { from { background-position: 0% 0%; } to { background-position: 100% 100%; } }

@media (prefers-reduced-motion: reduce) { .lq-up, .lq-drop, body::before, body::after, .card::before, .modal::before, .role-card::before { animation: none !important; } .lq-down { transform: none !important; } }
@media (prefers-reduced-transparency: reduce) { html.lq * { backdrop-filter: none !important; } }

/* удержание: стекло тянется за пальцем */
.lq-hold { transition: none !important; transform: translate(var(--dx,0px), var(--dy,0px)) scale(var(--sx,1), var(--sy,1)) !important; user-select: none; -webkit-user-select: none; z-index: 6; box-shadow: 0 18px 38px rgba(0,0,0,.22), inset 0 1px 0 rgba(255,255,255,.5); will-change: transform; }
.lq-hold::after { opacity: 1 !important; }
@media (prefers-reduced-motion: reduce) { .lq-hold { transform: none !important; } }
"""

LIQUID_JS = r"""/* Жидкое стекло: искажение фона, желе при нажатии, капля от касания, блик за пальцем. Без зависимостей. */
(function () {
  if (window.__liquid) return; window.__liquid = 1;
  var doc = document, root = doc.documentElement;
  var reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  // 1. фильтр преломления (работает в Chrome и на Android, в остальных браузерах остаётся обычное стекло)
  try {
    if (window.CSS && CSS.supports && CSS.supports("backdrop-filter", "url(#lq-warp) blur(1px)") && !reduce) {
      var ns = "http://www.w3.org/2000/svg", svg = doc.createElementNS(ns, "svg");
      svg.setAttribute("width", "0"); svg.setAttribute("height", "0"); svg.setAttribute("aria-hidden", "true"); svg.style.cssText = "position:absolute;width:0;height:0";
      svg.innerHTML = '<filter id="lq-warp" x="-5%" y="-5%" width="110%" height="110%" color-interpolation-filters="sRGB"><feTurbulence type="fractalNoise" baseFrequency="0.011 0.016" numOctaves="2" seed="7" result="n"/><feDisplacementMap in="SourceGraphic" in2="n" scale="22" xChannelSelector="R" yChannelSelector="G"/></filter>';
      (doc.body || root).appendChild(svg); root.classList.add("lq");
    }
  } catch (e) {}
  var JELLY = "button,.btn,a.btn,[role=button],a.card,.card.tap,.iconbtn,nav a,.bottom a,.seg-in button,.acc-it,.acc-btn,.role-card,.spot-row,.chip,.tab,.hp-acts button,.r.tap,.r.act,.sw";
  var DROP = "button,.btn,a.btn,[role=button],.chip,.iconbtn,.seg-in button,.hp-acts button";
  var LIGHT = ".card,.modal,.top,.bottom,.list,.acc-menu,.role-card,.nav,.msg,.hero,.glass,.spot-box,.sheet";
  function closest(el, sel) { try { return el.closest ? el.closest(sel) : null; } catch (e) { return null; } }
  function place(el, e) { var r = el.getBoundingClientRect(); el.style.setProperty("--mx", (e.clientX - r.left) + "px"); el.style.setProperty("--my", (e.clientY - r.top) + "px"); }
  doc.addEventListener("pointermove", function (e) {
    var el = closest(e.target, LIGHT); if (el) place(el, e);
  }, { passive: true });
  doc.addEventListener("pointerdown", function (e) {
    if (e.button > 0) return;
    var l = closest(e.target, LIGHT); if (l) { place(l, e); l.classList.add("lq-lit"); }
    var j = closest(e.target, JELLY);
    if (j && !j.disabled) {
      j.classList.remove("lq-up"); j.classList.add("lq-down");
      var rel = function () { j.classList.remove("lq-down"); if (!reduce) { j.classList.add("lq-up"); setTimeout(function () { j.classList.remove("lq-up"); }, 650); } doc.removeEventListener("pointerup", rel, true); doc.removeEventListener("pointercancel", rel, true); };
      doc.addEventListener("pointerup", rel, true); doc.addEventListener("pointercancel", rel, true);
    }
    var d = closest(e.target, DROP);
    if (d && !reduce && !d.disabled) {
      var r = d.getBoundingClientRect(), s = Math.max(r.width, r.height) * 2.2, i = doc.createElement("i");
      i.className = "lq-drop"; i.style.cssText = "width:" + s + "px;height:" + s + "px;left:" + (e.clientX - r.left - s / 2) + "px;top:" + (e.clientY - r.top - s / 2) + "px";
      d.appendChild(i); setTimeout(function () { i.remove(); }, 800);
    }
  }, true);
  // 2. удержание и перетаскивание: стекло тянется за пальцем как резина и пружинит назад (только отображение, элемент остаётся на месте)
  var HOLD = JELLY + ",.card,.store-card,.role-card";
  var H = null;
  function skipHold(el) { return !el || el.disabled || closest(el, "input,textarea,select,[contenteditable],video,audio,a[href]:not(.btn):not(.card)"); }
  doc.addEventListener("pointerdown", function (e) {
    if (reduce || e.button > 0) return;
    var el = closest(e.target, HOLD); if (skipHold(el) || closest(e.target, "input,textarea,select,video")) return;
    H = { el: el, x: e.clientX, y: e.clientY, on: false, moved: 0, touch: e.pointerType !== "mouse", id: e.pointerId };
    H.t = setTimeout(function () { if (H && H.el === el && H.moved < 10) start(); }, H.touch ? 260 : 120);
  }, true);
  function start() {
    H.on = true; H.el.classList.remove("lq-down", "lq-up"); H.el.classList.add("lq-hold");
    try { H.el.setPointerCapture(H.id); } catch (e) {}
  }
  doc.addEventListener("pointermove", function (e) {
    if (!H) return;
    var dx = e.clientX - H.x, dy = e.clientY - H.y, m = Math.sqrt(dx * dx + dy * dy);
    H.moved = Math.max(H.moved, m);
    if (!H.on) { if (!H.touch && m > 5) start(); else return; }
    var k = 0.42, mx = 38, ox = Math.max(-mx, Math.min(mx, dx * k)), oy = Math.max(-mx, Math.min(mx, dy * k));
    var st = Math.min(0.12, m / 900);
    H.ox = ox; H.oy = oy;
    H.el.style.setProperty("--dx", ox + "px"); H.el.style.setProperty("--dy", oy + "px");
    H.el.style.setProperty("--sx", String(1 + (Math.abs(dx) > Math.abs(dy) ? st : -st * 0.6)));
    H.el.style.setProperty("--sy", String(1 + (Math.abs(dy) >= Math.abs(dx) ? st : -st * 0.6)));
    place(H.el, e);
  }, true);
  function drop() {
    if (!H) return; clearTimeout(H.t);
    var s = H; H = null;
    if (!s.on) return;
    var el = s.el, ox = s.ox || 0, oy = s.oy || 0;
    el.classList.remove("lq-hold"); ["--dx", "--dy", "--sx", "--sy"].forEach(function (p) { el.style.removeProperty(p); });
    try { el.releasePointerCapture(s.id); } catch (e) {}
    if (el.animate) el.animate([
      { transform: "translate(" + ox + "px," + oy + "px) scale(1.04)" }, { transform: "translate(" + (-ox * 0.28) + "px," + (-oy * 0.28) + "px) scale(.985)", offset: 0.38 },
      { transform: "translate(" + (ox * 0.09) + "px," + (oy * 0.09) + "px)", offset: 0.65 }, { transform: "none" }], { duration: 640, easing: "cubic-bezier(.25,.8,.35,1)" });
    if (s.moved > 6) { var swallow = function (ev) { ev.stopPropagation(); ev.preventDefault(); doc.removeEventListener("click", swallow, true); }; doc.addEventListener("click", swallow, true); setTimeout(function () { doc.removeEventListener("click", swallow, true); }, 120); }
  }
  doc.addEventListener("pointerup", drop, true); doc.addEventListener("pointercancel", drop, true);
  doc.addEventListener("touchmove", function (e) { if (H && H.on && e.cancelable) e.preventDefault(); }, { passive: false });
  doc.addEventListener("pointerup", function () { var a = doc.querySelectorAll(".lq-lit"); for (var k = 0; k < a.length; k++) { (function (x) { setTimeout(function () { x.classList.remove("lq-lit"); }, 380); })(a[k]); } }, true);
})();
"""

PANEL_CSS = """
:root{color-scheme:light dark;--bg:#f5f5f7;--surf:#fff;--ink:#1d1d1f;--mut:#6e6e73;--sep:rgba(60,60,67,.16);--acc:#0071e3;--acc-t:#fff;--ok:#1d9a4a;--bad:#d70015;--warn:#b25000;--fill:rgba(120,120,128,.12);--nav:rgba(245,245,247,.78)}
@media(prefers-color-scheme:dark){.seg-in button.on{background:#636366}:root{--bg:#000;--surf:#1c1c1e;--ink:#f5f5f7;--mut:#98989d;--sep:rgba(84,84,88,.55);--acc:#2997ff;--ok:#32d74b;--bad:#ff453a;--warn:#ff9f0a;--fill:rgba(120,120,128,.24);--nav:rgba(0,0,0,.72)}}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.4 -apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue","Segoe UI",Roboto,sans-serif;-webkit-font-smoothing:antialiased;letter-spacing:-.01em}
.nav{position:sticky;top:0;z-index:5;background:var(--nav);-webkit-backdrop-filter:saturate(180%) blur(22px);backdrop-filter:saturate(180%) blur(22px);border-bottom:.5px solid var(--sep)}
.nav-in{max-width:720px;margin:0 auto;padding:10px 20px 10px;display:flex;align-items:center;justify-content:space-between;gap:12px}
.brand{font-size:.95rem;font-weight:600;color:var(--mut)}
.seg{max-width:720px;margin:0 auto;padding:0 20px 10px;display:flex}
.seg-in{display:flex;flex:1;background:var(--fill);border-radius:9px;padding:2px;gap:2px}
.seg-in button{flex:1;border:0;background:transparent;color:var(--ink);font:inherit;font-size:.82rem;font-weight:500;padding:6px 4px;border-radius:7px;cursor:pointer;white-space:nowrap}
.seg-in button.on{background:var(--surf);box-shadow:0 1px 3px rgba(0,0,0,.14),0 0 0 .5px rgba(0,0,0,.04);font-weight:600}
.col{max-width:720px;margin:0 auto;padding:6px 20px 90px}
h1{font-size:2.1rem;line-height:1.1;font-weight:700;letter-spacing:-.03em;margin:14px 0 4px}
.sub{color:var(--mut);margin:0 0 22px;font-size:.98rem}
.grp{margin:0 0 26px}
.grp>h3{font-size:.8rem;font-weight:500;color:var(--mut);margin:0 0 7px 16px;letter-spacing:0}
.grp>h3 .dot{margin-right:7px}
.list{background:var(--surf);border-radius:12px;overflow:hidden}
.r{display:flex;align-items:center;gap:12px;min-height:46px;padding:10px 16px;position:relative}
.r+.r::before{content:"";position:absolute;top:0;left:16px;right:0;height:.5px;background:var(--sep)}
.r>.k{flex:none;min-width:0}
.r>.v{margin-left:auto;color:var(--mut);text-align:right;min-width:0;word-break:break-all;font-size:.95rem}
.r.tap{cursor:pointer}.r.tap:active{background:var(--fill)}
.r.tap>.v::after{content:"";display:inline-block;width:7px;height:7px;margin-left:10px;border-top:2px solid var(--mut);border-right:2px solid var(--mut);transform:rotate(45deg);opacity:.5;vertical-align:middle}
.r input.f{flex:1;min-width:0;border:0;background:transparent;color:var(--ink);font:inherit;text-align:right;outline:0;padding:0}
.r input.f::placeholder{color:var(--mut);opacity:.7}
.r.act{justify-content:center;color:var(--acc);font-weight:500;cursor:pointer}
.r.act.bad{color:var(--bad)}.r.act:active{background:var(--fill)}
.r.act[disabled]{opacity:.4;pointer-events:none}
.split{display:flex}.split .r{flex:1;justify-content:center;min-height:46px;white-space:nowrap;padding-left:6px;padding-right:6px;font-size:.95rem}
.split .r+.r::before{left:0;top:9px;bottom:9px;right:auto;width:.5px;height:auto}
.foot{font-size:.8rem;color:var(--mut);margin:8px 16px 0;line-height:1.45}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--bad);vertical-align:middle}.dot.ok{background:var(--ok)}.dot.wait{background:var(--warn)}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.84rem}
.sw{position:relative;width:51px;height:31px;flex:none;margin-left:auto}
.sw input{position:absolute;inset:0;opacity:0;margin:0;cursor:pointer;z-index:1}
.sw i{position:absolute;inset:0;background:rgba(120,120,128,.32);border-radius:16px;transition:background .2s}
.sw i::after{content:"";position:absolute;top:2px;left:2px;width:27px;height:27px;border-radius:50%;background:#fff;box-shadow:0 2px 5px rgba(0,0,0,.3);transition:transform .2s}
.sw input:checked+i{background:var(--ok)}.sw input:checked+i::after{transform:translateX(20px)}
.msg{background:var(--surf);border-radius:12px;padding:12px 16px;margin:0 0 18px;font-size:.92rem}
.msg.warn{color:var(--warn)}.msg.bad{color:var(--bad)}.msg.good{color:var(--ok)}
.drop{background:var(--surf);border-radius:12px;padding:30px 16px;text-align:center;color:var(--mut);border:1.5px dashed var(--sep)}
.drop.on{border-color:var(--acc);color:var(--acc)}.drop b{display:block;color:var(--ink);font-weight:600;margin-bottom:4px}
.btn{display:inline-block;margin-top:12px;background:var(--acc);color:#fff;border:0;border-radius:980px;padding:9px 20px;font:inherit;font-size:.95rem;font-weight:500;cursor:pointer}
.btn.quiet{background:var(--fill);color:var(--acc)}
.bar{height:4px;border-radius:2px;background:var(--fill);overflow:hidden;margin-top:14px}.bar i{display:block;height:100%;width:0;background:var(--acc);transition:width .15s}
.ev{font-size:.82rem;color:var(--mut);padding:8px 16px}
.ev+.ev{border-top:.5px solid var(--sep)}
a{color:var(--acc);text-decoration:none}
.login{max-width:360px;margin:16vh auto 0;padding:0 20px;text-align:center}
.login h1{font-size:2rem}.login .sub{margin-bottom:26px}.login .list{text-align:left}
.login .btn{width:100%;padding:12px}
.chk{color:var(--ok)}.nochk{color:var(--mut)}
@media(max-width:480px){h1{font-size:1.85rem}.r{padding:10px 14px}.seg-in button{font-size:.76rem}}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
.gap{height:22px}
.toast{position:fixed;left:50%;bottom:28px;transform:translate(-50%,20px);background:rgba(40,40,44,.92);color:#fff;padding:10px 18px;border-radius:980px;font-size:.9rem;opacity:0;pointer-events:none;transition:opacity .2s,transform .2s;z-index:20;max-width:90vw;text-align:center}
.toast.on{opacity:1;transform:translate(-50%,0)}

/* Liquid Glass: полупрозрачные поверхности с размытием и внутренним бликом */
body{background-image:radial-gradient(60% 40% at 8% 0%,rgba(10,132,255,.20),transparent 70%),radial-gradient(50% 40% at 100% 10%,rgba(191,90,242,.16),transparent 70%),radial-gradient(60% 45% at 50% 100%,rgba(255,159,10,.10),transparent 70%);background-attachment:fixed}
.card,.grp,.login{background:color-mix(in srgb,var(--surf) 62%,transparent);-webkit-backdrop-filter:blur(24px) saturate(185%);backdrop-filter:blur(24px) saturate(185%);border:1px solid rgba(255,255,255,.35);box-shadow:inset 0 1px 0 rgba(255,255,255,.55),0 10px 30px -14px rgba(0,0,0,.28)}
@media(prefers-color-scheme:dark){.card,.grp,.login{border-color:rgba(255,255,255,.12);box-shadow:inset 0 1px 0 rgba(255,255,255,.14),0 10px 30px -14px rgba(0,0,0,.7)}}
@media(prefers-reduced-transparency:reduce){.card,.grp,.login{-webkit-backdrop-filter:none;backdrop-filter:none;background:var(--surf)}}

.care-i{padding:12px 16px;border-top:.5px solid var(--sep)}.care-i:first-child{border-top:0}
.care-i b{display:block;font-size:17px}.care-i p{margin:6px 0 8px;color:var(--mut);font-size:15px;line-height:1.45}.care-i a{font-size:15px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 18px}
.chip{border:0;border-radius:999px;padding:8px 14px;background:var(--fill);color:var(--ink);font:inherit;font-size:15px;cursor:pointer}
.chip:active{opacity:.6}
.seg-in{overflow-x:auto;scrollbar-width:none}.seg-in::-webkit-scrollbar{display:none}.seg-in button{flex:none}

.hp-log{display:flex;flex-direction:column;gap:10px;margin:0 0 14px}
.hp-b{max-width:90%;padding:11px 15px;border-radius:20px;line-height:1.45;font-size:16px}.hp-b p{margin:0}
.hp-b.me{align-self:flex-end;background:var(--blue,#0a84ff);color:#fff;border-bottom-right-radius:6px}
.hp-b.bot{align-self:flex-start;background:var(--fill);border-bottom-left-radius:6px}.hp-b.bad{color:#d70015}
.hp-src{display:flex;flex-wrap:wrap;gap:4px 12px;margin-top:8px;font-size:14px}
.hp-dots{display:inline-flex;gap:5px}.hp-dots i{width:7px;height:7px;border-radius:50%;background:#8e8e93;animation:hpd 1s infinite}.hp-dots i:nth-child(2){animation-delay:.15s}.hp-dots i:nth-child(3){animation-delay:.3s}
@keyframes hpd{0%,80%,100%{opacity:.3}40%{opacity:1}}

/* Жидкое стекло */
:root{--gl:rgba(255,255,255,.64);--gl-s:rgba(255,255,255,.86);--gl-l:rgba(255,255,255,.8);--hi:inset 0 1px 0 rgba(255,255,255,1),inset 0 0 0 .5px rgba(70,90,150,.16),inset 0 -10px 18px -14px rgba(120,140,220,.2);--dp:0 1px 2px rgba(20,30,70,.08),0 14px 30px -18px rgba(20,40,110,.36);--sp:cubic-bezier(.3,1.5,.5,1)}
@media(prefers-color-scheme:dark){:root{--gl:rgba(34,38,58,.55);--gl-s:rgba(28,32,52,.86);--gl-l:rgba(255,255,255,.13);--hi:inset 0 1px 0 rgba(255,255,255,.18),inset 0 0 0 .5px rgba(255,255,255,.07);--dp:0 18px 40px -18px rgba(0,0,0,.7)}}
body::before,body::after{content:"";position:fixed;z-index:-1;pointer-events:none;border-radius:50%;filter:blur(80px);opacity:.5}
body::before{width:60vmax;height:60vmax;left:-20vmax;top:-22vmax;background:radial-gradient(circle,#0a84ff,transparent 65%);animation:drift 28s ease-in-out infinite alternate}
body::after{width:52vmax;height:52vmax;right:-20vmax;bottom:-20vmax;background:radial-gradient(circle,#bf5af2,transparent 65%);animation:drift 34s ease-in-out infinite alternate-reverse}
@keyframes drift{to{transform:translate(7vmax,5vmax) scale(1.12)}}
.nav{margin:10px 12px 0;border-radius:26px;border:1px solid var(--gl-l);background:var(--gl-s);box-shadow:var(--hi),var(--dp)}
.nav-in{padding:10px 16px 6px}.seg{padding:0 12px 10px}
.brand .ver{margin-left:8px;font-size:.72rem;font-weight:600;color:var(--acc);background:var(--fill);border-radius:999px;padding:2px 8px}
.list,.msg{background:var(--gl);border:1px solid var(--gl-l);border-radius:22px;box-shadow:var(--hi),var(--dp);-webkit-backdrop-filter:blur(26px) saturate(190%);backdrop-filter:blur(26px) saturate(190%)}
.seg-in{border-radius:16px}.seg-in button{border-radius:13px;transition:background .25s,transform .3s var(--sp)}.seg-in button.on{box-shadow:var(--hi),0 2px 8px rgba(20,30,70,.14)}.seg-in button:active{transform:scale(.94)}
.btn{box-shadow:inset 0 1px 0 rgba(255,255,255,.4),0 8px 18px -10px var(--acc);transition:transform .3s var(--sp)}.btn:active{transform:scale(.95)}
.r.act,.r.tap{transition:background .2s}
.grp{animation:gin .5s var(--sp) both}.grp:nth-child(2){animation-delay:.05s}.grp:nth-child(3){animation-delay:.1s}.grp:nth-child(n+4){animation-delay:.15s}
@keyframes gin{from{opacity:0;transform:translateY(12px) scale(.985)}}
.dot.ok{box-shadow:0 0 0 0 rgba(48,209,88,.5);animation:pulse 2.4s infinite}@keyframes pulse{70%{box-shadow:0 0 0 7px rgba(48,209,88,0)}100%{box-shadow:0 0 0 0 rgba(48,209,88,0)}}
.login .list{border-radius:24px}.login{animation:gin .6s var(--sp) both}
@media(prefers-reduced-motion:reduce){body::before,body::after,.grp,.login,.dot.ok{animation:none}}
"""

PANEL_JS = r"""
(function(){
var app=document.getElementById("app");
function h(t,a){var e=document.createElement(t);a=a||{};for(var k in a){if(k==="class")e.className=a[k];else if(k.slice(0,2)==="on")e[k]=a[k];else if(a[k]!==false&&a[k]!=null)e.setAttribute(k,a[k]);}
for(var i=2;i<arguments.length;i++)add(e,arguments[i]);return e;}
function add(e,c){if(c==null||c===false)return;if(Array.isArray(c))c.forEach(function(x){add(e,x)});else e.append(c.nodeType?c:document.createTextNode(String(c)));}
function put(el){el.textContent="";for(var i=1;i<arguments.length;i++)add(el,arguments[i]);}
function call(method,path,body){return fetch(path,{method:method,headers:{"X-Panel":"1","Content-Type":"application/json"},body:body?JSON.stringify(body):undefined,credentials:"same-origin"}).then(function(r){return r.json().catch(function(){return{}}).then(function(d){if(!r.ok){var e=new Error(d.error||("Ошибка "+r.status));e.status=r.status;throw e;}return d;});});}
function size(n){if(n<1024)return n+" Б";if(n<1048576)return (n/1024).toFixed(1)+" КБ";if(n<1073741824)return (n/1048576).toFixed(1)+" МБ";return (n/1073741824).toFixed(2)+" ГБ";}
function date(ts){return new Date(ts*1000).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});}
function copy(t){try{if(navigator.clipboard)navigator.clipboard.writeText(t);}catch(e){}note("Скопировано");}
var noteEl=null,noteT=0;
function note(t){clearTimeout(noteT);if(!noteEl){noteEl=h("div",{class:"toast"});document.body.append(noteEl);}noteEl.textContent=t;noteEl.className="toast on";noteT=setTimeout(function(){noteEl.className="toast"},1800);}
// блоки интерфейса
function grp(title,rows){return h("section",{class:"grp"},title?h("h3",{},title):null,h("div",{class:"list"},rows));}
function row(k,v,fn){return h("div",{class:"r"+(fn?" tap":""),onclick:fn||null},h("span",{class:"k"},k),v!=null?h("span",{class:"v"},v):null);}
function act(label,fn,bad){var r=h("div",{class:"r act"+(bad?" bad":""),role:"button",tabindex:"0",onclick:function(){if(r.hasAttribute("disabled"))return;fn.call(r,r)},onkeydown:function(e){if(e.key==="Enter"||e.key===" "){e.preventDefault();r.click()}}},label);return r;}
function field(k,ph,val,type){var i=h("input",{class:"f",type:type||"text",placeholder:ph||"",value:val||"",autocomplete:"off",autocapitalize:"off",spellcheck:"false","aria-label":k});return {el:h("label",{class:"r"},h("span",{class:"k"},k),i),input:i};}
function sw(k,on,fn){var i=h("input",{type:"checkbox",role:"switch","aria-label":k});i.checked=!!on;if(fn)i.onchange=function(){fn(i.checked)};return {el:h("label",{class:"r"},h("span",{class:"k"},k),h("span",{class:"sw"},i,h("i"))),input:i};}
var tab="sites",timer=0,fpath="",upId="",ME={role:"admin",user:""};
var TABS=[["sites","Сайты"],["portal","Портал"],["addr","Адрес"],["care","Уход"],["files","Облако"],["upd","Обновления"],["more","Ещё"]];
var TITLES={portal:["Портал администратора","Админки сайтов в одном месте"],care:["Уход","Советы из интернета: питание, шерсть, когти, прививки"],sites:["Сайты","Всё, что сейчас запущено"],addr:["Адрес","Домен, токены и туннели"],files:["Облако","Ваши файлы"],upd:["Обновления","Новая версия сайта из архива"],more:["Ещё","Пароль и журнал"]};
function fail(e){if(e.status===401)login("Сессия закончилась, войдите снова");else note(e.message);}
function login(msg){clearInterval(timer);
var u=field("Логин","admin","admin"),p=field("Пароль","Пароль","","password");p.input.autocomplete="current-password";u.input.autocomplete="username";
var out=h("div");if(msg)put(out,h("div",{class:"msg bad"},msg));
function go(){call("POST","/api/login",{login:u.input.value,password:p.input.value}).then(function(){return call("GET","/api/me")}).then(function(m){ME=m;main()}).catch(function(e){put(out,h("div",{class:"msg bad"},e.message))});}
p.input.onkeydown=function(e){if(e.key==="Enter")go()};
put(app,h("div",{class:"login"},h("h1",{},"AnstarPrograms"),h("p",{class:"sub"},"Панель управления сайтами"),out,h("div",{class:"list"},[u.el,p.el]),h("button",{class:"btn",onclick:go},"Войти")));p.input.focus();}
function main(){
if(ME.role==="cloud"){TABS=[["files","Облако"]];tab="files";}
put(app,h("header",{class:"nav"},h("div",{class:"nav-in"},h("span",{class:"brand"},"AnstarPrograms",h("span",{class:"ver",id:"ver"},"")),h("a",{href:"/help",target:"_blank",rel:"noopener"},"Инструкция"),h("a",{href:"#",onclick:function(e){e.preventDefault();call("POST","/api/logout").then(function(){login()})}},"Выйти")),h("div",{class:"seg"},h("div",{class:"seg-in",id:"tabs",role:"tablist"}))),h("main",{class:"col",id:"body"}));
draw();clearInterval(timer);timer=setInterval(function(){if((tab==="sites"||tab==="portal")&&!document.hidden)draw(true)},10000);}
function draw(quiet){put(document.getElementById("tabs"),TABS.map(function(t){return h("button",{class:tab===t[0]?"on":"",role:"tab",onclick:function(){tab=t[0];draw()}},t[1])}));
var b=document.getElementById("body"),t=TITLES[tab];
var inner=document.getElementById("inner");if(!(quiet&&inner&&b.dataset.tab===tab)){inner=h("div",{id:"inner"});put(b,h("h1",{},t[0]),h("p",{class:"sub"},t[1]),inner);b.dataset.tab=tab;}
({sites:sites,portal:portal,addr:addr,care:care,files:files,upd:upd,more:more})[tab](inner,quiet);}
// сайты
function sites(b,quiet){call("GET","/api/state").then(function(s){var vv=document.getElementById("ver");if(vv)vv.textContent="v"+s.version;
var out=[];
if(s.default_password)out.push(h("div",{class:"msg warn"},"Пароль стандартный, а панель открыта и из интернета. Смените его во вкладке «Ещё»."));
s.projects.forEach(function(p){
var rows=[];
rows.push(p.url?row("Внешний адрес",p.url,function(){copy(p.url)}):row("Внешний адрес",p.tunnel?("ищу, "+p.tunnel_state):"туннель выключен"));
(s.lan||[]).slice(0,2).forEach(function(ip){var u="http://"+ip+":"+p.port;rows.push(row("В этой сети",u.replace("http://",""),function(){copy(u)}));});
rows.push(row("Перезапусков",String(p.restarts)));
if(p.url)rows.push(h("a",{class:"r act",href:p.url,target:"_blank",rel:"noopener"},"Открыть сайт"));
var sp=h("div",{class:"split"});
function btn(label,a,bad){return act(label,function(r){r.setAttribute("disabled","");call("POST","/api/action",{id:p.id,action:a}).then(function(){setTimeout(function(){draw(true)},800)}).catch(function(e){r.removeAttribute("disabled");fail(e)})},bad);}
if(p.internal)put(sp,btn("Новый адрес","new_tunnel"));else put(sp,p.paused?btn("Запустить","start"):btn("Перезапустить","restart"),p.tunnel?btn("Новый адрес","new_tunnel"):null,p.paused?null:btn("Стоп","stop",true));
rows.push(sp);
out.push(h("section",{class:"grp"},h("h3",{},h("span",{class:"dot"+(p.ok?" ok":p.paused?"":" wait")}),p.title+(p.ok?"":p.paused?" · остановлен":" · "+p.state)),h("div",{class:"list"},rows)));
});
out.push(grp("Журнал",s.events.length?s.events.map(function(x){return h("div",{class:"ev"},x)}):[h("div",{class:"ev"},"Пока тихо")],"anstar3200 работает "+Math.floor(s.uptime/3600)+" ч "+Math.floor(s.uptime%3600/60)+" мин."));
var sig=JSON.stringify([s.projects,s.events,Math.floor(s.uptime/60)]);if(quiet&&b.dataset.sig===sig)return;b.dataset.sig=sig;put(b,out);}).catch(function(e){fail(e)});}
// портал администратора: Хин-мир, Anmed games, Unmet Диск, Проверка (РКШ не входит)
var ADM={hin:1,termuxgui:1,provera:1};
function portal(b,quiet){call("GET","/api/state").then(function(s){
var out=[];
s.projects.filter(function(p){return p.id!=="rksh"}).forEach(function(p){
var base=p.url||("http://"+location.hostname+":"+p.port),rows=[];
if(ADM[p.id])rows.push(act("Войти в админку",function(){var w=window.open("","_blank");call("POST","/api/portal/pass",{id:p.id}).then(function(x){if(w){w.opener=null;w.location=base+x.path}else location.href=base+x.path}).catch(function(e){if(w)w.close();fail(e)})}));
rows.push(h("a",{class:"r act",href:base,target:"_blank",rel:"noopener"},"Открыть сайт"));
rows.push(row("Состояние",p.ok?"работает":p.paused?"остановлен":p.state));
var sp=h("div",{class:"split"});
function btn(label,a,bad){return act(label,function(r){r.setAttribute("disabled","");call("POST","/api/action",{id:p.id,action:a}).then(function(){setTimeout(function(){draw(true)},800)}).catch(function(e){r.removeAttribute("disabled");fail(e)})},bad);}
if(!p.internal)put(sp,p.paused?btn("Запустить","start"):btn("Перезапустить","restart"),p.paused?null:btn("Стоп","stop",true));
rows.push(sp);
out.push(h("section",{class:"grp"},h("h3",{},h("span",{class:"dot"+(p.ok?" ok":p.paused?"":" wait")}),p.title),h("div",{class:"list"},rows)));
});
var sig=JSON.stringify(s.projects);if(quiet&&b.dataset.sig===sig)return;b.dataset.sig=sig;put(b,out);}).catch(function(e){fail(e)});}
// адрес, токены, Тузи
function addr(b){call("GET","/api/conf").then(function(c){
var out=[];
c.projects.forEach(function(p){
var dom=field("Свой домен","https://имя.ru",p.domain),cf=field("Токен Cloudflare",p.has_cf?"сохранён":"не задан","","password"),ng=field("Токен ngrok",p.has_ngrok?"сохранён":"не задан","","password");
var tz=sw("Только Тузи",p.tuzi),tf=sw("Запасные туннели, если Тузи не работает",p.tuzi_fallback),td=field("Имя в Тузи","имя.тузи.рф",p.tuzi_domain);
var rows=[dom.el,cf.el,ng.el,tz.el,tf.el,td.el];
var st=h("div");
rows.push(act("Сохранить",function(r){r.setAttribute("disabled","");
var d={id:p.id,domain:dom.input.value,tuzi:tz.input.checked,tuzi_fallback:tf.input.checked,tuzi_domain:td.input.value};
if(cf.input.value)d.cloudflared_token=cf.input.value;if(ng.input.value)d.ngrok_token=ng.input.value;
call("POST","/api/conf",d).then(function(x){note(x.message);addr(b)}).catch(function(e){r.removeAttribute("disabled");fail(e)});}));
if(p.has_cf)rows.push(act("Убрать токен Cloudflare",function(){call("POST","/api/conf",{id:p.id,cloudflared_token:""}).then(function(){addr(b)}).catch(fail)},true));
if(p.has_ngrok)rows.push(act("Убрать токен ngrok",function(){call("POST","/api/conf",{id:p.id,ngrok_token:""}).then(function(){addr(b)}).catch(fail)},true));
out.push(grp(p.title,rows,"Постоянный домен работает вместе с токеном Cloudflare или ngrok. Токены хранятся только на этом устройстве и в панели не показываются. Токен можно оставить пустым, тогда останется прежний."));
});
var cmd=field("Команда Tuzy","tuzy http {port} --name {name}",c.tuzi_cmd);
var dl=Object.keys(c.deps).map(function(k){return row(k,h("span",{class:c.deps[k]?"chk":"nochk"},c.deps[k]?"установлен":"нет"))});
out.push(grp("Тузи",[cmd.el,act("Сохранить команду",function(){call("POST","/api/conf",{id:c.projects[0]&&c.projects[0].id,tuzi_cmd:cmd.input.value}).then(function(){note("Сохранено")}).catch(fail)})],"Вместо {port} подставится порт сайта. Адрес панель находит в ответе программы; если сервис отвечает без адреса, впишите постоянное имя выше."));
out.push(grp("Программы на устройстве",dl));
put(b,out);}).catch(fail);}
// файлы
function files(b){call("GET","/api/files?path="+encodeURIComponent(fpath)).then(function(d){
var parts=fpath?fpath.split("/"):[];
var crumbs=[row("Расположение",["Облако"].concat(parts.map(function(x){return x.replace(/^@/,"")})).join(" / "),fpath?function(){fpath=parts.slice(0,-1).join("/");draw()}:null)];
if(d.quota)crumbs.push(row("Занято",size(d.used)+" из "+size(d.quota)));
var prog=h("div",{class:"bar"},h("i")),st=h("div",{class:"foot"});prog.style.display="none";
var inp=h("input",{type:"file",multiple:"multiple"});inp.style.display="none";
function send(list){list=[].slice.call(list);var i=0;(function next(){if(i>=list.length){st.textContent="Готово";prog.style.display="none";draw();return;}var f=list[i++];st.textContent=f.name+" ("+i+" из "+list.length+")";prog.style.display="block";
var x=new XMLHttpRequest();x.open("POST","/api/upload?path="+encodeURIComponent(fpath)+"&name="+encodeURIComponent(f.name));x.setRequestHeader("X-Panel","1");
x.upload.onprogress=function(e){if(e.lengthComputable)prog.firstChild.style.width=(e.loaded/e.total*100)+"%"};
x.onload=function(){if(x.status===401)return login("Сессия закончилась, войдите снова");if(x.status!==200){var m="Ошибка";try{m=JSON.parse(x.responseText).error}catch(_){}st.textContent=f.name+": "+m;setTimeout(next,1500);return;}next();};
x.onerror=function(){st.textContent="Связь прервалась на файле "+f.name};x.send(f);})();}
inp.onchange=function(){send(inp.files)};
var drop=h("div",{class:"drop"},h("b",{},"Перетащите файлы сюда"),"или ",h("br"),h("button",{class:"btn",onclick:function(){inp.click()}},"Выбрать файлы"),inp);
["dragenter","dragover"].forEach(function(n){drop.addEventListener(n,function(e){e.preventDefault();drop.classList.add("on")})});
["dragleave","drop"].forEach(function(n){drop.addEventListener(n,function(e){e.preventDefault();drop.classList.remove("on")})});
drop.addEventListener("drop",function(e){if(e.dataTransfer.files.length)send(e.dataTransfer.files)});
var nm=field("Новая папка","Название","");
var rows=d.items.map(function(it){var full=(fpath?fpath+"/":"")+it.name;
return h("div",{class:"r"},it.dir?h("a",{class:"k",href:"#",onclick:function(e){e.preventDefault();fpath=full;draw()}},it.name.replace(/^@/,"")+"/"):h("a",{class:"k",href:"/api/download?path="+encodeURIComponent(full)},it.name),
h("span",{class:"v"},it.share?(it.rw?"устройство, запись":"устройство, чтение"):it.dir?"папка":size(it.size)),it.share?null:h("a",{href:"#","aria-label":"Удалить "+it.name,onclick:function(e){e.preventDefault();if(confirm("Удалить «"+it.name+"»"+(it.dir?" вместе с содержимым":"")+"?"))call("POST","/api/delete",{path:full}).then(function(){draw()}).catch(fail)}},"Удалить"));});
put(b,grp(null,crumbs),h("section",{class:"grp"},drop,prog,st),grp("Содержимое",rows.length?rows:[h("div",{class:"ev"},"Папка пуста")],"Свободно на диске: "+size(d.free)+". Один файл до "+size(d.max)+"."),
grp(null,[nm.el,act("Создать папку",function(){call("POST","/api/mkdir",{path:fpath,name:nm.input.value}).then(function(){draw()}).catch(fail)})]));}).catch(fail);}
// обновления
function upd(b){call("GET","/api/state").then(function(s){
var ps=s.projects.filter(function(p){return !p.internal});if(!upId||!ps.some(function(p){return p.id===upId}))upId=ps[0]?ps[0].id:"";
var pick=h("div",{class:"seg"},h("div",{class:"seg-in"},ps.map(function(p){return h("button",{class:upId===p.id?"on":"",onclick:function(){upId=p.id;upd(b)}},p.title)})));
pick.style.padding="0 0 14px";
var st=h("div",{class:"foot"}),prog=h("div",{class:"bar"},h("i"));prog.style.display="none";
var inp=h("input",{type:"file",accept:".zip,application/zip"});inp.style.display="none";
function send(f){if(!f)return;if(!/\.zip$/i.test(f.name)){st.textContent="Нужен файл .zip";return;}
st.textContent="Загружаю "+f.name+"...";prog.style.display="block";
var x=new XMLHttpRequest();x.open("POST","/api/update?id="+encodeURIComponent(upId));x.setRequestHeader("X-Panel","1");
x.upload.onprogress=function(e){if(e.lengthComputable)prog.firstChild.style.width=(e.loaded/e.total*100)+"%"};
x.onload=function(){prog.style.display="none";var d={};try{d=JSON.parse(x.responseText)}catch(_){}
if(x.status===401)return login("Сессия закончилась, войдите снова");
if(x.status!==200){st.textContent=d.error||"Ошибка";st.className="msg bad";return;}
st.className="msg good";st.textContent="Обновлено файлов: "+d.files+(d.skipped?" (данные и настройки не тронуты: "+d.skipped+")":"")+". Сайт перезапускается.";setTimeout(function(){upd(b)},2500);};
x.onerror=function(){prog.style.display="none";st.textContent="Связь прервалась"};x.send(f);}
inp.onchange=function(){send(inp.files[0])};
var drop=h("div",{class:"drop"},h("b",{},"Перетащите архив .zip"),"со свежими файлами сайта",h("br"),h("button",{class:"btn",onclick:function(){inp.click()}},"Выбрать архив"),inp);
["dragenter","dragover"].forEach(function(n){drop.addEventListener(n,function(e){e.preventDefault();drop.classList.add("on")})});
["dragleave","drop"].forEach(function(n){drop.addEventListener(n,function(e){e.preventDefault();drop.classList.remove("on")})});
drop.addEventListener("drop",function(e){send(e.dataTransfer.files[0])});
var hist=h("div");
call("GET","/api/backups?id="+encodeURIComponent(upId)).then(function(d){
put(hist,grp("Прежние версии",d.items.length?d.items.map(function(it){return h("div",{class:"r"},h("span",{class:"k"},date(it.mtime)),h("span",{class:"v"},size(it.size)),h("a",{href:"#",onclick:function(e){e.preventDefault();if(confirm("Вернуть эту версию? Текущие файлы сайта будут заменены."))call("POST","/api/rollback",{id:upId,name:it.name}).then(function(x){note("Возвращено файлов: "+x.files);upd(b)}).catch(fail)}},"Вернуть"))}):[h("div",{class:"ev"},"Пока нет. Копия создаётся при каждом обновлении, хранятся последние пять.")]));}).catch(function(){});
put(b,pick,drop,prog,st,h("div",{class:"gap"}),hist);
}).catch(fail);}
// ещё
function more(b){call("GET","/api/state").then(function(s){
var devBox=h("div"),shBox=h("div"),o=field("Текущий пароль","","","password"),n=field("Новый пароль","от 8 знаков","","password"),out=h("div");
o.input.autocomplete="current-password";n.input.autocomplete="new-password";
put(b,grp("Пароль",[o.el,n.el,act("Сменить пароль",function(){call("POST","/api/password",{old:o.input.value,new:n.input.value}).then(function(){note("Пароль изменён");o.input.value=n.input.value=""}).catch(function(e){note(e.message)})})],"Панель открыта только для устройств из локальных сетей: домашний Wi-Fi или точка доступа телефона. Из интернета, в том числе через туннели сайтов, она недоступна."),
devBox,shBox,grp("Об устройстве",[row("Версия прошивки",s.version+" ("+s.build+")"),row("Адреса панели",(s.lan||[]).join(", ")||"не определены"),row("anstar3200 работает",Math.floor(s.uptime/3600)+" ч "+Math.floor(s.uptime%3600/60)+" мин")]));devs(devBox);shares(shBox);}).catch(fail);}
function who(ua){var os=/Android/.test(ua)?"Android":/iPhone|iPad/.test(ua)?"iPhone":/Windows/.test(ua)?"Windows":/Mac/.test(ua)?"Mac":/Linux/.test(ua)?"Linux":"Устройство";var br=/Firefox/.test(ua)?"Firefox":/Edg/.test(ua)?"Edge":/Chrome/.test(ua)?"Chrome":/Safari/.test(ua)?"Safari":"браузер";return os+", "+br;}
function devs(box){call("GET","/api/devices").then(function(d){
var rows=d.items.map(function(x){return h("div",{class:"r"},h("span",{class:"k"},who(x.ua)+(x.me?" (это устройство)":"")),h("span",{class:"v"},x.ip+", "+date(x.t)),x.me?null:h("a",{href:"#",onclick:function(e){e.preventDefault();call("POST","/api/devices/revoke",{id:x.id}).then(function(){devs(box)}).catch(fail)}},"Выйти"))});
rows.push(act("Выйти на всех других устройствах",function(){call("POST","/api/devices/revoke",{all_other:true}).then(function(){devs(box)}).catch(fail)},true));
put(box,grp("Устройства",rows,"Сюда входят с телефона и компьютера, в том числе по адресу панели из интернета. Незнакомое устройство уберите и смените пароль."));}).catch(fail);}
// удалённый доступ к папкам устройства (видны в Облаке как «устройство»)
function shares(box){call("GET","/api/shares").then(function(d){
var rows=d.items.map(function(x){return h("div",{class:"r"},h("span",{class:"k"},x.name),h("span",{class:"v"},x.path+(x.rw?" (запись)":" (чтение)")),h("a",{href:"#",onclick:function(e){e.preventDefault();call("POST","/api/shares/remove",{name:x.name}).then(function(){shares(box)}).catch(fail)}},"Убрать"))});
var nm=field("Название","Загрузки",""),pt=field("Путь","/sdcard/Download",""),rw=sw("Разрешить запись и удаление",false);
rows.push(nm.el,pt.el,rw.el,act("Открыть доступ",function(){call("POST","/api/shares/add",{name:nm.input.value,path:pt.input.value,rw:rw.input.checked}).then(function(){shares(box)}).catch(fail)}));
put(box,grp("Удалённый доступ",rows));}).catch(fail);}
// уход за питомцами: поиск в интернете
function care(b){
var q=field("Вопрос","Например: как стричь когти кошке",""),out=h("div",{class:"hp-log"});
var chips=["Уход за шерстью собаки","Стрижка когтей у кошки","Чем кормить щенка","Прививки котёнка","Чистка зубов у собаки","Блохи и клещи"];
function go(t){t=(t||"").trim();if(t.length<2)return;q.input.value="";var mine=h("div",{class:"hp-b me"},t),wait=h("div",{class:"hp-b bot"},h("span",{class:"hp-dots"},h("i"),h("i"),h("i")));out.append(mine,wait);
call("GET","/api/care?q="+encodeURIComponent(t)).then(function(d){if(d.fixed)mine.textContent=d.fixed;
put(wait,h("p",{},d.answer),d.sources&&d.sources.length?h("div",{class:"hp-src"},d.sources.map(function(x){return h("a",{href:x.url,target:"_blank",rel:"noopener"},x.title)})):null);}).catch(function(e){wait.className="hp-b bot bad";put(wait,h("p",{},e.message));if(e.status===401)fail(e);});}
q.input.onkeydown=function(e){if(e.key==="Enter")go(q.input.value)};
put(b,out,grp(null,[q.el,act("Спросить",function(){go(q.input.value)})]),h("div",{class:"chips"},chips.map(function(c){return h("button",{class:"chip",onclick:function(){go(c)}},c)})));}
call("GET","/api/me").then(function(m){ME=m;main()}).catch(function(){login()});
})();
"""


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(8)
    return "pbkdf2$%s$%s" % (salt, hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex())


def check_pw(pw, stored):
    try:
        _, salt, hx = stored.split("$")
        return secrets.compare_digest(hash_pw(pw, salt).split("$")[2], hx)
    except Exception:
        return False


def _lan_addresses_raw():
    found = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1)
        s.connect(("10.255.255.255", 1))
        found.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except Exception:
        pass
    out = []
    for ip in found:
        if ip and not ip.startswith("127.") and not ip.startswith("0.") and ip not in out:
            out.append(ip)
    return out


def lan_addresses():
    """Адреса в локальной сети. На Termux без сети разбор имени хоста может висеть, поэтому с ограничением по времени."""
    box = []
    t = threading.Thread(target=lambda: box.append(_lan_addresses_raw()), daemon=True)
    t.start()
    t.join(4)
    return box[0] if box else []


def is_local_client(addr):
    """Панель только для своей сети: домашняя и офисная Wi-Fi, точка доступа телефона, Tailscale."""
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return ip.is_loopback or ip.is_private or ip.is_link_local or ip in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False



# ---------------------------------------------------------------- обновления («прошивка») и настройки адресов

BACKUPS = HERE / "backups"
MAX_UPDATE = 300 * 1024 * 1024
PORTAL_IDS = ("hin", "termuxgui", "provera")  # сайты с админкой, куда портал выдаёт пропуск; РКШ сюда не входит
KEEP_PATTERNS = ("data/", "logs/", "__pycache__/", ".git/")
KEEP_SUFFIX = (".db", ".sqlite", ".sqlite3", ".db-wal", ".db-shm")
KEEP_NAMES = (".env", "keeper.json", "known_hosts")
HOST_RE = re.compile(r"^(?:https?://)?[^\s/:@<>\"'\\]{1,80}(?::\d{1,5})?/?$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_=.\-]{8,800}$")


def is_kept(rel):
    r = rel.replace("\\", "/")
    low = r.lower()
    return any(low.startswith(x) or ("/" + x) in low for x in KEEP_PATTERNS) or low.endswith(KEEP_SUFFIX) or r.rsplit("/", 1)[-1] in KEEP_NAMES


def apply_update(project, zip_path):
    """Применяет zip к папке проекта. Возвращает (применено, пропущено, имя копии). Бросает ValueError с понятным текстом."""
    import zipfile
    root = (HERE / project["dir"]).resolve()
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise ValueError("Это не zip-архив или он повреждён")
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if not infos:
            raise ValueError("В архиве нет файлов")
        if len(infos) > 5000:
            raise ValueError("В архиве слишком много файлов")
        if sum(i.file_size for i in infos) > 600 * 1024 * 1024:
            raise ValueError("Архив слишком большой после распаковки")
        names = []
        for i in infos:
            n = i.filename
            if not i.flag_bits & 0x800:
                try:
                    n = n.encode("cp437").decode("utf-8")  # архив без флага UTF-8: русские имена файлов
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            n = n.replace("\\", "/")
            if "\x00" in n or n.startswith("/") or re.match(r"^[A-Za-z]:", n) or ".." in n.split("/"):
                raise ValueError("Небезопасный путь в архиве: " + n[:60])
            if (i.external_attr >> 16) & 0o170000 == 0o120000:
                continue  # символические ссылки не берём
            names.append((i, n))
        # общий архив всех проектов: берём только папку этого проекта
        pre = project["dir"] + "/"
        if any(n.startswith(pre) for _, n in names) and len({n.split("/")[0] for _, n in names}) > 1:
            names = [(i, n) for i, n in names if n.startswith(pre)]
        else:
            tops = {n.split("/")[0] for _, n in names if "/" in n}
            if len(tops) > 1 and not any(t == project["dir"] for t in tops) and all(("/" in n) for _, n in names) and any((HERE / t / "run.py").exists() for t in tops):
                raise ValueError("В архиве нет папки «%s». Это общий архив: выберите проект, чьё обновление в нём лежит." % project["dir"])
        first = {n.split("/")[0] for _, n in names}
        strip = len(first) == 1 and all("/" in n for _, n in names) and (list(first)[0] == project["dir"] or not (root / list(first)[0]).exists())
        plan, skipped = [], 0
        for i, n in names:
            rel = n.split("/", 1)[1] if strip else n
            if is_kept(rel):
                skipped += 1
                continue
            t = (root / rel).resolve()
            if root not in t.parents:
                raise ValueError("Небезопасный путь в архиве: " + n[:60])
            plan.append((i, rel, t))
        if not plan:
            raise ValueError("Нечего обновлять: в архиве только данные и настройки, их панель не трогает")
        for i, rel, t in plan:
            if rel.endswith(".py"):
                try:
                    compile(zf.read(i), rel, "exec")
                except SyntaxError as e:
                    raise ValueError("Ошибка в %s, строка %s. Обновление не применено." % (rel, e.lineno))
        BACKUPS.mkdir(exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bname = "%s-%s.zip" % (project["id"], stamp)
        created = []
        with zipfile.ZipFile(BACKUPS / bname, "w", zipfile.ZIP_DEFLATED) as bz:
            for i, rel, t in plan:
                if t.exists() and t.is_file():
                    bz.write(t, rel)
                else:
                    created.append(rel)
            bz.writestr("__created__.json", json.dumps(created))
        for i, rel, t in plan:
            t.parent.mkdir(parents=True, exist_ok=True)
            tmp = t.with_name(".upd-" + secrets.token_hex(3))
            with zf.open(i) as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst)
            os.replace(tmp, t)
    old = sorted(BACKUPS.glob(project["id"] + "-*.zip"))
    for f in old[:-5]:
        try:
            f.unlink()
        except OSError:
            pass
    return len(plan), skipped, bname


def rollback(project, bname):
    import zipfile
    f = BACKUPS / bname
    if not re.match(r"^[a-z0-9_]+-\d{8}-\d{6}\.zip$", bname) or not f.exists() or not bname.startswith(project["id"] + "-"):
        raise ValueError("Копия не найдена")
    root = (HERE / project["dir"]).resolve()
    n = 0
    with zipfile.ZipFile(f) as z:
        for i in z.infolist():
            if i.filename == "__created__.json" or i.is_dir():
                continue
            t = (root / i.filename).resolve()
            if root not in t.parents:
                continue
            t.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as src, open(t, "wb") as dst:
                shutil.copyfileobj(src, dst)
            n += 1
        try:
            for rel in json.loads(z.read("__created__.json")):
                t = (root / rel).resolve()
                if root in t.parents and t.is_file():
                    t.unlink()
        except (KeyError, ValueError):
            pass
    return n


try:
    from shield import Shield
    SHIELD = Shield(limit=150)
except Exception:
    SHIELD = None
wiki_fetch_fn = lambda url: __import__("helper").wiki_fetch(url)


def wiki_api(params):
    """Запрос к API русской Википедии; другие адреса не допускаются."""
    import urllib.request
    from urllib.parse import urlencode
    url = "https://ru.wikipedia.org/w/api.php?" + urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "AnstarKeeper/1.0 (pet care search)"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read(2_000_000).decode("utf-8", "replace"))


def deps_state():
    return {k: bool(shutil.which(k)) for k in ("ssh", "cloudflared", "ngrok", "tuzy")}


class PanelServer:
    def __init__(self, keeper, conf):
        self.k = keeper
        self.conf = conf
        self.root = HERE / FILES_DIR_NAME
        self.root.mkdir(exist_ok=True)
        self.sessions = {}
        self.roles = {}
        self.update_lock = threading.Lock()
        self.fails = {}
        self.max_upload = int(conf.get("max_upload_mb", 2048)) * 1024 * 1024
        self.devices = {}
        self.care_cache, self.care_hits = {}, []
        if not conf.get("panel_hash") or conf.get("panel_default"):
            conf["panel_login"] = "Anmed"
            conf["panel_hash"] = hash_pw("Admin12345")
            conf["panel_default"] = True
            self.save_conf()

    def save_conf(self):
        try:
            data = json.loads(CONF.read_text(encoding="utf-8-sig")) if CONF.exists() else {}
        except Exception:
            data = {}
        for key in ("panel_login", "panel_hash", "panel_default", "panel_port", "tuzi_cmd", "projects", "shares", "cloud_quota_mb"):
            if key in self.conf:
                data[key] = self.conf[key]
        CONF.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def conf_view(self):
        ps = []
        for it in self.k.items:
            p = it["p"]
            ps.append({"id": p["id"], "title": p["title"], "port": p["port"], "domain": p.get("domain", ""), "has_cf": bool(p.get("cloudflared_token")),
                       "has_ngrok": bool(p.get("ngrok_token")), "tuzi": bool(p.get("tuzi")), "tuzi_fallback": bool(p.get("tuzi_fallback")), "tuzi_domain": p.get("tuzi_domain", ""), "tunnel": bool(it["tun"])})
        return {"projects": ps, "tuzi_cmd": self.conf.get("tuzi_cmd", "") or "tuzy http {port} --name {name}", "deps": deps_state()}

    def conf_save(self, d):
        """Меняет адрес, токены и Тузи одного проекта. Токены не возвращаются никогда: пустая строка удаляет, отсутствие поля оставляет как есть."""
        it = next((x for x in self.k.items if x["p"]["id"] == d.get("id")), None)
        if not it:
            raise ValueError("Проект не найден")
        p = it["p"]
        if "domain" in d:
            v = str(d["domain"]).strip()
            if v and not (HOST_RE.match(v) and "." in v):
                raise ValueError("Адрес в виде https://имя.ru")
            p["domain"] = ("https://" + v if v and not v.startswith("http") else v).rstrip("/")
            if not p["domain"]:
                p.pop("domain")
        for key in ("cloudflared_token", "ngrok_token"):
            if key in d and d[key] is not None:
                v = str(d[key]).strip()
                if v and not TOKEN_RE.match(v):
                    raise ValueError("Токен выглядит неверно: латиница, цифры и знаки _ - = .")
                if v:
                    p[key] = v
                else:
                    p.pop(key, None)
        if "tuzi" in d:
            p["tuzi"] = bool(d["tuzi"])
        if "tuzi_fallback" in d:
            p["tuzi_fallback"] = bool(d["tuzi_fallback"])
        if "tuzi_domain" in d:
            v = str(d["tuzi_domain"]).strip()
            if v and not HOST_RE.match(v):
                raise ValueError("Адрес Тузи в виде имя.домен")
            if v:
                p["tuzi_domain"] = v
            else:
                p.pop("tuzi_domain", None)
        if "tuzi_cmd" in d:
            v = str(d["tuzi_cmd"]).strip()
            if len(v) > 200 or re.search(r"[;&|`$<>\n]", v):
                raise ValueError("Команда Тузи без знаков ; & | ` $ < >")
            self.conf["tuzi_cmd"] = v
        self.save_conf()
        if it["tun"]:
            it["tun"].svc.fails = 0
            it["tun"].svc.next_try = 0
            it["tun"].svc.restart()
            self.k.event("Настройки адреса %s сохранены, туннель перезапускается" % p["title"])
            return "Сохранено. Туннель перезапускается."
        self.k.event("Настройки адреса %s сохранены" % p["title"])
        return "Сохранено. Чтобы изменения вступили в силу, перезапустите anstar3200."

    def safe(self, rel):
        parts = []
        for p in re.split(r"[\\/]+", rel or ""):
            if p in ("", "."):
                continue
            if p == "..":
                raise ValueError("Недопустимый путь")
            parts.append(re.sub(r"[\x00-\x1f<>:\"|?*]", "", p).strip()[:120])
        target = self.root.joinpath(*parts).resolve()
        root = self.root.resolve()
        if target != root and root not in target.parents:
            raise ValueError("Недопустимый путь")
        return target

    def who_dir(self, who):
        """Корень пользователя: у администратора вся папка «данные», у гостя из РКШ своя папка в «Облаке»."""
        if who and who.get("role") == "cloud":
            slug = re.sub(r"[^\w.\-]", "_", who.get("user", "user"))[:40] or "user"
            d = self.root / "Облако" / slug
            d.mkdir(parents=True, exist_ok=True)
            return d
        return self.root

    def shares(self):
        out = []
        for s in self.conf.get("shares", []) or []:
            if isinstance(s, dict) and s.get("name") and s.get("path"):
                out.append({"name": str(s["name"]), "path": str(s["path"]), "rw": bool(s.get("rw"))})
        return out

    def resolve(self, rel, who, write=False):
        """Путь внутри доступной пользователю области. Возвращает (путь, корень). Выйти за корень нельзя."""
        parts = []
        for p in re.split(r"[\\/]+", rel or ""):
            if p in ("", "."):
                continue
            if p == "..":
                raise ValueError("Недопустимый путь")
            parts.append(re.sub(r"[\x00-\x1f<>:\"|?*]", "", p).strip()[:120])
        base = self.who_dir(who)
        if parts and parts[0].startswith("@"):
            if who and who.get("role") != "admin":
                raise ValueError("Недопустимый путь")
            sh = next((s for s in self.shares() if s["name"] == parts[0][1:]), None)
            if not sh:
                raise ValueError("Папка не найдена")
            if write and not sh["rw"]:
                raise ValueError("Эта папка открыта только для чтения")
            base = Path(sh["path"]).resolve()
            parts = parts[1:]
        base = base.resolve()
        target = base.joinpath(*parts).resolve()
        if target != base and base not in target.parents:
            raise ValueError("Недопустимый путь")
        return target, base

    def dir_size(self, d):
        n = 0
        for r, _, fs in os.walk(str(d)):
            for f in fs:
                try:
                    n += os.path.getsize(os.path.join(r, f))
                except OSError:
                    pass
        return n

    def clean_name(self, name):
        n = re.sub(r"[\x00-\x1f<>:\"|?*\\/]", "", name or "").strip().lstrip(".")[:120]
        if not n:
            raise ValueError("Пустое имя файла")
        return n

    def care(self, q):
        """Помощник по уходу: исправляет вопрос, ищет в интернете и отвечает (модуль helper.py рядом с anstar3200)."""
        q = " ".join(str(q).split())[:300]
        if len(q) < 2:
            raise ValueError("Напишите вопрос")
        now = time.time()
        hit = self.care_cache.get(q.lower())
        if hit and now - hit[0] < 600:
            return hit[1]
        recent = [t for t in self.care_hits if now - t < 60]
        if len(recent) >= 20:
            raise ValueError("Слишком часто. Подождите минуту.")
        self.care_hits = recent + [now]
        import helper
        conf = {"url": os.environ.get("HELPER_URL", ""), "key": os.environ.get("HELPER_KEY", ""), "model": os.environ.get("HELPER_MODEL", "")}
        out = helper.ask(q, (), (), (), fetch=wiki_fetch_fn, llm_conf=conf if conf["url"] else None, free=os.environ.get("HELPER_FREE", "1") != "0")
        self.care_cache[q.lower()] = (now, out)
        if len(self.care_cache) > 200:
            self.care_cache.clear()
        return out

    def state(self):
        projects = []
        for it in self.k.items:
            p, srv, tun = it["p"], it["srv"], it["tun"]
            url = (tun.url if tun else "") or ""
            projects.append({"id": p["id"], "title": p["title"], "port": p["port"], "ok": bool(it["ok"]), "state": srv.state, "restarts": srv.restarts,
                             "paused": bool(getattr(srv, "paused", False)), "internal": bool(p.get("internal")), "tunnel": bool(tun), "url": url or self.k.urls.get(p["id"], "") if tun else "",
                             "tunnel_state": (tun.method + ", " + tun.svc.state) if tun else ""})
        return {"projects": projects, "events": list(self.k.events), "uptime": int(time.time() - self.k.started),
                "version": VERSION, "build": BUILD, "lan": lan_addresses(), "default_password": bool(self.conf.get("panel_default"))}

    def run(self):
        panel = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def send_json(self, code, obj, cookie=None):
                raw = json.dumps(obj, ensure_ascii=False).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.sec()
                if cookie:
                    self.send_header("Set-Cookie", cookie)
                self.end_headers()
                self.wfile.write(raw)

            def sec(self):
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

            def client_ip(self):
                ip = self.client_address[0]
                try:
                    if ipaddress.ip_address(ip.split("%")[0]).is_loopback:
                        xff = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
                        if xff:
                            ipaddress.ip_address(xff)
                            return xff
                except ValueError:
                    pass
                return ip

            def cur_tok(self):
                m = re.search(r"(?:^|;\s*)kp=([A-Za-z0-9_-]+)", self.headers.get("Cookie", ""))
                return m.group(1) if m else ""

            def local_only(self):
                if panel.conf.get("panel_remote", True):
                    return True
                if not is_local_client(self.client_address[0]):
                    self.send_json(403, {"error": "Панель доступна только из локальной сети"})
                    return False
                return True

            def who(self):
                tok = self.cur_tok()
                exp = panel.sessions.get(tok)
                if not (exp and exp > time.time()):
                    return None
                return panel.roles.get(tok) or {"role": "admin", "user": "admin"}

            def authed(self):
                ck = self.headers.get("Cookie", "")
                m = re.search(r"(?:^|;\s*)kp=([A-Za-z0-9_-]+)", ck)
                exp = panel.sessions.get(m.group(1)) if m else None
                return bool(exp and exp > time.time())

            def need_auth(self, post=False, admin=True):
                if post and self.headers.get("X-Panel") != "1":
                    self.send_json(403, {"error": "Запрос отклонён"})
                    return False
                w = self.who()
                if not w:
                    self.send_json(401, {"error": "Нужен вход"})
                    return False
                if admin and w["role"] != "admin":
                    self.send_json(403, {"error": "Нет доступа"})
                    return False
                return True

            def body_json(self):
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > 65536:
                        return {}
                    d = json.loads(self.rfile.read(n) or b"{}")
                    return d if isinstance(d, dict) else {}
                except Exception:
                    return {}

            def shield_ok(self):
                if SHIELD is None:
                    return True
                ok, wait = SHIELD.check(self.client_address[0], self.headers.get("X-Forwarded-For", ""), 0.25 if self.path.split("?")[0].endswith((".css", ".js", ".svg", ".png")) else 1.0)
                if not ok:
                    self.send_response(429)
                    self.send_header("Retry-After", str(wait))
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                return ok

            def do_GET(self):
                if not self.shield_ok():
                    return
                if not self.local_only():
                    return
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if u.path in ("/", "/index.html"):
                    return self.send_static(PANEL_HTML, "text/html; charset=utf-8")
                if u.path == "/help":
                    if not self.need_auth():
                        return
                    return self.send_help()
                if u.path == "/favicon.ico":
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if u.path == "/s.css":
                    return self.send_static(PANEL_CSS + LIQUID_CSS, "text/css; charset=utf-8")
                if u.path == "/s.js":
                    return self.send_static(PANEL_JS + "\n" + LIQUID_JS, "application/javascript; charset=utf-8")
                if u.path == "/api/state":
                    if self.need_auth():
                        self.send_json(200, panel.state())
                    return
                if u.path == "/api/conf":
                    if self.need_auth():
                        self.send_json(200, panel.conf_view())
                    return
                if u.path == "/api/devices":
                    if self.need_auth():
                        me = self.cur_tok()
                        items = [{"id": hashlib.sha256(k.encode()).hexdigest()[:10], "ua": v["ua"], "ip": v["ip"], "t": v["t"], "me": k == me}
                                 for k, v in panel.devices.items() if panel.sessions.get(k, 0) > time.time()]
                        self.send_json(200, {"items": sorted(items, key=lambda x: -x["t"])})
                    return
                if u.path == "/api/care":
                    if self.need_auth():
                        try:
                            self.send_json(200, panel.care(parse_qs(u.query).get("q", [""])[0]))
                        except ValueError as e:
                            self.send_json(400, {"error": str(e)})
                        except Exception:
                            self.send_json(502, {"error": "Не удалось получить ответ из интернета. Проверьте связь и повторите."})
                    return
                if u.path == "/api/backups":
                    if self.need_auth():
                        pid = (q.get("id") or [""])[0]
                        fs = sorted(BACKUPS.glob(re.sub(r"[^a-z0-9_]", "", pid) + "-*.zip"), reverse=True) if BACKUPS.exists() and pid else []
                        self.send_json(200, {"items": [{"name": f.name, "size": f.stat().st_size, "mtime": int(f.stat().st_mtime)} for f in fs]})
                    return
                if u.path == "/api/me":
                    w = self.who()
                    if not w:
                        return self.send_json(401, {"error": "Нужен вход"})
                    return self.send_json(200, {"role": w["role"], "user": w["user"], "version": VERSION})
                if u.path == "/sso":
                    return self.sso_in(q)
                if u.path == "/api/shares":
                    if self.need_auth():
                        self.send_json(200, {"items": panel.shares()})
                    return
                if u.path == "/api/files":
                    if not self.need_auth(admin=False):
                        return
                    try:
                        w = self.who()
                        d, base = panel.resolve((q.get("path") or [""])[0], w)
                        if not d.is_dir():
                            return self.send_json(404, {"error": "Папка не найдена"})
                        items = []
                        rel = (q.get("path") or [""])[0].strip("/\\")
                        if not rel and w["role"] == "admin":
                            for s in panel.shares():
                                items.append({"name": "@" + s["name"], "dir": True, "size": 0, "mtime": 0, "share": True, "rw": s["rw"]})
                        for e in sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                            try:
                                st = e.stat()
                                items.append({"name": e.name, "dir": e.is_dir(), "size": 0 if e.is_dir() else st.st_size, "mtime": int(st.st_mtime)})
                            except OSError:
                                pass
                        try:
                            free = shutil.disk_usage(str(base)).free
                        except Exception:
                            free = 0
                        out = {"items": items, "free": free, "max": panel.max_upload}
                        if w["role"] == "cloud":
                            quota = int(panel.conf.get("cloud_quota_mb", 5120)) * 1048576
                            out["quota"] = quota
                            out["used"] = panel.dir_size(base)
                        return self.send_json(200, out)
                    except ValueError as e:
                        return self.send_json(400, {"error": str(e)})
                if u.path == "/api/download":
                    if not self.need_auth(admin=False):
                        return
                    try:
                        f, _b = panel.resolve((q.get("path") or [""])[0], self.who())
                    except ValueError as e:
                        return self.send_json(400, {"error": str(e)})
                    if not f.is_file():
                        return self.send_json(404, {"error": "Файл не найден"})
                    size = f.stat().st_size
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(size))
                    self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(f.name))
                    self.sec()
                    self.end_headers()
                    with open(f, "rb") as fh:
                        while True:
                            chunk = fh.read(262144)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                    return
                self.send_json(404, {"error": "Не найдено"})

            def sso_in(self, q):
                """Вход в Облако по пропуску из РКШ. Даёт доступ только к своим файлам, управлять сайтами нельзя."""
                try:
                    import sso
                    r = sso.verify((q.get("t") or [""])[0], "cloud")
                except Exception:
                    r = None
                if not r:
                    self.send_response(302)
                    self.send_header("Location", "/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                tok = secrets.token_urlsafe(24)
                panel.sessions[tok] = time.time() + 7 * 86400
                panel.roles[tok] = {"role": "cloud", "user": r["sub"].split(":", 1)[-1]}
                panel.devices[tok] = {"ua": self.headers.get("User-Agent", "")[:160], "ip": self.client_ip(), "t": time.time()}
                sec = "; Secure" if self.headers.get("X-Forwarded-Proto", "") == "https" else ""
                self.send_response(302)
                self.send_header("Location", "/")
                self.send_header("Set-Cookie", "kp=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800%s" % (tok, sec))
                self.send_header("Content-Length", "0")
                self.end_headers()

            def send_help(self):
                raw = None
                for d in (HERE, HERE.parent, HERE / "static"):
                    f = d / "ИНСТРУКЦИЯ.html"
                    if f.is_file():
                        raw = f.read_bytes()
                        break
                if raw is None:
                    raw = "<!doctype html><meta charset=utf-8><body style=font:17px sans-serif;padding:24px>Файл ИНСТРУКЦИЯ.html не найден рядом с keeper.py. Положите его в папку программы.".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src https://text.pollinations.ai https://api.llm7.io; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(raw)

            def send_static(self, text, ctype):
                raw = text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                self.sec()
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                if not self.shield_ok():
                    return
                if not self.local_only():
                    return
                u = urlparse(self.path)
                q = parse_qs(u.query)
                ip = self.client_ip()
                if u.path == "/api/login":
                    if self.headers.get("X-Panel") != "1":
                        return self.send_json(403, {"error": "Запрос отклонён"})
                    d = self.body_json()
                    recent = [t for t in panel.fails.get(ip, []) if time.time() - t < 600]
                    allf = [t for t in panel.fails.get("*", []) if time.time() - t < 600]
                    if len(recent) >= 8 or len(allf) >= 40:
                        return self.send_json(429, {"error": "Слишком много попыток. Подождите 10 минут."})
                    ok = secrets.compare_digest(str(d.get("login", "")).strip().lower(), str(panel.conf.get("panel_login", "Anmed")).lower()) and check_pw(str(d.get("password", "")), panel.conf.get("panel_hash", ""))
                    if not ok:
                        panel.fails[ip] = recent + [time.time()]
                        panel.fails["*"] = allf + [time.time()]
                        return self.send_json(401, {"error": "Неверный логин или пароль"})
                    panel.fails.pop(ip, None)
                    tok = secrets.token_urlsafe(24)
                    panel.sessions[tok] = time.time() + 7 * 86400
                    panel.roles[tok] = {"role": "admin", "user": str(panel.conf.get("panel_login", "Anmed"))}
                    panel.devices[tok] = {"ua": self.headers.get("User-Agent", "")[:160], "ip": ip, "t": time.time()}
                    if not is_local_client(ip):
                        threading.Thread(target=notify_tg, args=(panel.conf, "Вход в панель с адреса %s" % ip), daemon=True).start()
                    for k in [k for k, v in panel.sessions.items() if v < time.time()]:
                        panel.sessions.pop(k, None)
                    sec = "; Secure" if self.headers.get("X-Forwarded-Proto", "") == "https" else ""
                    return self.send_json(200, {"ok": True}, "kp=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=604800%s" % (tok, sec))
                if not self.need_auth(post=True, admin=u.path not in ("/api/upload", "/api/mkdir", "/api/delete", "/api/logout")):
                    return
                if u.path == "/api/shares/add":
                    d = self.body_json()
                    name = str(d.get("name", "")).strip()
                    pth = Path(str(d.get("path", "")).strip()).expanduser()
                    if not re.fullmatch(r"[\w\- ]{1,30}", name):
                        return self.send_json(400, {"error": "Название: буквы, цифры, пробел, до 30 знаков"})
                    if not pth.is_dir() or pth == Path(pth.anchor):
                        return self.send_json(400, {"error": "Папка не найдена или это корень диска"})
                    lst = [s for s in panel.shares() if s["name"] != name]
                    lst.append({"name": name, "path": str(pth.resolve()), "rw": bool(d.get("rw"))})
                    panel.conf["shares"] = lst[:20]
                    panel.save_conf()
                    return self.send_json(200, {"ok": True})
                if u.path == "/api/shares/remove":
                    d = self.body_json()
                    panel.conf["shares"] = [s for s in panel.shares() if s["name"] != d.get("name")]
                    panel.save_conf()
                    return self.send_json(200, {"ok": True})
                if u.path == "/api/devices/revoke":
                    d = self.body_json()
                    me = self.cur_tok()
                    for k in list(panel.sessions):
                        hid = hashlib.sha256(k.encode()).hexdigest()[:10]
                        if k != me and (d.get("all_other") or d.get("id") == hid):
                            panel.sessions.pop(k, None)
                            panel.devices.pop(k, None)
                    return self.send_json(200, {"ok": True})
                if u.path == "/api/logout":
                    m = re.search(r"kp=([A-Za-z0-9_-]+)", self.headers.get("Cookie", ""))
                    if m:
                        panel.sessions.pop(m.group(1), None)
                    return self.send_json(200, {"ok": True}, "kp=; Path=/; Max-Age=0")
                if u.path == "/api/update":
                    return self.update(q)
                if u.path == "/api/upload":
                    return self.upload(q)
                d = self.body_json()
                if u.path == "/api/portal/pass":
                    if not self.need_auth(post=True):
                        return
                    pid = str(d.get("id", ""))
                    if pid not in PORTAL_IDS or not any(x["p"]["id"] == pid for x in panel.k.items):
                        return self.send_json(400, {"error": "Для этого сайта вход одним нажатием не настроен"})
                    try:
                        import portal_sso
                        tok = portal_sso.issue(pid)
                    except Exception as e:
                        return self.send_json(500, {"error": "Не удалось выдать пропуск: %s" % e})
                    panel.k.event("Вход в админку: " + pid)
                    return self.send_json(200, {"path": "/api/portal_in?t=" + tok if pid != "hin" else "/api/portal-in?t=" + tok})
                if u.path == "/api/action":
                    it = next((x for x in panel.k.items if x["p"]["id"] == d.get("id")), None)
                    act = d.get("action")
                    if not it or act not in ("restart", "stop", "start", "new_tunnel"):
                        return self.send_json(400, {"error": "Неизвестное действие"})
                    srv, tun = it["srv"], it["tun"]
                    if act == "stop":
                        srv.paused = True
                        srv.restart()
                        panel.k.event("%s остановлен из панели" % it["p"]["title"])
                    elif act == "start":
                        srv.paused = False
                        srv.next_try = 0
                        srv.fails = 0
                        panel.k.event("%s запущен из панели" % it["p"]["title"])
                    elif act == "restart":
                        srv.paused = False
                        srv.fails = 0
                        srv.next_try = 0
                        srv.restart()
                        panel.k.event("%s перезапущен из панели" % it["p"]["title"])
                    elif act == "new_tunnel" and tun:
                        tun.svc.fails = 0
                        tun.svc.next_try = 0
                        tun.svc.restart()
                        panel.k.event("Новый адрес для %s по запросу из панели" % it["p"]["title"])
                    return self.send_json(200, {"ok": True})
                if u.path == "/api/conf":
                    try:
                        msg = panel.conf_save(d)
                    except ValueError as e:
                        return self.send_json(400, {"error": str(e)})
                    return self.send_json(200, {"ok": True, "message": msg})
                if u.path == "/api/rollback":
                    it = next((x for x in panel.k.items if x["p"]["id"] == d.get("id")), None)
                    if not it:
                        return self.send_json(400, {"error": "Проект не найден"})
                    try:
                        n = rollback(it["p"], str(d.get("name", "")))
                    except (ValueError, OSError) as e:
                        return self.send_json(400, {"error": str(e)})
                    it["srv"].paused = False
                    it["srv"].fails = 0
                    it["srv"].next_try = 0
                    it["srv"].restart()
                    panel.k.event("%s: возвращена прежняя версия (%d файлов)" % (it["p"]["title"], n))
                    return self.send_json(200, {"ok": True, "files": n})
                if u.path == "/api/mkdir":
                    try:
                        base, _r = panel.resolve(d.get("path"), self.who(), write=True)
                        new = base / panel.clean_name(str(d.get("name", "")))
                        new.mkdir(exist_ok=True)
                        return self.send_json(200, {"ok": True})
                    except (ValueError, OSError) as e:
                        return self.send_json(400, {"error": str(e)})
                if u.path == "/api/delete":
                    try:
                        t, rt = panel.resolve(d.get("path"), self.who(), write=True)
                        if t == rt:
                            return self.send_json(400, {"error": "Корневую папку удалить нельзя"})
                        if t.is_dir():
                            shutil.rmtree(t)
                        elif t.exists():
                            t.unlink()
                        return self.send_json(200, {"ok": True})
                    except (ValueError, OSError) as e:
                        return self.send_json(400, {"error": str(e)})
                if u.path == "/api/password":
                    new = str(d.get("new", ""))
                    if not check_pw(str(d.get("old", "")), panel.conf.get("panel_hash", "")):
                        return self.send_json(400, {"error": "Текущий пароль неверный"})
                    if not 8 <= len(new) <= 128:
                        return self.send_json(400, {"error": "Новый пароль: от 8 знаков"})
                    panel.conf["panel_hash"] = hash_pw(new)
                    panel.conf["panel_default"] = False
                    panel.save_conf()
                    return self.send_json(200, {"ok": True})
                self.send_json(404, {"error": "Не найдено"})

            def update(self, q):
                it = next((x for x in panel.k.items if x["p"]["id"] == (q.get("id") or [""])[0]), None)
                if not it:
                    return self.send_json(400, {"error": "Выберите проект"})
                length = int(self.headers.get("Content-Length") or -1)
                if length <= 0:
                    return self.send_json(411, {"error": "Пустой файл"})
                if length > MAX_UPDATE:
                    return self.send_json(413, {"error": "Обновление больше %d МБ" % (MAX_UPDATE // 1048576)})
                if not panel.update_lock.acquire(blocking=False):
                    return self.send_json(409, {"error": "Другое обновление ещё применяется"})
                tmp = HERE / (".update-" + secrets.token_hex(4) + ".zip")
                try:
                    got = 0
                    with open(tmp, "wb") as fh:
                        while got < length:
                            chunk = self.rfile.read(min(262144, length - got))
                            if not chunk:
                                break
                            fh.write(chunk)
                            got += len(chunk)
                    if got != length:
                        self.close_connection = True
                        return
                    try:
                        n, skipped, bname = apply_update(it["p"], tmp)
                    except (ValueError, OSError) as e:
                        return self.send_json(400, {"error": str(e)})
                    it["srv"].paused = False
                    it["srv"].fails = 0
                    it["srv"].next_try = 0
                    it["srv"].restart()
                    panel.k.event("%s обновлён: %d файлов" % (it["p"]["title"], n))
                    self.send_json(200, {"ok": True, "files": n, "skipped": skipped, "backup": bname})
                finally:
                    panel.update_lock.release()
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        pass

            def upload(self, q):
                try:
                    length = int(self.headers.get("Content-Length") or -1)
                    if length < 0:
                        return self.send_json(411, {"error": "Не указан размер"})
                    if length > panel.max_upload:
                        return self.send_json(413, {"error": "Файл больше допустимого (%d МБ)" % (panel.max_upload // 1048576)})
                    w = self.who()
                    folder, base = panel.resolve((q.get("path") or [""])[0], w, write=True)
                    if w["role"] == "cloud" and panel.dir_size(base) + length > int(panel.conf.get("cloud_quota_mb", 5120)) * 1048576:
                        return self.send_json(507, {"error": "Облако заполнено. Удалите ненужное."})
                    try:
                        free = shutil.disk_usage(str(base)).free
                    except Exception:
                        free = length + 1
                    if length > free - 50 * 1048576:
                        return self.send_json(507, {"error": "Не хватает места на диске"})
                    folder.mkdir(parents=True, exist_ok=True)
                    name = panel.clean_name((q.get("name") or [""])[0])
                except ValueError as e:
                    return self.send_json(400, {"error": str(e)})
                dest = folder / name
                n = 1
                while dest.exists():
                    stem, dot, ext = name.rpartition(".")
                    dest = folder / (("%s (%d).%s" % (stem, n, ext)) if dot and stem else "%s (%d)" % (name, n))
                    n += 1
                tmp = folder / (".загрузка-" + secrets.token_hex(4))
                got = 0
                try:
                    with open(tmp, "wb") as fh:
                        while got < length:
                            chunk = self.rfile.read(min(262144, length - got))
                            if not chunk:
                                break
                            fh.write(chunk)
                            got += len(chunk)
                    if got != length:
                        tmp.unlink(missing_ok=True)
                        self.close_connection = True
                        return
                    tmp.replace(dest)
                except OSError as e:
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        pass
                    return self.send_json(500, {"error": "Не удалось сохранить: %s" % e})
                panel.k.event("Загружен файл %s (%d КБ)" % (dest.name, got // 1024))
                self.send_json(200, {"ok": True, "name": dest.name})

        port = int(self.conf.get("panel_port", 8099))
        for p in range(port, port + 10):
            try:
                srv = ThreadingHTTPServer(("0.0.0.0", p), H)
                srv.daemon_threads = True
                self.port = p
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                return p
            except OSError:
                continue
        return 0


# ---------------------------------------------------------------- автозапуск

def install_boot(remove=False):
    """Автозапуск: Termux:Boot (телефон), папка автозагрузки (Windows), ярлык входа (Linux, Mac)."""
    py = sys.executable or "python"
    LOGS.mkdir(exist_ok=True)
    if IS_TERMUX:
        f = Path.home() / ".termux" / "boot" / "keeper.sh"
        if remove:
            f.unlink(missing_ok=True)
            print("Автозапуск выключен.")
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("#!/data/data/com.termux/files/usr/bin/bash\ntermux-wake-lock\ncd \"%s\"\nexec python keeper.py --plain >> logs/boot.log 2>&1\n" % HERE, encoding="utf-8")
        f.chmod(0o755)
        print("Готово: %s" % f)
        print("Установите приложение Termux:Boot (из того же источника, что и Termux) и один раз откройте его.")
        print("После перезагрузки телефона anstar3200 запустится сам.")
        return
    if IS_WIN:
        base = os.environ.get("APPDATA", "")
        f = Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "AnstarPrograms.bat"
        if remove:
            f.unlink(missing_ok=True)
            print("Автозапуск выключен.")
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('@echo off\r\ncd /d "%s"\r\nstart "" /min "%s" keeper.py --plain\r\n' % (HERE, py), encoding="utf-8")
        print("Готово: %s" % f)
        print("anstar3200 будет запускаться при входе в Windows.")
        return
    if sys.platform == "darwin":
        f = Path.home() / "Library" / "LaunchAgents" / "dev.anstar.keeper.plist"
        if remove:
            subprocess.run(["launchctl", "unload", str(f)], capture_output=True)
            f.unlink(missing_ok=True)
            print("Автозапуск выключен.")
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>Label</key><string>dev.anstar.keeper</string>'
                     '<key>ProgramArguments</key><array><string>%s</string><string>%s</string><string>--plain</string></array>'
                     '<key>WorkingDirectory</key><string>%s</string><key>RunAtLoad</key><true/><key>KeepAlive</key><true/></dict></plist>' % (py, HERE / "keeper.py", HERE), encoding="utf-8")
        subprocess.run(["launchctl", "load", str(f)], capture_output=True)
        print("Готово: %s" % f)
        return
    f = Path.home() / ".config" / "autostart" / "anstar-keeper.desktop"
    if remove:
        f.unlink(missing_ok=True)
        print("Автозапуск выключен.")
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("[Desktop Entry]\nType=Application\nName=AnstarPrograms\nPath=%s\nExec=%s keeper.py --plain\nX-GNOME-Autostart-enabled=true\n" % (HERE, py), encoding="utf-8")
    print("Готово: %s" % f)
    print("anstar3200 будет запускаться при входе в систему.")


def tuzy_login():
    exe = shutil.which("tuzy")
    if not exe:
        print("Программа tuzy не найдена. Установите её по инструкции на сайте Tuzy и повторите.")
        return 1
    print("Сейчас откроется вход в Tuzy. Введите данные своего аккаунта.")
    return subprocess.call([exe, "login"])


def wake_lock():
    if shutil.which("termux-wake-lock"):
        try:
            subprocess.run(["termux-wake-lock"], timeout=10, capture_output=True)
            return True
        except Exception:
            return False
    return False


def main():
    fix_console()
    args = sys.argv[1:]
    if "--install-boot" in args or "--remove-boot" in args:
        install_boot("--remove-boot" in args)
        return
    if "--tuzy-login" in args:
        sys.exit(tuzy_login())
    if "--disk-code" in args:
        i = args.index("--disk-code")
        code = args[i + 1].strip() if i + 1 < len(args) else ""
        if not code:
            sys.exit("Укажите код: python keeper.py --disk-code КОД (код виден на сайте просмотра Unmet Диска)")
        c = load_conf()
        c.setdefault("disk_agent", {})["code"] = code
        c["disk_agent"]["enabled"] = True
        CONF.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Код сохранён. Запустите anstar3200, и устройство подключится к диску само.")
        return
    only = args[args.index("--only") + 1] if "--only" in args and args.index("--only") + 1 < len(args) else None
    conf = load_conf()
    if "--tunnel" in args and args.index("--tunnel") + 1 < len(args) and args[args.index("--tunnel") + 1] in TUN_IDS:
        conf["tunnel_choice"] = args[args.index("--tunnel") + 1]
    elif "--plain" not in args and "--no-tunnel" not in args:
        def _save():
            try:
                raw = json.loads(CONF.read_text(encoding="utf-8-sig")) if CONF.exists() else {}
                for kk in ("tunnel_choice", "tunnel_ask", "domain_url", "tunnel_cmd", "ngrok_token"):
                    raw[kk] = conf[kk]
                CONF.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
        choose_tunnel(conf, _save, force="--choose-tunnel" in args)
    if conf.get("tunnel_choice") == "domain" and conf.get("domain_url"):
        for pr in conf["projects"]:
            d = conf["domain_url"].strip()
            d = d.replace("{id}", pr["id"]) if "{id}" in d else (d if len(conf["projects"]) == 1 else pr["id"] + "." + d)
            pr["domain"] = d if d.startswith("http") else "https://" + d
            pr["tunnel"] = False
            pr["tuzi"] = False
    print("Запускаю сайты, это займёт несколько секунд...", flush=True)
    k = Keeper(conf, only, "--no-tunnel" in args, "--plain" in args)
    print("Запустил сайты, поднимаю панель...", flush=True)
    if conf.get("panel_enabled", True):
        try:
            k.panel = PanelServer(k, conf)
            pp = k.panel.run()
            if pp:
                ips = lan_addresses()
                k.panel_urls = ["http://%s:%d" % (ip, pp) for ip in ips] or ["http://127.0.0.1:%d" % pp]
                k.event("Панель управления: %s" % k.panel_urls[0])
            else:
                k.event("Не удалось запустить панель: все порты 8099-8108 заняты")
        except Exception as e:
            k.event("Панель не запущена: %s" % e)
    if conf.get("panel_tuzy") and "--no-tunnel" not in args and k.panel and k.panel.port:
        k.add_internal_tunnel("panel", "Панель управления", k.panel.port, conf["panel_tuzy"])
    if conf.get("open_browser", True) and not IS_TERMUX and k.panel_urls and "--plain" not in args:
        try:
            import webbrowser
            threading.Timer(2.5, webbrowser.open, ["http://127.0.0.1:%s" % k.panel.port]).start()
        except Exception:
            pass
    print("Панель готова, открываю главный экран...", flush=True)
    if IS_TERMUX:
        k.event("Блокировка сна включена" if wake_lock() else "termux-wake-lock не найден: телефон может уснуть")
    if not shutil.which("ssh") and not shutil.which("cloudflared") and not shutil.which("tuzy") and not ("--no-tunnel" in args):
        k.event("Нет ssh и cloudflared: внешний адрес не получить (pkg install openssh)")

    k.gui = None
    if IS_TERMUX and "--no-gui" not in args and "--plain" not in args and conf.get("gui", True):
        try:
            import kgui
            k.gui = kgui.start(k)
        except Exception:
            k.gui = None
        k.event("Окно Termux:GUI открыто" if k.gui else "Termux:GUI не найден, работаю в терминале")

    def bye(*_):
        k.running = False
    signal.signal(signal.SIGINT, bye)
    try:
        signal.signal(signal.SIGTERM, bye)
    except Exception:
        pass
    while True:
        try:
            k.loop()
            break
        except KeyboardInterrupt:
            break
        except Exception as e:
            # сам anstar3200 не должен падать: пишем причину и продолжаем
            k.event("Внутренняя ошибка: %s" % e)
            log_to("keeper", repr(e))
            time.sleep(2)
            if not k.running:
                break
    k.stop_all()
    print("\nОстановлено.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except SystemExit:
        raise
    except Exception:
        import traceback
        err = traceback.format_exc()
        print("\nanstar3200 не смог запуститься:\n" + err)
        try:
            log_to("keeper", err)
        except Exception:
            pass
        sys.exit(1)
