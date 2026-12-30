"""Редакционный конвейер: RSS -> чистка -> белый список рубрик -> стоп-слова -> отбор.

Никакой LLM-переписки: только детерминированные правила и шаблоны.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

from .config import DIGEST_SIZE, MAX_ARTICLE_AGE_SEC

# ---------------------------------------------------------------------------
# Rubrics
# ---------------------------------------------------------------------------

# id -> (label, url slugs)
RUBRICS: dict[str, dict] = {
    "economics": {"label": "Деньги", "slugs": ("economics", "money", "dengi", "finance")},
    "technology": {"label": "Техника", "slugs": ("technology", "technologies", "tech", "tehnika")},
    "drive": {"label": "Драйв", "slugs": ("drive", "auto", "avto")},
    "sport": {"label": "Спорт", "slugs": ("sport", "sports")},
    "turizm": {"label": "Туризм", "slugs": ("turizm", "tourism", "travel")},
    "dacha": {"label": "Дача", "slugs": ("dacha", "dachie")},
    "weekend": {"label": "Уик-энд", "slugs": ("weekend", "week-end", "vyhodnye")},
    "lifestyle": {"label": "Лайфстайл", "slugs": ("lifestyle", "life-style")},
    "life": {"label": "Жизнь", "slugs": ("life", "zhizn")},
}

# Explicitly banned rubrics (everything outside the whitelist is banned too).
BLACKLIST_LABELS = {
    "здоровье",
    "звезды подскажут",
    "астрология",
    "власть",
    "политика",
    "происшествия",
    "криминал",
    "афиша",
}


def _norm_label(value: str) -> str:
    s = (value or "").strip().lower().replace("ё", "е")
    s = re.sub(r"\s+", " ", s)
    return s


_CATEGORY_TO_RUBRIC: dict[str, str] = {}
for _rid, _meta in RUBRICS.items():
    _CATEGORY_TO_RUBRIC[_norm_label(_meta["label"])] = _rid
# Additional spellings that may appear in category tags.
_CATEGORY_TO_RUBRIC.update(
    {
        "уик энд": "weekend",
        "уикенд": "weekend",
        "лайфстайл": "lifestyle",
        "лайф-стайл": "lifestyle",
        "технологии": "technology",
        "авто": "drive",
        "автомобили": "drive",
        "туризм": "turizm",
        "дача": "dacha",
        "деньги": "economics",
    }
)
_SLUG_TO_RUBRIC: dict[str, str] = {}
for _rid, _meta in RUBRICS.items():
    for _slug in _meta["slugs"]:
        _SLUG_TO_RUBRIC[_slug] = _rid


def rubric_label(rubric_id: str) -> str:
    return RUBRICS.get(rubric_id, {}).get("label", "")


def rubric_from_category(category: str) -> str | None:
    return _CATEGORY_TO_RUBRIC.get(_norm_label(category))


BANNED_URL_SLUGS = {
    "health",
    "zdorove",
    "zdorovye",
    "zdorovie",
    "astrology",
    "astrologiya",
    "zvezdy",
    "zodiak",
    "politics",
    "politika",
    "vlast",
    "incidents",
    "incident",
    "proisshestviya",
    "proisshestvia",
    "criminal",
    "kriminal",
    "afisha",
    "afisha-events",
}


def _url_slug(link: str) -> str:
    try:
        parts = urlsplit(link)
    except ValueError:
        return ""
    segs = [s.lower() for s in parts.path.split("/") if s]
    if len(segs) >= 2 and segs[0] == "articles":
        return segs[1]
    return ""


def rubric_from_url(link: str) -> str | None:
    slug = _url_slug(link)
    if not slug or slug in BANNED_URL_SLUGS:
        return None
    return _SLUG_TO_RUBRIC.get(slug)


# ---------------------------------------------------------------------------
# Stop words (conservative editorial safety filter)
# ---------------------------------------------------------------------------

# Stems are matched at the start of a Russian word: «погиб» blocks «погиб,
# погибла, погибшего», but not «шумер». Add explicit lookarounds for short
# ambiguous words.
STOP_PATTERNS: list[str] = [
    # Death, funerals, tragedies, emergencies, crime.
    r"погиб", r"умер", r"умерш", r"скончал", r"смерт", r"трагед", r"прощан",
    r"похорон", r"покойн", r"некролог", r"памятник", r"могил", r"убийств", r"убит",
    r"убийц", r"самоуби", r"покончил", r"утоп", r"пропал без вести", r"розыск",
    r"дтп", r"авари", r"катастроф", r"крушен", r"пожар", r"взрыв", r"теракт",
    r"нападен", r"изби", r"мошенн", r"ограбл", r"краж", r"задержан", r"арестован",
    r"приговор", r"уголовн", r"судебн", r"следственн", r"прокуратур", r"генпрокурат",
    r"милици", r"полици", r"тюрьм", r"заключен", r"чрезвычайн",
    r"чп(?![а-я])", r"суд(?:а|у|ом|е|ы|ов|ам|ами|ах)?(?![а-я])",
    r"иск(?:а|у|ом|е|и|ов)?(?![а-я])",
    # Health and medicine (even outside the «Здоровье» rubric).
    r"здоров", r"болезн", r"заболе", r"симптом", r"диагноз", r"лечен", r"лекарств",
    r"препарат", r"оземпик", r"похудел", r"похуден", r"ожирен", r"диет", r"витамин",
    r"врач", r"медик", r"больниц", r"поликлиник", r"реанимац", r"травм", r"онколог",
    r"вакцин", r"прививк", r"психиатр", r"депресс", r"аллерг", r"бессонниц", r"грипп",
    r"ковид", r"пандеми", r"вирус", r"инсульт", r"инфаркт", r"диабет", r"рак(?![а-я])",
    # Politics, state, war.
    r"лукашен", r"президент", r"правительств", r"парламент", r"депутат", r"сенатор",
    r"минюст", r"госдум", r"совет республик", r"совет министр", r"оппозиц", r"протест",
    r"митинг", r"выборы", r"выборов", r"выборах", r"выборам", r"выборами",
    r"голосован", r"референдум", r"санкц", r"эмбарго", r"войн", r"военн", r"вооруж",
    r"арми", r"мобилиз", r"переговор", r"саммит", r"дипломат", r"посол", r"госсекретар",
    r"белый дом", r"кремл", r"нато", r"евросоюз", r"минобороны", r"госграниц",
    r"погран", r"мчс", r"конфликт",
    # Advertising, partnerships, promo.
    r"реклам", r"партнер", r"промокод", r"спецпроект", r"спонсор", r"купон",
    r"по заказу", r"на правах рекламы", r"розыгрыш приз",
    # Astrology and esoterics.
    r"гороскоп", r"астролог", r"зодиак", r"знаки зодиака", r"звезды подскажут",
    r"лунн(?:ый|ая|ое|ые|ого|ой) календар", r"ведьм", r"экстрасенс", r"нумеролог",
    r"таро", r"народный календарь",
    # Gambling, drugs, alcohol, tobacco, sex.
    r"наркот", r"наркоман", r"алкогол", r"спиртн", r"курен", r"вейп", r"сигарет",
    r"похмел", r"секс", r"порн", r"проституц", r"казино", r"букмекер", r"азартн",
    r"ставки на спорт", r"табак",
    # Tabloid gossip.
    r"голливуд", r"знаменитост", r"селебрити", r"папарацци", r"таблоид", r"инсайдер",
]

_STOP_RE = re.compile(r"(?<![а-яa-z])(?:" + "|".join(STOP_PATTERNS) + r")")


def _stop_text(text: str) -> str:
    return (text or "").lower().replace("ё", "е")


def find_stop_word(title: str, lead: str = "") -> str | None:
    """Возвращает найденный стоп-фрагмент или None."""
    m = _STOP_RE.search(_stop_text(title + " " + lead))
    return m.group(0) if m else None


# ---------------------------------------------------------------------------
# Article model and text helpers
# ---------------------------------------------------------------------------


@dataclass
class Article:
    guid: str
    title: str
    link: str
    lead: str
    category: str
    rubric: str | None
    published_at: int
    source: str = "rss"
    sentences: list[str] = field(default_factory=list)

    @property
    def rubric_label(self) -> str:
        return rubric_label(self.rubric or "")


def clean_text(raw: str | None) -> str:
    """HTML -> plain text, двойное раскрытие сущностей, чистка пробелов."""
    if not raw:
        return ""
    s = str(raw)
    for _ in range(3):
        if "&" not in s:
            break
        s = html.unescape(s)
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    s = re.sub(r"(?s)<!--.*?-->", " ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.replace("\u00a0", " ").replace("\u2009", " ").replace("\u202f", " ").replace("\u200b", "")
    s = s.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def canonical_link(url: str | None) -> str:
    """Каноническая ссылка на материал tochka.by или пустая строка."""
    if not url:
        return ""
    raw = clean_text(url)
    if not raw:
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    elif raw.startswith("/"):
        raw = "https://tochka.by" + raw
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https"):
        return ""
    host = parts.netloc.lower().split("@")[-1].split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    if host != "tochka.by":
        return ""
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if not path.endswith("/"):
        path = path + "/"
    return urlunsplit(("https", "tochka.by", path, "", ""))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _child_text(item: ET.Element, name: str) -> str:
    for child in item:
        if _local(child.tag) == name:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _child_texts(item: ET.Element, name: str) -> list[str]:
    out = []
    for child in item:
        if _local(child.tag) == name:
            text = "".join(child.itertext()).strip()
            if text:
                out.append(text)
    return out


def parse_pub_date(raw: str) -> int:
    if not raw:
        return 0
    text = raw.strip()
    try:
        dt = parsedate_to_datetime(text)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
    except (TypeError, ValueError, IndexError, OverflowError):
        pass
    # ISO-8601 fallback.
    try:
        iso = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return 0


def complete_sentences(text: str) -> list[str]:
    """Возвращает только законченные предложения.

    Если RSS-анонс обрезан на середине фразы (нет знака конца в конце текста),
    хвост отбрасывается, чтобы диктор не обрывал мысль.
    """
    s = (text or "").strip()
    if not s:
        return []
    if not re.search(r"[.!?…][»\"'“”)\]]*$", s):
        # Обрезанный хвост: оставляем только часть до последнего знака конца предложения.
        matches = list(re.finditer(r"[.!?…]", s))
        if not matches:
            return []
        cut_end = matches[-1].end()
        while cut_end < len(s) and s[cut_end] in "»\"'“”)]":
            cut_end += 1
        s = s[:cut_end].strip()
        if not s:
            return []
    return split_sentences(s)


def split_sentences(text: str) -> list[str]:
    """Режет текст на предложения, не разрывая «кавычки» и скобки."""
    s = re.sub(r"\s+", " ", (text or "").strip())
    if not s:
        return []
    out: list[str] = []
    start = 0
    i = 0
    n = len(s)
    angle = 0
    paren = 0
    while i < n:
        ch = s[i]
        if ch == "«":
            angle += 1
        elif ch == "»":
            angle = max(0, angle - 1)
        elif ch == "(":
            paren += 1
        elif ch == ")":
            paren = max(0, paren - 1)
        if ch in ".!?…" and angle == 0 and paren == 0:
            j = i + 1
            while j < n and s[j] in ".!?…":
                j += 1
            while j < n and s[j] in "»\"'“”)]":
                j += 1
            k = j
            while k < n and s[k].isspace():
                k += 1
            if k > j and k < n and (s[k].isupper() or s[k].isdigit() or s[k] in "«\"'“„("):
                out.append(s[start:k].strip())
                start = k
                i = k
                continue
            i = j
            continue
        i += 1
    tail = s[start:].strip()
    if tail:
        out.append(tail)
    return out


def _make_article(
    *,
    title: str,
    link: str,
    description: str,
    categories: list[str],
    pub_date: int,
    raw_guid: str = "",
    source: str = "rss",
) -> Article | None:
    clean_link = canonical_link(link)
    clean_title = clean_text(title)
    if not clean_title or not clean_link:
        return None
    lead = clean_text(description)
    raw_guid = (raw_guid or "").strip()
    guid = clean_link or raw_guid
    if raw_guid and not raw_guid.lower().startswith(("http://", "https://")):
        # Нестандартный guid без ссылки использовать не будем — ссылка стабильнее.
        guid = clean_link
    elif raw_guid and not clean_link:
        guid = raw_guid

    norm_cats = [clean_text(c) for c in categories if clean_text(c)]
    rubric: str | None = None
    bad_rubric = False
    for cat in norm_cats:
        n = _norm_label(cat)
        if n in BLACKLIST_LABELS:
            bad_rubric = True
            break
        rid = rubric_from_category(cat)
        if rid and rubric is None:
            rubric = rid
    slug = _url_slug(clean_link)
    if slug in BANNED_URL_SLUGS:
        bad_rubric = True
    if rubric is None and not bad_rubric:
        # Слаг рубрики в URL — запасной источник, только для белого списка.
        rubric = rubric_from_url(clean_link)
    if bad_rubric:
        rubric = None

    return Article(
        guid=guid,
        title=clean_title,
        link=clean_link,
        lead=lead,
        category=norm_cats[0] if norm_cats else "",
        rubric=rubric,
        published_at=int(pub_date or 0),
        source=source,
        sentences=complete_sentences(lead),
    )


def parse_rss(xml_text: str | bytes) -> list[Article]:
    """Разбирает RSS-ленту tochka.by. Возвращает статьи в порядке ленты."""
    if isinstance(xml_text, str):
        xml_text = xml_text.lstrip("\ufeff").encode("utf-8")
    else:
        xml_text = xml_text.lstrip(b"\xef\xbb\xbf")
    root = ET.fromstring(xml_text)
    articles: list[Article] = []
    for item in root.iter():
        if _local(item.tag) != "item":
            continue
        title = _child_text(item, "title")
        link = _child_text(item, "link")
        if not link:
            # Atom-style <link href="...">.
            for child in item:
                if _local(child.tag) == "link" and child.attrib.get("href"):
                    link = child.attrib["href"]
                    break
        desc = _child_text(item, "description") or _child_text(item, "summary")
        cats = _child_texts(item, "category")
        pub = parse_pub_date(_child_text(item, "pubdate") or _child_text(item, "date"))
        raw_guid = _child_text(item, "guid")
        art = _make_article(
            title=title,
            link=link,
            description=desc,
            categories=cats,
            pub_date=pub,
            raw_guid=raw_guid,
            source="rss",
        )
        if art is not None:
            articles.append(art)
    articles.sort(key=lambda a: (a.published_at,), reverse=True)
    return articles


_LINK_RE = re.compile(
    r'href=["\'](?:https?://(?:www\.)?tochka\.by)?(/articles/[^"\'#?]+)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)


def parse_html(html_text: str, now: int | None = None) -> list[Article]:
    """Аварийный fallback: вытаскивает ссылки на статьи со страницы /articles/."""
    articles: list[Article] = []
    seen: set[str] = set()
    for m in _LINK_RE.finditer(html_text or ""):
        href = m.group(1)
        link = canonical_link(href)
        if not link or link in seen:
            continue
        inner = re.sub(r"<[^>]+>", " ", m.group(2))
        title = clean_text(inner)
        if len(title) < 12:
            continue
        # Слаг ссылки часто содержит заголовок через подчёркивания — используем как запасной вариант.
        if len(title) < 12:
            slug = link.rstrip("/").rsplit("/", 1)[-1].replace("_", " ")
            title = slug[:1].upper() + slug[1:]
        seen.add(link)
        art = _make_article(
            title=title,
            link=link,
            description="",
            categories=[],
            pub_date=int(now or 0),
            source="html",
        )
        if art is not None:
            articles.append(art)
    return articles


_PUA_RE = re.compile(r"[\ue000-\uf8ff\u200b-\u200f\ufeff]")
_META_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](og:description|description)["\'][^>]*>',
    re.IGNORECASE | re.DOTALL,
)
_CONTENT_ATTR_RE = re.compile(r'content=["\'](.*?)["\']', re.IGNORECASE | re.DOTALL)
_P_RE = re.compile(r"<p[^>]*>(.*?)</p>", re.IGNORECASE | re.DOTALL)


def _clean_page_fragment(fragment: str) -> str:
    s = clean_text(fragment)
    s = _PUA_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extract_lead_from_html(page_html: str) -> str:
    """Извлекает лид статьи с её HTML-страницы (без LLM и без пересказа).

    Приоритет: первый содержательный абзац (обычно полный лид с 2–3 предложениями),
    запасной вариант — og:description / meta description.
    """
    raw = page_html or ""
    meta_text = ""
    for m in _META_RE.finditer(raw):
        tag = m.group(0)
        name = m.group(1).lower()
        cm = _CONTENT_ATTR_RE.search(tag)
        if not cm:
            continue
        val = _clean_page_fragment(cm.group(1))
        if not val:
            continue
        if name == "og:description":
            meta_text = val
            break
        if not meta_text:
            meta_text = val
    first_paragraph = ""
    for m in _P_RE.finditer(raw):
        text = _clean_page_fragment(re.sub(r"<(script|style)\b.*?</\1>", " ", m.group(1), flags=re.I | re.S))
        if len(text) < 40:
            continue
        low = text.lower()
        if any(bad in low for bad in ("нашли ошибку", "читайте также", "подписывайтесь", "реклама", "все права защищены")):
            continue
        first_paragraph = text
        break
    candidates = []
    if first_paragraph:
        candidates.append(first_paragraph)
    if meta_text:
        candidates.append(meta_text)
    for cand in candidates:
        if complete_sentences(cand):
            return cand[:900]
    if first_paragraph and len(first_paragraph) >= 40:
        return first_paragraph[:900]
    return meta_text[:900]


def _load_article_page(link: str, *, timeout: float = 20.0) -> str:
    """HTML статьи: напрямую, а при анти-бот заглушке — через Worker (другой IP).

    GitHub Actions и другие дата-центры получают от tochka.by страницу «Verification»;
    Worker на edge Cloudflare обычно отдаёт обычную статью.
    """
    import sys

    from . import api

    if not link or not str(link).startswith("https://tochka.by/articles/"):
        return ""
    direct_page = ""
    direct_error = ""
    try:
        _, raw, _ = api.http_request(
            link,
            method="GET",
            timeout=timeout,
            attempts=2,
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
            },
        )
        direct_page = raw.decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        direct_error = str(exc)[:160]
    if direct_page and len(extract_lead_from_html(direct_page)) >= 40:
        return direct_page
    # Прямая загрузка не дала текста (404, 403, «Verification» и т.п.) — пробуем Worker.
    try:
        resp = api.worker_article(link)
        html = str(resp.get("html") or "") if isinstance(resp, dict) else ""
        if html and len(extract_lead_from_html(html)) >= 40:
            return html
        direct_error = direct_error or "Worker получил страницу без текста статьи"
    except Exception as exc:  # noqa: BLE001
        direct_error = (direct_error + "; " if direct_error else "") + "worker: " + str(exc)[:140]
    head = _clean_page_fragment(re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", direct_page))[:140] if direct_page else ""
    print(
        f"[editorial] страница {link[:90]} недоступна: {direct_error or 'пустой ответ'}"
        + (f"; начало: {head}" if head else ""),
        file=sys.stderr,
        flush=True,
    )
    return ""


def fetch_article_lead(link: str, *, timeout: float = 20.0) -> str:
    """Загружает страницу статьи tochka.by и возвращает её полный лид."""
    page = _load_article_page(link, timeout=timeout)
    if not page:
        return ""
    return extract_lead_from_html(page)


def extract_context_from_html(page_html: str, *, max_chars: int = 2600) -> str:
    """Несколько первых содержательных абзацев статьи — материал для «Разбора»."""
    raw = page_html or ""
    paragraphs: list[str] = []
    used = 0
    for m in _P_RE.finditer(raw):
        text = _clean_page_fragment(re.sub(r"<(script|style)\b.*?</\1>", " ", m.group(1), flags=re.I | re.S))
        if len(text) < 50:
            continue
        low = text.lower()
        if any(bad in low for bad in ("нашли ошибку", "читайте также", "подписывайтесь", "реклама", "все права защищены")):
            continue
        if text in paragraphs:
            continue
        if used + len(text) + 1 > max_chars:
            if not paragraphs:
                paragraphs.append(text[:max_chars])
            break
        paragraphs.append(text)
        used += len(text) + 1
    if paragraphs:
        return " ".join(paragraphs)[:max_chars]
    return extract_lead_from_html(raw)[:max_chars]


def fetch_article_context(link: str, *, timeout: float = 20.0, max_chars: int = 2600) -> str:
    """Загружает страницу статьи и возвращает первые абзацы для анализа."""
    page = _load_article_page(link, timeout=timeout)
    if not page:
        return ""
    return extract_context_from_html(page, max_chars=max_chars)


def fetch_article_material(
    link: str,
    *,
    timeout: float = 20.0,
    max_chars: int = 1800,
) -> tuple[str, str]:
    """За одну загрузку страницы возвращает (полный лид, контекст статьи).

    Контекст нужен LLM-переписыванию новостей; при отсутствии абзацев берётся лид.
    При недоступной странице возвращается ("", "").
    """
    page = _load_article_page(link, timeout=timeout)
    if not page:
        return "", ""
    lead = extract_lead_from_html(page)
    if not lead:
        return "", ""
    context = extract_context_from_html(page, max_chars=max_chars) or lead
    return lead, context


def enrich_article_with_lead(article: Article, lead: str) -> Article:
    """Подменяет RSS-анонс полным лидом со страницы, если он полнее и корректнее."""
    if not lead:
        return article
    site_sentences = complete_sentences(lead)
    if not site_sentences:
        return article
    # Если страница дала только обрезанный/странный текст, RSS-анонс может быть полнее.
    current_len = len(" ".join(article.sentences or []))
    site_len = len(" ".join(site_sentences))
    if current_len > site_len + 120:
        return article
    return Article(
        guid=article.guid,
        title=article.title,
        link=article.link,
        lead=lead,
        category=article.category,
        rubric=article.rubric,
        published_at=article.published_at,
        source=article.source + "+site",
        sentences=site_sentences,
    )


def enrich_article_with_site(article: Article, *, cache: dict[str, str] | None = None) -> Article:
    """Подменяет RSS-анонс полным лидом со страницы статьи, если он доступен."""
    if cache is not None and article.guid in cache:
        lead = cache[article.guid]
    else:
        lead = fetch_article_lead(article.link)
        if cache is not None:
            cache[article.guid] = lead
    return enrich_article_with_lead(article, lead)


def _clip_words(text: str, limit: int) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if len(s) <= limit:
        return s
    cut = s.rfind(" ", 0, limit + 1)
    if cut < int(limit * 0.55):
        cut = limit
    return s[:cut].rstrip()


_DANGLING_WORDS = (
    "а|и|но|или|либо|да|не|ни|же|бы|ли|то|в|во|на|с|со|к|ко|о|об|обо|"
    "от|до|по|за|из|у|при|для|без|под|над|про|через|между|перед|после|"
    "около|что|как|где|когда|чтобы|если|чем|тем|это|этот|эта|эти|тот|та|те|"
    "свой|своя|свои|его|ее|их|будет|будут|был|была|было|были|может|могут|"
    "можно|нужно|стал|стала|стали|есть"
)
_TRUNCATED_CLAUSE_RE = re.compile(
    r"[,;:—–-]\s+(?:а|и|но|или|либо|да|что|как|где|когда|который|которая|которое|которые|чтобы|если|чем)\s+",
    re.IGNORECASE,
)
_DANGLING_END_RE = re.compile(r"(?:^|\s)(?:" + _DANGLING_WORDS + r")$", re.IGNORECASE)


def _finish_truncated(text: str, limit: int = 150) -> str:
    """Аккуратно завершает обрезанный анонс: без обрыва на полуслове.

    Убирает висящие союзы и предлоги в конце оборванной фразы («…, а вход»
    превращается в «…»), чтобы диктор не заканчивал предложение на полуслове.
    """
    s = _clip_words(text, limit)
    s = re.sub(r"[\s,;:—–-]+$", "", s).strip()
    if not s:
        return ""
    if re.search(r"[.!?…][»\"'“”)\]]*$", s):
        return s
    # Обрыв после союза/вводного слова: отрезаем последний недописанный оборот.
    matches = [m for m in _TRUNCATED_CLAUSE_RE.finditer(s) if m.start() >= len(s) - 80 and m.start() >= 20]
    if matches:
        s = s[: matches[-1].start()].rstrip(" ,;:—–-")
    # Висящие служебные слова в самом конце.
    for _ in range(6):
        m = _DANGLING_END_RE.search(s)
        if not m:
            break
        cand = s[: m.start()].rstrip(" ,;:—–-")
        if len(cand) < 15:
            break
        s = cand
    s = s.rstrip(" ,;:—–-")
    if not s:
        return ""
    return s + "."


def usable_lead_sentences(article: Article, *, max_chars: int = 760) -> list[str]:
    """Законченные предложения анонса; если RSS обрезал текст — аккуратный хвост.

    Возвращает не больше `max_chars` символов. Никакой генерации: только текст
    исходного анонса.
    """
    base = list(article.sentences or [])
    if not base and len(article.lead) >= 40:
        tail = _finish_truncated(article.lead, limit=min(170, max_chars))
        if tail:
            base = [tail]
    out: list[str] = []
    used = 0
    for sentence in base:
        s = sentence.strip()
        if not s:
            continue
        if s[-1] not in ".!?…»\"')":
            s += "."
        if used + len(s) + 1 > max_chars:
            if not out:
                clipped = _finish_truncated(s, limit=max(60, max_chars - used))
                if clipped:
                    out.append(clipped)
            break
        out.append(s)
        used += len(s) + 1
    return out


def evaluate_article(article: Article, now: int, *, max_age_sec: int = MAX_ARTICLE_AGE_SEC) -> tuple[bool, str]:
    """Проверяет статью по редакционным правилам. Возвращает (ok, причина)."""
    if not article.title or len(article.title) < 10:
        return False, "too_short_title"
    if not article.link.startswith("https://tochka.by/articles/"):
        return False, "not_article_link"
    if not article.rubric:
        return False, "rubric_not_allowed"
    if article.published_at <= 0:
        return False, "bad_date"
    age = now - article.published_at
    if age > max_age_sec:
        return False, "too_old"
    if age < -2 * 3600:
        return False, "future_date"
    stop = find_stop_word(article.title, article.lead)
    if stop:
        return False, f"stop_word:{stop}"
    if not usable_lead_sentences(article):
        # Совсем без анонса главную тему не делаем; для дайджеста тоже.
        return False, "no_lead"
    return True, "ok"


def filter_eligible(articles: list[Article], now: int, *, max_age_sec: int = MAX_ARTICLE_AGE_SEC) -> tuple[list[Article], list[dict]]:
    """Возвращает (допущенные статьи, отчёт по отклонённым)."""
    good: list[Article] = []
    rejected: list[dict] = []
    seen: set[str] = set()
    for art in articles:
        if art.guid in seen:
            continue
        seen.add(art.guid)
        ok, reason = evaluate_article(art, now, max_age_sec=max_age_sec)
        if ok:
            good.append(art)
        else:
            rejected.append({"guid": art.guid, "title": art.title, "rubric": art.rubric, "reason": reason})
    good.sort(key=lambda a: (a.published_at,), reverse=True)
    return good, rejected


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def pick_main(eligible: list[Article], new_guids: set[str]) -> Article | None:
    """Самая свежая новая допущенная статья."""
    candidates = [a for a in eligible if a.guid in new_guids]
    if not candidates:
        return None
    candidates.sort(key=lambda a: (a.published_at,), reverse=True)
    return candidates[0]


def pick_diverse_articles(ordered: list[Article], size: int = DIGEST_SIZE) -> list[Article]:
    """Выбирает до `size` статей из заданного порядка, приоритет — разные рубрики."""
    picked: list[Article] = []
    used_rubrics: set[str] = set()
    rest: list[Article] = []
    for art in ordered:
        if len(picked) >= size:
            break
        if art.rubric and art.rubric not in used_rubrics:
            picked.append(art)
            used_rubrics.add(art.rubric)
        else:
            rest.append(art)
    for art in rest:
        if len(picked) >= size:
            break
        picked.append(art)
    picked.sort(key=lambda a: (a.published_at,), reverse=True)
    return picked


def select_digest(eligible: list[Article], size: int = DIGEST_SIZE) -> list[Article]:
    """До `size` самых свежих статей с приоритетом разнообразия рубрик."""
    if not eligible:
        return []
    ordered = sorted(eligible, key=lambda a: (a.published_at,), reverse=True)
    return pick_diverse_articles(ordered, size)


def select_digest_variants(
    eligible: list[Article],
    recent_capsules: list[dict] | None = None,
    *,
    size: int = 3,
    max_variants: int = 2,
) -> list[list[Article]]:
    """Несколько разных дайджестов из свежей ленты (без повтора набора из recent).

    Первый вариант — самые свежие материалы с разными рубриками; следующие —
    со сдвигом по списку свежести, чтобы наборы тем отличались.
    """
    if not eligible or size < 2 or max_variants < 1:
        return []
    ordered = sorted(eligible, key=lambda a: (a.published_at,), reverse=True)
    recent_sets = _recent_digest_sets(recent_capsules)
    out: list[list[Article]] = []
    seen_sets: set[frozenset[str]] = set()
    max_shift = max(1, len(ordered))
    for shift in range(max_shift):
        rotated = ordered[shift:] + ordered[:shift]
        picked = pick_diverse_articles(rotated, size)
        if len(picked) < 2:
            continue
        key = frozenset(a.guid for a in picked)
        if key in seen_sets or key in recent_sets:
            continue
        out.append(picked)
        seen_sets.add(key)
        if len(out) >= max_variants:
            break
    return out


def _recent_digest_sets(recent_capsules: list[dict] | None) -> list[frozenset[str]]:
    sets: list[frozenset[str]] = []
    for cap in recent_capsules or []:
        if not isinstance(cap, dict) or cap.get("kind") != "digest":
            continue
        guids = [str(g) for g in (cap.get("sourceGuids") or []) if g]
        if guids:
            sets.append(frozenset(guids))
    return sets


def choose_capsule_plan(
    eligible: list[Article],
    new_guids: set[str],
    recent_capsules: list[dict] | None = None,
    *,
    digest_size: int = DIGEST_SIZE,
) -> dict:
    """Решает, какие капсулы собрать в этом запуске.

    Возвращает {"main": Article|None, "digest": list[Article], "digest_skip_reason": str|None}.
    Дайджест — «скользящий»: до 4 самых свежих допущенных статей, даже если они уже
    выходили в эфире; он пропускается, если точно такой же набор уже есть среди
    недавних капсул.
    """
    main = pick_main(eligible, new_guids)
    digest_items = select_digest(eligible, digest_size)
    digest_skip_reason: str | None = None
    if len(digest_items) < 2:
        digest_items = []
        digest_skip_reason = "not_enough_items"
    elif recent_capsules is not None:
        candidate = frozenset(a.guid for a in digest_items)
        if candidate in _recent_digest_sets(recent_capsules):
            digest_items = []
            digest_skip_reason = "same_as_recent"
    return {"main": main, "digest": digest_items, "digest_skip_reason": digest_skip_reason}
