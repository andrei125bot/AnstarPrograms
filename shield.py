"""Защита от перегрузки и DDoS на уровне самого сайта.

- лимит запросов с одного адреса за окно времени (дешёвые файлы считаются дешевле);
- повторные нарушения ведут к временному бану, забаненный отсекается до всякой работы;
- общий предел нагрузки: при наплыве со многих адресов лимиты на адрес ужесточаются;
- реальный адрес берётся из заголовка туннеля только если запрос пришёл с этого же компьютера.
Только стандартная библиотека. Против атак, забивающих сам канал, нужна защита на стороне
туннеля или CDN: сайт на своём компьютере её не заменяет.
"""
import ipaddress
import threading
import time


def _is_local(addr):
    try:
        ip = ipaddress.ip_address(str(addr).split("%")[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def client_ip(remote, xff=""):
    """Если запрос пришёл с этого компьютера или из домашней сети (туннель, прокси), берём последний
    адрес из X-Forwarded-For: его добавил сам туннель, а не клиент."""
    remote = str(remote or "?")
    if xff and _is_local(remote):
        last = xff.split(",")[-1].strip()
        try:
            ipaddress.ip_address(last)
            return last
        except ValueError:
            pass
    return remote


class Shield:
    def __init__(self, limit=120, window=10, ban_seconds=600, strikes=3, global_per_sec=400, max_tracked=50000):
        self.limit, self.window, self.ban_seconds = limit, window, ban_seconds
        self.strikes_max, self.global_per_sec, self.max_tracked = strikes, global_per_sec, max_tracked
        self.hits = {}      # адрес -> список отметок времени
        self.strikes = {}   # адрес -> [число нарушений, время последнего]
        self.banned = {}    # адрес -> до какого времени
        self.recent = []    # отметки времени всех запросов за последние 5 секунд
        self.lock = threading.Lock()
        self.last_clean = 0.0

    def attack_mode(self, now=None):
        now = now or time.time()
        return len([t for t in self.recent if now - t < 5]) > self.global_per_sec * 5

    def check(self, remote, xff="", cost=1.0, now=None):
        """Возвращает (можно ли обработать, через сколько секунд повторить)."""
        now = now or time.time()
        ip = client_ip(remote, xff)
        if ip in ("127.0.0.1", "::1") and not xff:
            return True, 0
        with self.lock:
            until = self.banned.get(ip, 0)
            if until > now:
                return False, int(until - now) + 1
            if until:
                self.banned.pop(ip, None)
            self.recent.append(now)
            if len(self.recent) > self.global_per_sec * 12:
                self.recent = [t for t in self.recent if now - t < 5]
            lim = self.limit / 4 if self.attack_mode(now) else self.limit
            lst = [x for x in self.hits.get(ip, []) if now - x[0] < self.window]
            used = sum(x[1] for x in lst) + cost
            if used > lim:
                self.hits[ip] = lst
                s = self.strikes.get(ip, [0, now])
                s = [s[0] + 1 if now - s[1] < 600 else 1, now]
                self.strikes[ip] = s
                if s[0] >= self.strikes_max:
                    self.banned[ip] = now + self.ban_seconds
                    self.strikes.pop(ip, None)
                    return False, self.ban_seconds
                return False, self.window
            lst.append((now, cost))
            self.hits[ip] = lst
            if now - self.last_clean > 30 or len(self.hits) > self.max_tracked:
                self._clean(now)
            return True, 0

    def _clean(self, now):
        self.last_clean = now
        for k in [k for k, v in self.hits.items() if not v or now - v[-1][0] > self.window]:
            self.hits.pop(k, None)
        for k in [k for k, v in self.banned.items() if v < now]:
            self.banned.pop(k, None)
        for k in [k for k, v in self.strikes.items() if now - v[1] > 600]:
            self.strikes.pop(k, None)
        if len(self.hits) > self.max_tracked:
            for k in list(self.hits)[: len(self.hits) - self.max_tracked // 2]:
                self.hits.pop(k, None)


CHEAP = (".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico", ".woff2", ".webmanifest")


def cost_of(path):
    return 0.25 if path.lower().endswith(CHEAP) else 1.0
