"""Помощник: исправляет вопрос, ищет сведения в интернете и собирает ответ.

Работает без ключей и платных сервисов: поиск по нескольким сайтам (без Википедии) плюс справочник сайта.
Если задан адрес внешней языковой модели (любой сервис с интерфейсом chat/completions, в том числе
бесплатный ключ Google), ответ пишет она по найденным сведениям; при сбое остаётся обычный ответ.
Только стандартная библиотека Python.
"""
import difflib
import json
import math
import re
import threading
import time
import urllib.parse
import urllib.request

WIKI_API = "https://ru.wikipedia.org/w/api.php?"
WIKI_PAGE = "https://ru.wikipedia.org/wiki/"

LATIN = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`QWERTYUIOP{}ASDFGHJKL:\"ZXCVBNM<>~"
CYR = "йцукенгшщзхъфывапролджэячсмитьбюёЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮЁ"
LAYOUT = {ord(a): b for a, b in zip(LATIN, CYR)}

WORDS = """собака собаки собаку собаке собакой собак пес пёс щенок щенка щенку щенки щенков кошка кошки кошку кошке кошкой кот кота коту котом котенок котёнок котенка котята котят
питомец питомца питомцу питомцем питомцы порода породы породе породу пород
кормить кормление корм корма кормом кормлю питание питаться чем сколько часто нужно можно нельзя
шерсть шерсти шерстью расчесывать расчёсывать линька линяет купать купание мыть мытье мытьё
когти когтей стричь стрижка стрижку зубы зубов чистить чистка уши ушей глаза глаз
прививка прививки прививок вакцинация бешенство глисты глистов блохи блох клещи клещей паразиты
болезнь болезни болеет лечение лечить ветеринар температура рвота понос аппетит
гулять прогулка прогулки прогулок дрессировка дрессировать приучить лоток туалет
характер поведение воспитание играть игры игрушки сон спать
стерилизация кастрация беременность роды старость возраст вес вес
аллергия витамины корм сухой влажный натуральный вода миска""".split()

STOP = set("""почему зачем делать делает делают нужно надо стоит лучше ли и в во не что он она оно они на я мы вы ты с со как а то все всё но да ты же бы по только ее её мне было вот от меня еще ещё нет о из ему теперь когда даже ну вдруг ли если уже или ни быть был него до вас нибудь опять уж вам ведь там потом себя ничего ей может они тут где есть надо ней для мы тебя их чем была сам чтоб без будто чего раз тоже себе под будет ж тогда кто этот того потому этого какой совсем ним здесь этом один почти мой тем чтобы нее сейчас были куда зачем всех никогда можно при наконец два об другой хоть после над больше тот через эти нас про всего них какая много разве три эту моя впрочем хорошо свою этой перед иногда лучше чуть том нельзя такой им более всегда конечно всю между""".split())

ENDINGS = sorted("""ами ями ого его ому ему ыми ими ией ией ая яя ое ее ые ие ый ий ой ей ом ем ах ях ов ев ам ям ою ею ую юю ть ет ут ют ит ат ят ся ить ать ять еть ите ете ует уют ают яют ает яет ишь ешь а я ы и о е у ю ь""".split(), key=len, reverse=True)


ENDSET = set(ENDINGS) | {""}
GENERIC_STEMS = {"собак", "кошк", "кот", "пес", "щен", "питомц", "порода", "котен", "кошечк", "котят", "скольк", "част", "мою", "мой", "наш", "нужн", "можн"}
SYN = {"куп": ["мыт", "шампун"], "мурлыч": ["мурлык"], "корм": ["еда", "питани", "рацион"], "стрич": ["стрижк"], "гуля": ["прогулк", "выгул"], "прогулк": ["гуля", "выгул"],
       "болеет": ["болезн", "ветеринар"], "прививк": ["вакцин"], "вакцин": ["прививк"], "блох": ["паразит"], "клещ": ["паразит"], "глист": ["паразит"],
       "лоток": ["туалет"], "туалет": ["лоток"], "дрессир": ["приуч", "воспитан"], "приуч": ["дрессир"], "грыз": ["кус"], "царап": ["когтеточк"],
       "вес": ["ожирен", "порци"], "толст": ["ожирен", "вес"], "худ": ["вес"], "жар": ["перегрев"], "мороз": ["холод"], "рвот": ["рвет", "понос"], "понос": ["рвот"],
       "стерилизац": ["кастрац"], "кастрац": ["стерилизац"], "линь": ["линяет", "шерст"], "шерст": ["расчес"], "зуб": ["чистк"], "ухо": ["уш"], "глаз": ["глаз"]}


def stem(w):
    w = w.lower().replace("ё", "е")
    for e in ENDINGS:
        if w.endswith(e) and len(w) - len(e) >= 3:
            return w[:-len(e)]
    return w


def tokens(text):
    return [stem(t) for t in re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", text) if t.lower() not in STOP and len(t) > 1]


def fix_layout(text):
    """Если вопрос набран латиницей на русской раскладке, переводит его в кириллицу."""
    letters = re.findall(r"[A-Za-zА-Яа-яЁё]", text)
    if not letters:
        return text
    lat = sum(1 for c in letters if c.isascii())
    if lat / len(letters) < 0.8:
        return text
    fixed = text.translate(LAYOUT)
    hits = sum(1 for t in re.findall(r"[а-яё]+", fixed.lower()) if t in WORDS or difflib.get_close_matches(t, WORDS, 1, 0.85))
    return fixed if hits else text


def correct(text, extra_vocab=()):
    """Исправляет раскладку, опечатки и оформление. Возвращает исправленную строку."""
    t = " ".join(str(text).split())
    t = re.sub(r"([!?.,])\1+", r"\1", t)
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    t = fix_layout(t)
    vocab = set(WORDS) | {w.lower() for w in extra_vocab}
    vlist = sorted(vocab)

    def fix(m):
        w = m.group(0)
        lw = w.lower()
        if len(lw) < 4 or lw in vocab or lw in STOP or not re.fullmatch(r"[а-яё]+", lw):
            return w
        near = difflib.get_close_matches(lw, vlist, 1, 0.82)
        if near:
            pre = len(__import__("os").path.commonprefix([lw, near[0]]))
            if pre >= 4 and lw[pre:] in ENDSET and near[0][pre:] in ENDSET:
                return w  # другая форма того же слова, а не опечатка
        if near and abs(len(near[0]) - len(lw)) <= 2:
            return near[0].capitalize() if w[0].isupper() else near[0]
        return w
    t = re.sub(r"[A-Za-zА-Яа-яЁё]+", fix, t)
    if t:
        t = t[0].upper() + t[1:]
        if t[-1] not in ".!?" and re.match(r"(?i)(как|что|чем|чего|кто|где|когда|почему|зачем|сколько|можно|нужно|надо|какой|какая|какие|стоит|должен|должна|можете|подскажите)", t):
            t += "?"
    return t


# ---------------------------------------------------------------- интернет

def wiki_fetch(url):
    """Единственный разрешённый источник в интернете: русская Википедия."""
    if not url.startswith(WIKI_API):
        raise ValueError("адрес не разрешён")
    req = urllib.request.Request(url, headers={"User-Agent": "AnstarHelper/1.0 (pet care assistant)"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read(3_000_000).decode("utf-8", "replace"))


def wiki_search(fetch, query, limit=4):
    d = fetch(WIKI_API + urllib.parse.urlencode({"action": "query", "format": "json", "list": "search", "srsearch": query, "srlimit": limit, "srinfo": "suggestion", "srprop": ""}))
    q = (d or {}).get("query") or {}
    titles = [x["title"] for x in q.get("search", []) if x.get("title")]
    sug = ((q.get("searchinfo") or {}).get("suggestion")) or ""
    return titles, sug


def wiki_text(fetch, title):
    d = fetch(WIKI_API + urllib.parse.urlencode({"action": "query", "format": "json", "prop": "extracts", "explaintext": 1, "exchars": 9000, "titles": title, "redirects": 1}))
    for pg in (((d or {}).get("query") or {}).get("pages") or {}).values():
        if pg.get("extract"):
            return str(pg.get("title") or title), str(pg["extract"])
    return title, ""


def sentences(text, title):
    """Делит статью на предложения; запоминает заголовок раздела, в котором стоит предложение."""
    out, head = [], ""
    for block in text.split("\n"):
        block = block.strip()
        if not block:
            continue
        m = re.fullmatch(r"=+\s*(.+?)\s*=+", block)
        if m:
            head = m.group(1)
            continue
        for s in re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z0-9«\"])", block):
            if 25 <= len(s) <= 420:
                out.append({"t": s, "h": head, "src": title})
    return out


def expand(qtok):
    out = list(qtok)
    for t in qtok:
        for k, v in SYN.items():
            if t.startswith(k) or k.startswith(t) and len(t) >= 4:
                out += v
    return list(dict.fromkeys(out))


def rank(sents, qtokens, topic_tokens=()):
    """BM25 по предложениям; совпадение с заголовком раздела даёт добавку."""
    if not sents or not qtokens:
        return []
    docs = [tokens(s["t"]) for s in sents]
    n = len(docs)
    avg = sum(len(d) for d in docs) / n or 1
    df = {}
    for d in docs:
        for w in set(d):
            df[w] = df.get(w, 0) + 1
    idf = {q: math.log(1 + (n - df.get(q, 0) + 0.5) / (df.get(q, 0) + 0.5)) for q in set(qtokens)}
    has_specific = any(q not in GENERIC_STEMS and not any(q.startswith(g) for g in GENERIC_STEMS) for q in qtokens)
    scored = []
    for s, d in zip(sents, docs):
        sc, ln, specific = 0.0, len(d) or 1, False
        hs, ts = set(tokens(s["h"])), set(tokens(s["src"]))
        for q in set(qtokens):
            tf = d.count(q)
            gen = q in GENERIC_STEMS or any(q.startswith(g) for g in GENERIC_STEMS)
            if tf:
                sc += idf[q] * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * ln / avg))
                specific = specific or not gen
            if q in hs:
                sc += 1.2 * idf[q]
                specific = specific or not gen
            if q in ts:
                sc += 1.6 * idf[q]
                specific = specific or not gen
        if sc > 0 and (specific or not has_specific):
            scored.append((sc, s))
    scored.sort(key=lambda x: -x[0])
    return scored



# ---------------------------------------------------------------- поиск по сайтам интернета (без Википедии)
# Помощник берёт сведения с нескольких разных сайтов: результаты двух поисковиков, затем тексты страниц.
# Википедия и её зеркала не используются. Адреса проверяются: во внутреннюю сеть обращаться нельзя.

import html as _html
import http.client
import ipaddress
import socket
from html.parser import HTMLParser

BLOCK_HOSTS = ("wiki", "wikipedia", "wikimedia", "wikiwand", "ruwiki", "google.", "yandex.", "bing.", "duckduckgo.", "facebook.", "instagram.", "vk.com",
               "t.me", "youtube.", "youtu.be", "tiktok.", "pinterest.", "twitter.", "x.com", "ok.ru", "dzen.", "avito.", "ozon.", "wildberries.")
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0 AnstarHelper/2.0"


def host_ok(host):
    h = (host or "").lower().strip(".")
    if not h or "." not in h or any(b in h for b in BLOCK_HOSTS):
        return False
    try:
        ipaddress.ip_address(h)
        return False
    except ValueError:
        return True


def safe_url(url):
    """True, если по адресу можно ходить: http(s), обычный порт, не локальная сеть."""
    try:
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or (u.port not in (None, 80, 443)):
            return False
        try:
            ips = [ipaddress.ip_address(u.hostname)]
        except ValueError:
            ips = [ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(u.hostname, u.port or 443, proto=socket.IPPROTO_TCP)]
        return bool(ips) and all(i.is_global for i in ips)
    except Exception:
        return False


class _Hop(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not safe_url(newurl):
            raise urllib.error.URLError("переход на запрещённый адрес")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def web_get(url, limit=500_000, timeout=7):
    """Скачивает страницу как текст. Только http/https, только публичные адреса, только html и текст."""
    if not safe_url(url):
        raise ValueError("адрес не разрешён")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,text/plain;q=0.9", "Accept-Language": "ru,en;q=0.5"})
    op = urllib.request.build_opener(_Hop)
    with op.open(req, timeout=timeout) as r:
        ct = (r.headers.get("Content-Type") or "").lower()
        if ct and not ("html" in ct or "text/plain" in ct or "xml" in ct):
            raise ValueError("не страница")
        raw = r.read(limit)
        enc = "utf-8"
        m = re.search(r"charset=([\w\-]+)", ct)
        if m:
            enc = m.group(1)
        else:
            m = re.search(rb"<meta[^>]+charset=[\"']?([\w\-]+)", raw[:3000], re.I)
            if m:
                enc = m.group(1).decode("ascii", "ignore")
    try:
        return raw.decode(enc, "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")


def _real_url(href):
    href = _html.unescape(href or "")
    if href.startswith("//"):
        href = "https:" + href
    m = re.search(r"[?&]uddg=([^&]+)", href)
    if m:
        href = urllib.parse.unquote(m.group(1))
    if href.startswith("https://www.bing.com/ck/a"):
        m = re.search(r"[?&]u=a1([^&]+)", href)
        if m:
            try:
                import base64
                b = m.group(1)
                href = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)).decode()
            except Exception:
                return ""
    return href if href.startswith(("http://", "https://")) else ""


def _strip(t):
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", t or "")).split())


def parse_ddg(page):
    out = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)', page, re.S):
        snip = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', m.group(3), re.S)
        out.append({"url": _real_url(m.group(1)), "title": _strip(m.group(2)), "snippet": _strip(snip.group(1)) if snip else ""})
    return [x for x in out if x["url"]]


def parse_bing(page):
    out = []
    for m in re.finditer(r'<li class="b_algo"[^>]*>(.*?)</li>', page, re.S):
        a = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', m.group(1), re.S)
        if not a:
            continue
        p = re.search(r"<p[^>]*>(.*?)</p>", m.group(1), re.S)
        out.append({"url": _real_url(a.group(1)), "title": _strip(a.group(2)), "snippet": _strip(p.group(1)) if p else ""})
    return [x for x in out if x["url"]]


def web_search(query, get=web_get, searx=""):
    """Результаты нескольких поисковиков, перемешанные по очереди, один сайт не чаще раза. Возвращает [{url,title,snippet}]."""
    q = urllib.parse.quote_plus(query)
    lists = []
    if searx:
        try:
            d = json.loads(get(searx.rstrip("/") + "/search?format=json&language=ru&q=" + q))
            lists.append([{"url": x.get("url", ""), "title": x.get("title", ""), "snippet": x.get("content", "")} for x in d.get("results", [])])
        except Exception:
            pass
    for url, parse in (("https://html.duckduckgo.com/html/?kl=ru-ru&q=" + q, parse_ddg), ("https://www.bing.com/search?setlang=ru&cc=ru&q=" + q, parse_bing)):
        try:
            lists.append(parse(get(url)))
        except Exception:
            continue
    out, seen = [], set()
    for i in range(max([len(x) for x in lists] or [0])):
        for lst in lists:
            if i < len(lst):
                x = lst[i]
                host = (urllib.parse.urlsplit(x["url"]).hostname or "").lower()
                host = host[4:] if host.startswith("www.") else host
                if host_ok(host) and host not in seen:
                    seen.add(host)
                    out.append(x)
    return out


class _Text(HTMLParser):
    SKIP = {"script", "style", "nav", "footer", "header", "aside", "form", "noscript", "svg", "iframe", "button", "select"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.buf, self.skip, self.mode, self.title, self._t = [], [], 0, "", "", False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self._t = True
        elif tag in ("p", "li", "h1", "h2", "h3", "h4", "td", "dd", "blockquote", "div", "br") and not self.skip:
            self.flush()
            self.mode = {"h1": "h", "h2": "h", "h3": "h", "h4": "h"}.get(tag, "")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self._t = False
        elif tag in ("p", "li", "h1", "h2", "h3", "h4", "td", "dd", "blockquote", "div") and not self.skip:
            self.flush()

    def handle_data(self, data):
        if self._t:
            self.title += data
        elif not self.skip:
            self.buf.append(data)

    def flush(self):
        t = " ".join("".join(self.buf).split())
        self.buf = []
        if t:
            self.out.append(("== %s ==" % t[:80]) if self.mode == "h" and len(t) < 90 else t)
        self.mode = ""


def page_text(html_text):
    """Из страницы берёт заголовок и основной текст (абзацы и списки) в виде, который понимает sentences()."""
    p = _Text()
    try:
        p.feed(html_text[:600_000])
        p.flush()
    except Exception:
        pass
    keep = [t for t in p.out if t.startswith("== ") or len(t) >= 40]
    return " ".join(p.title.split())[:120], "\n".join(keep)[:20000]


def web_passages(query, get=web_get, n=3, searx=""):
    """Ищет в интернете и забирает тексты с нескольких разных сайтов. Возвращает [{title,url,text}]."""
    hits = web_search(query, get, searx)[:7]
    out = []
    for x in hits:
        if len(out) >= n:
            break
        try:
            title, text = page_text(get(x["url"]))
        except Exception:
            text, title = "", ""
        if len(text) < 200 and x.get("snippet"):
            text = text + "\n" + x["snippet"] if text else x["snippet"]
        if len(text) >= 80:
            host = urllib.parse.urlsplit(x["url"]).hostname or ""
            out.append({"title": (x.get("title") or title or host)[:90], "url": x["url"], "text": text})
    return out


# ---------------------------------------------------------------- породы и питомцы

GENERIC = ("японск", "русск", "британск", "шотландск", "немецк", "американск", "английск", "французск", "сибирск", "восточн", "западн", "швейцарск", "бельгийск", "итальянск", "австралийск", "порода")


def find_breed(qtok, breeds):
    """breeds: список (вид, название). Подходит порода, у которой в вопросе есть все слова
    или хотя бы одно отличительное слово (например «корги» для «Вельш-корги»)."""
    best = None
    qs = [q for q in qtok if len(q) >= 3]
    for sp, name in breeds:
        bt = tokens(name)
        hit = [b for b in bt if any(q == b or q.startswith(b) or b.startswith(q) for q in qs)]
        if not hit:
            continue
        key = [b for b in hit if len(b) >= 4 and not b.startswith(GENERIC)]
        if len(hit) == len(bt) or key:
            score = (len(hit) / len(bt), len(hit))
            if best is None or score > best[0]:
                best = (score, sp, name)
    return (best[1], best[2]) if best else (None, None)


def find_species(qtok):
    for t in qtok:
        if t.startswith(("собак", "пес", "щен", "пёс")):
            return "dog"
        if t.startswith(("кошк", "кот", "котен", "котят", "кошечк")):
            return "cat"
    return None


def pick_pet(qtok, raw, pets):
    low = raw.lower()
    for p in pets or []:
        if p.get("name") and p["name"].lower() in low:
            return p
    if pets and re.search(r"\b(мой|моя|мою|моего|моей|мне|у меня|наш|наша|питомц)", low):
        return pets[0]
    return None


# Бесплатные сервисы без ключа и без карты; работают, пока их владельцы не закроют доступ.
# Каждый вызов защищён: отдельный интервал между запросами и пауза после сбоя.
FREE = [
    {"name": "pollinations", "url": "https://text.pollinations.ai/openai", "key": "", "models": ["gpt-oss-20b", "openai"], "gap": 15},
    {"name": "llm7", "url": "https://api.llm7.io/v1", "key": "unused", "models": ["default", "fast"], "gap": 2},
]
_state = {}
_lock = threading.Lock()
SYSTEM = ("Ты помощник по уходу за собаками и кошками на русском языке. Отвечай коротко и по делу, простыми словами, без вступлений. "
          "Опирайся на приведённые сведения; если их мало, добавь проверенные общие знания и скажи, если не уверен. "
          "Не ставь диагнозы и не назначай дозы лекарств; при тревожных признаках советуй ветеринара.")


def _call(conf, model, question, passages, context):
    facts = "\n".join("- " + p for p in passages[:8]) or "- нет"
    body = {"model": model, "temperature": 0.3, "max_tokens": 600, "messages": [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "Сведения:\n" + facts + ("\n\nПитомец: " + context if context else "") + "\n\nВопрос: " + question}]}
    headers = {"Content-Type": "application/json"}
    if conf.get("key"):
        headers["Authorization"] = "Bearer " + str(conf["key"])
    req = urllib.request.Request(str(conf["url"]).rstrip("/") + "/chat/completions", data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=conf.get("timeout", 14)) as r:
        d = json.loads(r.read(400_000).decode("utf-8", "replace"))
    text = str(d["choices"][0]["message"]["content"]).strip()
    text = re.sub(r"<[^>]{1,40}>", "", text)
    if len(text) < 2:
        raise ValueError("пустой ответ")
    return text[:1400]


def providers(conf=None, free=False):
    out = []
    if conf and conf.get("url"):
        out.append(dict(conf, name="own", models=[conf.get("model") or "default"], gap=0, timeout=25))
    if free:
        out += FREE
    return out


def generate(question, passages, context="", conf=None, free=False):
    """Пробует сервисы по очереди. Возвращает (текст, имя) или (None, '')."""
    for p in providers(conf, free):
        with _lock:
            st = _state.setdefault(p["name"], {"down": 0, "last": 0})
            now = time.time()
            if st["down"] > now or now - st["last"] < p["gap"]:
                continue
            st["last"] = now
        for m in p["models"]:
            try:
                return _call(p, m, question, passages, context), p["name"]
            except Exception:
                continue
        with _lock:
            _state[p["name"]]["down"] = time.time() + 180
    return None, ""


def _ask(question, breeds=(), pets=(), local=(), fetch=wiki_fetch, llm_conf=None, free=False, web=None):
    """Главная функция. local: список (заголовок, текст) из справочника сайта.
    Возвращает {"q","fixed","answer","sources","context","mode"}."""
    raw = " ".join(str(question).split())[:300]
    if len(raw) < 2:
        raise ValueError("Напишите вопрос")
    vocab = [w for _, n in breeds for w in re.findall(r"[а-яё]+", n.lower())]
    fixed = correct(raw, vocab)
    qtok = tokens(fixed)
    sp_b, breed = find_breed(qtok, breeds)
    species = sp_b or find_species(qtok)
    pet = None if breed else pick_pet(qtok, fixed, pets)
    context = ""
    if pet:
        breed, species = pet.get("breed") or "", pet.get("species") or species
        context = "%s (%s)" % (pet.get("name") or "питомец", breed or {"dog": "собака", "cat": "кошка"}.get(species, "питомец"))
    elif breed:
        context = breed
    # вопрос совпал с названием статьи справочника (без привязки к породе): отвечаем статьёй целиком
    try:
        import kb as _kb
        local = list(local) + list(_kb.KB)
    except Exception:
        local = list(local)
    for item in local:
        tag0 = item[2] if len(item) > 2 else ""
        if tag0 and not tag0.startswith("sp:"):
            continue
        if tag0.startswith("sp:") and species and tag0[3:] != species:
            continue
        tt = set(tokens(item[0]))
        if tt and qtok and set(qtok) <= tt and len(set(qtok)) >= max(1, len(tt) - 1):
            lines = [x.strip() for x in item[1].split("\n") if x.strip()]
            return {"q": raw, "fixed": fixed if fixed != raw else "", "answer": " ".join(lines)[:1100], "sources": [], "context": context, "mode": "search"}
    # запросы к Википедии: сам вопрос и вопрос с породой
    base = " ".join(t for t in re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", fixed) if t.lower() not in STOP)
    queries = [base]
    if breed and breed.lower() not in base.lower():
        queries.insert(0, breed + " " + base)
    elif species and not breed and not any(t.startswith(("собак", "кошк", "кот", "пес")) for t in qtok) and pets:
        queries.append({"dog": "собака ", "cat": "кошка "}[species] + base)
    keys = [t for t in re.findall(r"[A-Za-zА-Яа-яЁё]{4,}", fixed) if t.lower() not in STOP]
    if len(keys) >= 2:
        queries.append(" ".join(keys[:3]))
    if breed and keys:
        queries.append(breed + " " + keys[-1])
    queries = list(dict.fromkeys(q for q in queries if q.strip()))
    titles, sug = [], ""
    web_pages = []
    if web:
        for q in queries[:3]:
            if len(web_pages) >= 3:
                break
            try:
                for pg in web(q + " уход содержание" if len(q.split()) < 3 and (species or breed) else q):
                    if all(pg["url"] != w["url"] for w in web_pages) and len(web_pages) < 4:
                        web_pages.append(pg)
            except Exception:
                continue
    for q in ([] if web else queries):
        if len(titles) >= 3:
            break
        try:
            ts, sg = wiki_search(fetch, q)
        except Exception:
            continue
        sug = sug or sg
        for t in ts:
            if t not in titles:
                titles.append(t)
    if not titles and sug and not web:
        try:
            titles, _ = wiki_search(fetch, sug)
            fixed = correct(sug, vocab)
            qtok = tokens(fixed)
        except Exception:
            pass
    sents, sources = [], []
    for item in local:
        ttl, txt = item[0], item[1]
        tag = item[2] if len(item) > 2 else ""
        if tag.startswith("sp:"):
            if species and tag[3:] != species:
                continue
        elif tag and breed and tag.lower() not in breed.lower():
            continue  # сведения про одну породу не подмешиваем в ответ про другую
        sents += sentences(txt if "\n" in txt else txt + "\n", ttl) or [{"t": txt[:400], "h": "", "src": ttl}]
    for pg in web_pages:
        ss = sentences(pg["text"], pg["title"])
        if ss:
            sents += ss
            sources.append({"title": pg["title"], "url": pg["url"]})
    for t in ([] if web else titles[:3]):
        try:
            title, text = wiki_text(fetch, t)
        except Exception:
            continue
        if text:
            ss = sentences(text, title)
            sents += ss
            sources.append({"title": title, "url": WIKI_PAGE + urllib.parse.quote(title.replace(" ", "_"))})
    scored = rank(sents, expand(qtok))
    # название породы встречается везде и ответа не несёт: слабо учитываем его в отборе
    picked = []
    if scored:
        # ответ берём из одной статьи, лучшей по сумме оценок: так он связный и не мешает разные темы
        total = {}
        for sc, s2 in scored[:12]:
            total[s2["src"]] = total.get(s2["src"], 0) + sc
        best = max(total, key=total.get) if total else None
        top = scored[0][0]
        if top < 1.5:
            scored = []
            top = 0
        for sc, s2 in scored:
            if s2["src"] == best and sc >= top * 0.3 and len(picked) < 5:
                picked.append(s2)
    order = {id(s): i for i, s in enumerate(sents)}
    picked.sort(key=lambda s: order[id(s)])
    passages = [s["t"] for s in picked]
    answer, mode = " ".join(passages)[:1100], "search"
    used = {s["src"] for s in picked}
    srcs = [x for x in sources if x["title"] in used] or sources[:1]
    extra = [s2["t"] for _, s2 in scored[5:9]]
    gen, who = generate(fixed, passages + extra, context, llm_conf, free)
    if gen:
        answer, mode = gen, "model"
        srcs = srcs if passages else []
    elif not answer:
        answer = "Точного ответа не нашлось. Попробуйте задать вопрос иначе, назвать породу или возраст питомца."
        srcs = []
    return {"q": raw, "fixed": fixed if fixed != raw else "", "answer": answer, "sources": srcs[:3], "context": context, "mode": mode}


# ---------------------------------------------------------------- действия: кнопки в ответе
# Кнопки берутся только из таблицы, которую передаёт сайт. Модель их не придумывает и не может ничего оплатить:
# допустимы переход по внутренней ссылке и настройка оформления на этом устройстве.
ACTION_TYPES = ("go", "theme", "skin", "tab")
_URL = re.compile(r"(https?://\S+|www\.\S+|\[[^\]]*\]\([^)]*\))", re.I)


def clean_action(a):
    if not isinstance(a, dict):
        return None
    t, arg, label = str(a.get("type", "")), str(a.get("arg", "")), str(a.get("label", ""))[:40]
    if t not in ACTION_TYPES or not label:
        return None
    if t == "go" and not re.fullmatch(r"(#/|/)[A-Za-z0-9_\-/?=&.]{0,80}", arg):
        return None
    if t == "theme" and arg not in ("light", "dark", "auto"):
        return None
    if t == "skin" and not re.fullmatch(r"[a-z]{0,20}", arg):
        return None
    if t == "tab" and not re.fullmatch(r"[a-z]{1,20}", arg):
        return None
    return {"type": t, "arg": arg, "label": label}


def match_intents(fixed, intents):
    """Возвращает (лучшая цель, кнопки). intents: [{"any": [основы слов], "need": [...], "text": "...", "actions": [...]}]"""
    toks = tokens(fixed)
    low = fixed.lower()
    best, best_sc, acts = None, 0, []

    def hit(w):
        return any(t.startswith(w) for t in toks) or (" " in w and w in low)

    for it in intents or ():
        need = it.get("need") or []
        if need and not all(hit(w) for w in need):
            continue
        sc = sum(1 for w in it.get("any", []) if hit(w)) + len(need)
        if sc and sc > best_sc:
            best, best_sc = it, sc
    if best:
        for a in best.get("actions", []):
            c = clean_action(a)
            if c:
                acts.append(c)
    return best, acts[:4]


def ask(question, breeds=(), pets=(), local=(), fetch=wiki_fetch, llm_conf=None, free=False, intents=(), web=None):
    raw = " ".join(str(question).split())[:300]
    if len(raw) < 2:
        raise ValueError("Напишите вопрос")
    if intents:
        fixed = correct(raw, [])
        it, acts = match_intents(fixed, intents)
        if it and it.get("text") and not it.get("also"):
            return {"q": raw, "fixed": fixed if fixed != raw else "", "answer": str(it["text"])[:900], "sources": [], "context": "", "mode": "action", "actions": acts}
    res = _ask(question, breeds, pets, local, fetch, llm_conf, free, web)
    if res.get("mode") == "model":
        res["answer"] = _URL.sub("", res["answer"]).strip()
    res["actions"] = []
    if intents:
        it, acts = match_intents(res.get("fixed") or res["q"], intents)
        res["actions"] = acts
    return res
