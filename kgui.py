"""Окно anstar3200 в Termux:GUI. Если приложения Termux:GUI или python-пакета termuxgui нет,
start() возвращает None, и anstar3200 работает в обычном терминале.

Установка окна (один раз):  приложение Termux:GUI из того же источника, что и Termux, затем  pip install termuxgui
"""
import json
import os
import threading
import time

BG = 0xFF0B1220
CARD = 0xFF1B2638
INK = 0xFFF5F7FB
MUTED = 0xFF9AA7BD
GOOD = 0xFF30D158
WAIT = 0xFFFFD60A
BAD = 0xFFFF453A
BLUE = 0xFF2997FF


def _try(fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception:
        return None


def _run(cmd, data=None):
    import subprocess
    try:
        subprocess.Popen(cmd, stdin=subprocess.PIPE if data is not None else None, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def _copy(text):
    try:
        import subprocess
        p = subprocess.Popen(["termux-clipboard-set"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        p.communicate(text.encode("utf-8"), timeout=5)
        return True
    except Exception:
        return False


IZ_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "newyear")
IZ_ACTS = [("f", "Вперёд"), ("b", "Назад"), ("l", "Влево"), ("r", "Вправо"), ("stop", "Стоп"), ("flash", "Фонарик"),
           ("scene", "Следующая сцена"), ("egg", "Пасхалка"), ("rev", "Направление"), ("menu", "Меню на хабе"), ("none", "Ничего")]
IZ_KEYS = [("LP", "Левый плюс"), ("LM", "Левый минус"), ("LS", "Левая красная"), ("RP", "Правый плюс"), ("RM", "Правый минус"),
           ("RS", "Правая красная"), ("G", "Зелёная")]
IZ_DEF = {"keys": {"LP": "f", "LM": "b", "LS": "stop", "RP": "r", "RM": "l", "RS": "flash", "G": "menu"}, "lid": 1, "deg": 90,
          "t1": 60, "t2": 30, "t3": 12, "hold": 4, "holdms": 1500,
          "map": {"red": "off", "green": "grass", "blue": "ice", "yellow": "dawn", "white": "party"}}


def iz_load():
    cfg = json.loads(json.dumps(IZ_DEF))
    try:
        with open(os.path.join(IZ_DIR, "izba_cfg.json"), encoding="utf-8") as f:
            d = json.load(f)
        for k in ("lid", "deg", "t1", "t2", "t3", "hold", "holdms"):
            if isinstance(d.get(k), int):
                cfg[k] = d[k]
        cfg["keys"].update({k: v for k, v in (d.get("keys") or {}).items() if k in cfg["keys"] and v in dict(IZ_ACTS)})
        cfg["map"].update({k: v for k, v in (d.get("map") or {}).items() if k in cfg["map"]})
    except Exception:
        pass
    return cfg


def iz_program(cfg):
    with open(os.path.join(IZ_DIR, "izba_hub_template.py"), encoding="utf-8") as f:
        t = f.read()
    keys = {k: cfg["keys"][k] for k in cfg["keys"]}
    v = {"T1": cfg["t1"], "T2": cfg["t2"], "T3": cfg["t3"], "HOLD_D": cfg["hold"], "HOLD_MS": cfg["holdms"],
         "C_RED": cfg["map"]["red"], "C_GREEN": cfg["map"]["green"], "C_BLUE": cfg["map"]["blue"],
         "C_YELLOW": cfg["map"]["yellow"], "C_WHITE": cfg["map"]["white"], "LID_ON": 1 if cfg["lid"] else 0,
         "LID_DEG": cfg["deg"], "KEYS": json.dumps(keys)}
    for k, x in v.items():
        t = t.replace("{{%s}}" % k, str(x))
    return t


def iz_save(cfg):
    """Сохраняет настройки и готовую программу хаба. Возвращает список путей."""
    os.makedirs(IZ_DIR, exist_ok=True)
    with open(os.path.join(IZ_DIR, "izba_cfg.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    text = iz_program(cfg)
    out = []
    for d in (IZ_DIR, os.path.expanduser("~/storage/downloads")):
        try:
            if os.path.isdir(d):
                p = os.path.join(d, "izba_hub.py")
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text)
                out.append(p)
        except Exception:
            pass
    return out


class Gui:
    def __init__(self, keeper, tg, conn, act):
        self.k, self.tg, self.c, self.a = keeper, tg, conn, act
        self.alive = True
        self.rows = {}
        self.btns = {}
        self._build()
        threading.Thread(target=self._events, daemon=True).start()
        threading.Thread(target=self._refresh, daemon=True).start()

    def _text(self, parent, text, size=None, color=INK, margin=12):
        tg = self.tg
        v = tg.TextView(self.a, text, parent)
        if size:
            _try(v.settextsize, size)
        _try(v.settextcolor, color)
        _try(v.setmargin, margin)
        return v

    def _row(self, parent):
        tg = self.tg
        try:
            return tg.LinearLayout(self.a, parent, False)
        except Exception:
            return tg.LinearLayout(self.a, parent)

    def _btn(self, parent, text, pid, what):
        b = self.tg.Button(self.a, text, parent)
        self.btns[b.id] = (pid, what)
        _try(b.setmargin, 4)
        return b

    def _build(self):
        tg, a = self.tg, self.a
        scroll = tg.NestedScrollView(a)
        root = tg.LinearLayout(a, scroll)
        _try(root.setbackgroundcolor, BG)
        self._text(root, "anstar3200", 30, INK, 18)
        self.sub = self._text(root, "", 14, MUTED, 18)
        self.sum = self._text(root, "", 16, GOOD, 18)
        top = self._row(root)
        self._btn(top, "Открыть панель", "*", "panel")
        self._btn(top, "Копировать адрес панели", "*", "copypanel")
        self.iz = iz_load()
        self.izb = {}
        lc = tg.LinearLayout(a, root)
        _try(lc.setbackgroundcolor, CARD)
        _try(lc.setmargin, 12)
        self._text(lc, "Пульт Lego Boost", 22, INK, 14)
        self.izt = None
        cols = self._row(lc)
        for side, title in (("L", "Левая сторона"), ("R", "Правая сторона")):
            col = tg.LinearLayout(a, cols)
            self._text(col, title, 13, MUTED, 8)
            for sym, code in (("+", side + "P"), ("стоп", side + "S"), ("-", side + "M")):
                self.izb[code] = self._btn(col, "", "iz", "key:" + code)
        self.izb["G"] = self._btn(lc, "", "iz", "key:G")
        self._text(lc, "Крышка ящика", 15, INK, 10)
        lr = self._row(lc)
        self.izb["lid"] = self._btn(lr, "", "iz", "lid")
        self._btn(lr, "-15", "iz", "deg-")
        self._btn(lr, "+15", "iz", "deg+")
        self._btn(lc, "Подключить хаб и пульт", "iz", "connect")
        sv = self._btn(lc, "Сохранить программу хаба", "iz", "save")
        _try(sv.setbackgroundcolor, GOOD)
        self._izshow()
        for it in self.k.items:
            pid = it["p"]["id"]
            card = tg.LinearLayout(a, root)
            _try(card.setbackgroundcolor, CARD)
            _try(card.setmargin, 12)
            name = self._text(card, it["p"]["title"], 20, INK, 12)
            st = self._text(card, "", 15, MUTED, 12)
            url = self._text(card, "", 14, BLUE, 12)
            r1 = self._row(card)
            self._btn(r1, "Открыть", pid, "open")
            self._btn(r1, "Копировать", pid, "copy")
            r2 = self._row(card)
            self._btn(r2, "Перезапустить", pid, "restart")
            if it["tun"]:
                self._btn(r2, "Новый адрес", pid, "tunnel")
            toggle = self._btn(r2, "Стоп", pid, "toggle")
            self.rows[pid] = (name, st, url, toggle)
        self._text(root, "События", 18, INK, 18)
        self.ev = self._text(root, "", 13, MUTED, 18)
        self._btn(root, "Остановить все сайты", "*", "stopall")
        self._text(root, "AnstarPrograms", 12, MUTED, 18)

    def _events(self):
        tg = self.tg
        try:
            for ev in self.c.events():
                if ev.type == tg.Event.destroy:
                    break
                if ev.type == tg.Event.click:
                    pair = self.btns.get(ev.value.get("id"))
                    if pair:
                        self._do(*pair)
        except Exception:
            pass
        self.alive = False
        self.k.gui = None

    def _izshow(self):
        acts = dict(IZ_ACTS)
        sym = {"LP": "+", "LM": "-", "LS": "стоп", "RP": "+", "RM": "-", "RS": "стоп", "G": "зелёная"}
        for code, _ in IZ_KEYS:
            _try(self.izb[code].settext, "%s\n%s" % (sym[code], acts.get(self.iz["keys"][code], "")))
        _try(self.izb["lid"].settext, "Мотор: " + ("есть, %d градусов" % self.iz["deg"] if self.iz["lid"] else "нет"))

    def _izdo(self, what):
        z = self.iz
        if what.startswith("key:"):
            code = what[4:]
            codes = [c for c, _ in IZ_ACTS]
            z["keys"][code] = codes[(codes.index(z["keys"][code]) + 1) % len(codes)]
        elif what == "lid":
            z["lid"] = 0 if z["lid"] else 1
        elif what == "deg-":
            z["deg"] = max(20, z["deg"] - 15)
        elif what == "deg+":
            z["deg"] = min(360, z["deg"] + 15)
        elif what == "connect":
            ti = self._item("termuxgui")
            port = (ti or {}).get("p", {}).get("port", 5400)
            _run(["termux-open-url", "http://127.0.0.1:%s/izba.html#lego" % port])
            self.k.event("Страница подключения открыта в браузере: Bluetooth хаба работает только там")
            return
        elif what == "save":
            try:
                out = iz_save(z)
                self.k.event("Программа хаба сохранена: " + ", ".join(out))
            except Exception as e:
                self.k.event("Не удалось сохранить программу хаба: %s" % e)
        self._izshow()

    def _item(self, pid):
        return next((x for x in self.k.items if x["p"]["id"] == pid), None)

    def _do(self, pid, what):
        k = self.k
        if pid == "iz":
            self._izdo(what)
            return
        if pid == "*":
            if what == "panel" and k.panel_urls:
                _run(["termux-open-url", k.panel_urls[0]])
            elif what == "copypanel" and k.panel_urls:
                k.event("Адрес панели скопирован" if _copy(k.panel_urls[0]) else "Не удалось скопировать (нужен Termux:API)")
            elif what == "stopall":
                for it in k.items:
                    if not it["p"].get("internal"):
                        it["srv"].paused = True
                        it["srv"].restart()
                k.event("Все сайты остановлены из окна")
            return
        it = self._item(pid)
        if not it:
            return
        tun = it["tun"]
        addr = (tun.url if tun and tun.url else "") or k.urls.get(pid, "")
        if what == "open":
            link = addr or "http://127.0.0.1:%s" % it["p"].get("port", "")
            _run(["termux-open-url", link])
        elif what == "copy":
            k.event(("Адрес %s скопирован" % it["p"]["title"]) if addr and _copy(addr) else "Адреса пока нет или нет Termux:API")
        elif what == "restart":
            it["srv"].paused = False
            it["srv"].fails = 0
            it["srv"].next_try = 0
            it["srv"].restart()
            k.event("%s перезапущен из окна" % it["p"]["title"])
        elif what == "toggle":
            if getattr(it["srv"], "paused", False):
                it["srv"].paused = False
                it["srv"].fails = 0
                it["srv"].next_try = 0
                k.event("%s запущен из окна" % it["p"]["title"])
            else:
                it["srv"].paused = True
                it["srv"].restart()
                k.event("%s остановлен из окна" % it["p"]["title"])
        elif what == "tunnel" and tun:
            tun.svc.fails = 0
            tun.svc.next_try = 0
            tun.svc.restart()
            k.event("Новый адрес для %s" % it["p"]["title"])

    def _refresh(self):
        while self.alive:
            up = int(time.time() - self.k.started)
            n_ok = sum(1 for it in self.k.items if it["ok"])
            total = len(self.k.items)
            _try(self.sub.settext, "Работает %d ч %02d мин" % (up // 3600, up % 3600 // 60) + ("   Панель: " + self.k.panel_urls[0] if self.k.panel_urls else ""))
            _try(self.sum.settext, "Работает %d из %d" % (n_ok, total))
            _try(self.sum.settextcolor, GOOD if n_ok == total else WAIT if n_ok else BAD)
            for it in self.k.items:
                row = self.rows.get(it["p"]["id"])
                if not row:
                    continue
                ok = bool(it["ok"])
                paused = bool(getattr(it["srv"], "paused", False))
                _try(row[1].settext, "Работает" if ok else "Остановлен" if paused else "Запускается: %s" % it["srv"].state)
                _try(row[1].settextcolor, GOOD if ok else MUTED if paused else WAIT)
                tun = it["tun"]
                _try(row[2].settext, (tun.url if tun and tun.url else "Адрес ещё не получен") if tun else "")
                _try(row[3].settext, "Запустить" if paused else "Стоп")
            _try(self.ev.settext, "\n".join(list(self.k.events)[-8:]))
            time.sleep(2)


def start(keeper):
    """Открывает окно. Возвращает объект окна или None, если Termux:GUI недоступен."""
    try:
        import termuxgui as tg
    except Exception:
        return None
    box = []

    def go():
        try:
            conn = tg.Connection()
            act = tg.Activity(conn)
            box.append(Gui(keeper, tg, conn, act))
        except Exception:
            pass

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(10)
    return box[0] if box else None
