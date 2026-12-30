"""Нормализация русского текста для озвучки (Piper / espeak-ng).

Никакой LLM: только детерминированные правила. Числа, годы, суммы, проценты,
даты, время, диапазоны и распространённые сокращения превращаются в слова,
которые понятно читает русский голос Piper.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# ---------------------------------------------------------------------------
# Cardinal numbers
# ---------------------------------------------------------------------------

_UNITS_M = {
    0: "ноль",
    1: "один",
    2: "два",
    3: "три",
    4: "четыре",
    5: "пять",
    6: "шесть",
    7: "семь",
    8: "восемь",
    9: "девять",
    10: "десять",
    11: "одиннадцать",
    12: "двенадцать",
    13: "тринадцать",
    14: "четырнадцать",
    15: "пятнадцать",
    16: "шестнадцать",
    17: "семнадцать",
    18: "восемнадцать",
    19: "девятнадцать",
}
_UNITS_F = {**_UNITS_M, 1: "одна", 2: "две"}
_TENS = {
    20: "двадцать",
    30: "тридцать",
    40: "сорок",
    50: "пятьдесят",
    60: "шестьдесят",
    70: "семьдесят",
    80: "восемьдесят",
    90: "девяносто",
}
_HUNDREDS = {
    100: "сто",
    200: "двести",
    300: "триста",
    400: "четыреста",
    500: "пятьсот",
    600: "шестьсот",
    700: "семьсот",
    800: "восемьсот",
    900: "девятьсот",
}

_SCALE_FORMS = {
    "thousand": ("тысяча", "тысячи", "тысяч"),
    "million": ("миллион", "миллиона", "миллионов"),
    "billion": ("миллиард", "миллиарда", "миллиардов"),
}

_CURRENCIES = {
    "rub": ("рубль", "рубля", "рублей"),
    "dollar": ("доллар", "доллара", "долларов"),
    "euro": ("евро", "евро", "евро"),
    "pound": ("фунт", "фунта", "фунтов"),
}
_SYMBOL_CURRENCY = {"$": "dollar", "€": "euro", "£": "pound", "₽": "rub"}

_PERCENT_FORMS = ("процент", "процента", "процентов")


def plural(n: int, forms: tuple[str, str, str]) -> str:
    """Форма существительного при числе n: (1, 2-4, 5+)."""
    n = abs(int(n))
    if 11 <= n % 100 <= 14:
        return forms[2]
    d = n % 10
    if d == 1:
        return forms[0]
    if 2 <= d <= 4:
        return forms[1]
    return forms[2]


def _chunk_999(x: int, gender: str = "m") -> list[str]:
    words: list[str] = []
    h, rem = divmod(x, 100)
    if h:
        words.append(_HUNDREDS[h * 100])
    if rem:
        if rem < 20:
            units = _UNITS_F if gender == "f" else _UNITS_M
            words.append(units[rem])
        else:
            t, u = divmod(rem, 10)
            words.append(_TENS[t * 10])
            if u:
                units = _UNITS_F if gender == "f" else _UNITS_M
                words.append(units[u])
    return words


def cardinal(n: int, gender: str = "m") -> str:
    """Количественное числительное прописью. gender='f' для 1 и 2 (одна, две)."""
    n = int(n)
    if n < 0:
        return "минус " + cardinal(-n, gender)
    if n == 0:
        return "ноль"
    if n >= 10**15:
        return " ".join(_DIGIT_WORDS[int(d)] for d in str(n))
    words: list[str] = []
    billions, rest = divmod(n, 1_000_000_000)
    millions, rest = divmod(rest, 1_000_000)
    thousands, units = divmod(rest, 1000)
    if billions:
        words.extend(_chunk_999(billions, "m"))
        words.append(plural(billions, _SCALE_FORMS["billion"]))
    if millions:
        words.extend(_chunk_999(millions, "m"))
        words.append(plural(millions, _SCALE_FORMS["million"]))
    if thousands:
        words.extend(_chunk_999(thousands, "f"))
        words.append(plural(thousands, _SCALE_FORMS["thousand"]))
    if units:
        words.extend(_chunk_999(units, gender))
    return " ".join(words)


# ---------------------------------------------------------------------------
# Ordinal numbers
# ---------------------------------------------------------------------------

# (stem, kind); forms: hard -> -ый, stress -> -ой, soft -> -ий, third -> третий
_ORD_UNITS = {
    1: ("перв", "hard"),
    2: ("втор", "stress"),
    3: ("трет", "third"),
    4: ("четвёрт", "hard"),
    5: ("пят", "hard"),
    6: ("шест", "stress"),
    7: ("седьм", "stress"),
    8: ("восьм", "stress"),
    9: ("девят", "hard"),
    10: ("десят", "hard"),
    11: ("одиннадцат", "hard"),
    12: ("двенадцат", "hard"),
    13: ("тринадцат", "hard"),
    14: ("четырнадцат", "hard"),
    15: ("пятнадцат", "hard"),
    16: ("шестнадцат", "hard"),
    17: ("семнадцат", "hard"),
    18: ("восемнадцат", "hard"),
    19: ("девятнадцат", "hard"),
}
_ORD_TENS = {
    20: ("двадцат", "hard"),
    30: ("тридцат", "hard"),
    40: ("сороков", "stress"),
    50: ("пятидесят", "hard"),
    60: ("шестидесят", "hard"),
    70: ("семидесят", "hard"),
    80: ("восьмидесят", "hard"),
    90: ("девяност", "hard"),
}
_ORD_HUNDREDS = {
    100: ("сот", "hard"),
    200: ("двухсот", "hard"),
    300: ("трёхсот", "hard"),
    400: ("четырёхсот", "hard"),
    500: ("пятисот", "hard"),
    600: ("шестисот", "hard"),
    700: ("семисот", "hard"),
    800: ("восьмисот", "hard"),
    900: ("девятисот", "hard"),
}
_ORD_ENDINGS = {
    "hard": {
        "m_nom": "ый", "m_gen": "ого", "m_dat": "ому", "m_ins": "ым", "m_prep": "ом",
        "f_nom": "ая", "n_nom": "ое", "pl_nom": "ые", "pl_gen": "ых", "pl_prep": "ых",
    },
    "stress": {
        "m_nom": "ой", "m_gen": "ого", "m_dat": "ому", "m_ins": "ым", "m_prep": "ом",
        "f_nom": "ая", "n_nom": "ое", "pl_nom": "ые", "pl_gen": "ых", "pl_prep": "ых",
    },
    "soft": {
        "m_nom": "ий", "m_gen": "его", "m_dat": "ему", "m_ins": "им", "m_prep": "ем",
        "f_nom": "яя", "n_nom": "ее", "pl_nom": "ие", "pl_gen": "их", "pl_prep": "их",
    },
}
_THIRD_FORMS = {
    "m_nom": "третий", "m_gen": "третьего", "m_dat": "третьему", "m_ins": "третьим", "m_prep": "третьем",
    "f_nom": "третья", "n_nom": "третье", "pl_nom": "третьи", "pl_gen": "третьих", "pl_prep": "третьих",
}
_ZERO_ORD = ("нулев", "stress")

_THOUSAND_ORD_PREFIX = {
    1: "тысячн",
    2: "двухтысячн",
    3: "трёхтысячн",
    4: "четырёхтысячн",
    5: "пятитысячн",
    6: "шеститысячн",
    7: "семитысячн",
    8: "восьмитысячн",
    9: "девятитысячн",
    10: "десятитысячн",
}


def _ord_word(spec: tuple[str, str], form: str) -> str:
    stem, kind = spec
    if kind == "third":
        return _THIRD_FORMS[form]
    return stem + _ORD_ENDINGS[kind][form]


def _ordinal_999(n: int, form: str) -> str:
    """Порядковое для 0..999 (или большего числа, раскладываемого по сотням)."""
    if n == 0:
        return _ord_word(_ZERO_ORD, form)
    h, rem = divmod(n, 100)
    words: list[str] = []
    if h:
        if rem == 0:
            words.append(_ord_word(_ORD_HUNDREDS[h * 100], form))
            return " ".join(words)
        words.append(_HUNDREDS[h * 100])
    if rem == 0:
        return " ".join(words)
    if rem < 20:
        words.append(_ord_word(_ORD_UNITS[rem], form))
        return " ".join(words)
    t, u = divmod(rem, 10)
    if u == 0:
        words.append(_ord_word(_ORD_TENS[t * 10], form))
    else:
        words.append(_TENS[t * 10])
        words.append(_ord_word(_ORD_UNITS[u], form))
    return " ".join(words)


def ordinal(n: int, form: str = "m_nom") -> str:
    """Порядковое числительное: 2027 -> «две тысячи двадцать седьмой»."""
    n = int(n)
    if n < 0:
        return "минус " + ordinal(-n, form)
    if n < 1000:
        return _ordinal_999(n, form)

    billions, rest = divmod(n, 1_000_000_000)
    millions, rest = divmod(rest, 1_000_000)
    thousands, units = divmod(rest, 1000)

    if units == 0 and millions == 0 and billions == 0:
        # Круглые тысячи: 1000 -> тысячный, 2000 -> двухтысячный, 5000 -> пятитысячный.
        prefix = _THOUSAND_ORD_PREFIX.get(thousands)
        if prefix:
            return _ord_word((prefix, "hard"), form)
        return cardinal(thousands, "f") + " " + plural(thousands, _SCALE_FORMS["thousand"])

    prefix_words: list[str] = []
    if billions:
        prefix_words.extend(_chunk_999(billions, "m"))
        prefix_words.append(plural(billions, _SCALE_FORMS["billion"]))
    if millions:
        prefix_words.extend(_chunk_999(millions, "m"))
        prefix_words.append(plural(millions, _SCALE_FORMS["million"]))
    if thousands:
        if thousands == 1 and millions == 0 and billions == 0:
            prefix_words.append("тысяча")
        else:
            prefix_words.extend(_chunk_999(thousands, "f"))
            prefix_words.append(plural(thousands, _SCALE_FORMS["thousand"]))
    prefix = " ".join(prefix_words)
    tail = _ordinal_999(units if units else 0, form)
    if units == 0:
        # 1 000 000 -> миллионный (упрощённо: количественное + «номер» не нужно)
        return (prefix + " " + _ord_word(("нулев", "stress"), form)).strip()
    return (prefix + " " + tail).strip()


_ORDINAL_SUFFIX_FORMS = {
    "й": "m_nom",
    "ый": "m_nom",
    "ой": "m_nom",
    "го": "m_gen",
    "ого": "m_gen",
    "му": "m_dat",
    "ому": "m_dat",
    "м": "m_prep",
    "ом": "m_prep",
    "я": "f_nom",
    "е": "n_nom",
    "х": "pl_prep",
}

# ---------------------------------------------------------------------------
# Decimal fractions
# ---------------------------------------------------------------------------

_DIGIT_WORDS = ["ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
_FRAC_DENOM = {
    1: "десятых",
    2: "сотых",
    3: "тысячных",
    4: "десятитысячных",
    5: "стотысячных",
    6: "миллионных",
}
_WHOLE_FORMS = ("целая", "целых", "целых")  # 1 целая, 2 целых, 5 целых


def decimal_words(whole: int, frac_digits: str) -> str:
    """«1,5» -> «одна целая пять десятых» (дробная часть читается числом)."""
    frac_digits = frac_digits.rstrip()
    if not frac_digits:
        return cardinal(whole, "f")
    places = len(frac_digits)
    frac_val = int(frac_digits)
    whole_word = cardinal(whole, "f") + " " + plural(whole, _WHOLE_FORMS)
    if places in _FRAC_DENOM and frac_val < 1_000_000:
        frac_word = cardinal(frac_val) + " " + _FRAC_DENOM[places]
    else:
        frac_word = " ".join(_DIGIT_WORDS[int(d)] for d in frac_digits)
    return f"{whole_word} {frac_word}"


_NUM = r"(?:\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+|\d+)(?:[.,]\d+)?"
_NUM_RE = re.compile(_NUM)


def _parse_number(token: str) -> tuple[int, str | None]:
    """('10 000,5') -> (whole=10000, frac='5'). frac=None для целых."""
    clean = re.sub(r"[ \u00a0\u202f\u2009]", "", token)
    if "," in clean or "." in clean:
        whole_s, frac_s = re.split(r"[.,]", clean, maxsplit=1)
        return int(whole_s), frac_s
    return int(clean), None


def _number_words(token: str, gender: str = "m", decimal_unit_forms: tuple[str, str, str] | None = None) -> str:
    whole, frac = _parse_number(token)
    if frac is None:
        return cardinal(whole, gender)
    return decimal_words(whole, frac)


def _unit_after_number(token: str, forms: tuple[str, str, str], gender: str = "m") -> str:
    whole, frac = _parse_number(token)
    number_words = decimal_words(whole, frac) if frac is not None else cardinal(whole, gender)
    unit = forms[1] if frac is not None else plural(whole, forms)
    return f"{number_words} {unit}"


# ---------------------------------------------------------------------------
# Individual replacers
# ---------------------------------------------------------------------------

_SCALE_WORDS = {
    "тыс": ("thousand", 1000),
    "тысяч": ("thousand", 1000),
    "тысячи": ("thousand", 1000),
    "тысяча": ("thousand", 1000),
    "тыс.": ("thousand", 1000),
    "млн": ("million", 1_000_000),
    "млн.": ("million", 1_000_000),
    "миллион": ("million", 1_000_000),
    "миллиона": ("million", 1_000_000),
    "миллионов": ("million", 1_000_000),
    "млрд": ("billion", 1_000_000_000),
    "млрд.": ("billion", 1_000_000_000),
    "миллиард": ("billion", 1_000_000_000),
    "миллиарда": ("billion", 1_000_000_000),
    "миллиардов": ("billion", 1_000_000_000),
}


def _scale_key(raw: str) -> str | None:
    return re.sub(r"\s+", "", raw or "").lower()


def _scale_phrase(n: int, frac: str | None, scale: tuple[str, int]) -> str:
    """«5» + тыс -> «пять тысяч»; «2» + тыс -> «две тысячи»; «1,5» + млн -> «одна целая пять десятых миллиона»."""
    name, _mult = scale
    forms = _SCALE_FORMS[name]
    if frac is not None:
        return f"{decimal_words(n, frac)} {forms[1]}"
    gender = "f" if name == "thousand" else "m"
    return f"{cardinal(n, gender)} {plural(n, forms)}"


def _int_scale_phrase(token: str, scale_raw: str) -> str | None:
    scale = _SCALE_WORDS.get(_scale_key(scale_raw))
    if not scale:
        return None
    whole, frac = _parse_number(token)
    return _scale_phrase(whole, frac, scale)


def _replace_percent(text: str) -> str:
    # 5-10% и 15,5%
    pat = re.compile(
        rf"(?<![\d.,])({_NUM})(?:\s*[-–—]\s*({_NUM}))?\s*(?:%|проц\.?)(?![а-яa-z])",
        re.IGNORECASE,
    )

    def repl(m: re.Match[str]) -> str:
        first = m.group(1)
        second = m.group(2)
        if second:
            w1, f1 = _parse_number(first)
            w2, f2 = _parse_number(second)
            a = cardinal(w1) if f1 is None else decimal_words(w1, f1)
            b = cardinal(w2) if f2 is None else decimal_words(w2, f2)
            tail = plural(w2, _PERCENT_FORMS) if f2 is None else _PERCENT_FORMS[1]
            return f"{a} — {b} {tail}"
        whole, frac = _parse_number(first)
        return _unit_after_number(first, _PERCENT_FORMS, "m")

    return pat.sub(repl, text)


def _replace_currency_symbol(text: str) -> str:
    pat = re.compile(
        rf"([$€£₽])\s*({_NUM})\s*(тыс\.?|млн\.?|млрд\.?)?(?![а-яa-z])",
        re.IGNORECASE,
    )

    def repl(m: re.Match[str]) -> str:
        cur = _CURRENCIES[_SYMBOL_CURRENCY[m.group(1)]]
        num_token = m.group(2)
        scale_raw = m.group(3)
        whole, frac = _parse_number(num_token)
        if scale_raw:
            scale = _SCALE_WORDS.get(_scale_key(scale_raw))
            if not scale:
                return m.group(0)
            name, mult = scale
            total = Decimal(whole) + (Decimal("0." + frac) if frac else Decimal(0))
            total_int = int(total * mult)
            if frac is not None:
                amount = f"{decimal_words(whole, frac)} {_SCALE_FORMS[name][1]}"
                return f"{amount} {plural(total_int, cur)}"
            amount = f"{cardinal(whole, 'f' if name == 'thousand' else 'm')} {plural(whole, _SCALE_FORMS[name])}"
            return f"{amount} {plural(total_int, cur)}"
        if frac is not None:
            return f"{decimal_words(whole, frac)} {cur[1]}"
        return f"{cardinal(whole)} {plural(whole, cur)}"

    return pat.sub(repl, text)


_CUR_WORD_RES = [
    (re.compile(r"^(?:руб(?:\.|лей|ля|ль)?|р\.|rub)$", re.IGNORECASE), "rub"),
    (re.compile(r"^(?:долл(?:\.|аров|ара|ар)?|usd|\$)$", re.IGNORECASE), "dollar"),
    (re.compile(r"^(?:евро|eur|€)$", re.IGNORECASE), "euro"),
    (re.compile(r"^(?:byn|бел\.?\s*руб\.?)$", re.IGNORECASE), "rub"),
    (re.compile(r"^(?:£|gbp|фунт(?:ов|а)?)$", re.IGNORECASE), "pound"),
]


def _currency_for_word(word: str) -> str | None:
    w = (word or "").strip()
    if not w:
        return None
    for pat, code in _CUR_WORD_RES:
        if pat.match(w):
            return code
    return None


def _replace_currency_word(text: str) -> str:
    # «10 000 рублей», «1,5 млн руб.», «50 долларов», «100 USD», «10 тыс. руб.»
    pat = re.compile(
        rf"(?<![\d.,])({_NUM})\s*(тыс\.?|млн\.?|млрд\.?)?\s*(руб(?:\.|лей|ля|ль)?|р\.|rub|долл(?:\.|аров|ара|ар)?|usd|евро|eur|byn|бел\.?\s*руб\.?|фунт(?:ов|а)?|gbp)(?![а-яa-z])",
        re.IGNORECASE,
    )

    def repl(m: re.Match[str]) -> str:
        code = _currency_for_word(m.group(3))
        if not code:
            return m.group(0)
        cur = _CURRENCIES[code]
        num_token = m.group(1)
        scale_raw = m.group(2)
        whole, frac = _parse_number(num_token)
        if scale_raw:
            scale = _SCALE_WORDS.get(_scale_key(scale_raw))
            if not scale:
                return m.group(0)
            name, mult = scale
            total = Decimal(whole) + (Decimal("0." + frac) if frac else Decimal(0))
            total_int = int(total * mult)
            if frac is not None:
                amount = f"{decimal_words(whole, frac)} {_SCALE_FORMS[name][1]}"
                return f"{amount} {plural(total_int, cur)}"
            amount = f"{cardinal(whole, 'f' if name == 'thousand' else 'm')} {plural(whole, _SCALE_FORMS[name])}"
            return f"{amount} {plural(total_int, cur)}"
        if frac is not None:
            return f"{decimal_words(whole, frac)} {cur[1]}"
        return f"{cardinal(whole)} {plural(whole, cur)}"

    return pat.sub(repl, text)


def _replace_scale(text: str) -> str:
    pat = re.compile(
        r"(?<![\d.,])(\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+|\d+(?:[.,]\d+)?)\s*(тыс\.?|млн\.?|млрд\.?)(?![а-яa-z])",
        re.IGNORECASE,
    )

    def repl(m: re.Match[str]) -> str:
        scale = _SCALE_WORDS.get(_scale_key(m.group(2)))
        if not scale:
            return m.group(0)
        whole, frac = _parse_number(m.group(1))
        return _scale_phrase(whole, frac, scale)

    return pat.sub(repl, text)


_FEM_UNIT_WORDS = (
    r"минут[аы]?|минут|секунд[аы]?|секунд|тонн[аы]?|тонн|штук[аи]?|штук|"
    r"недел[яи]|недель|копе[йе]к[аи]?|копеек|тысяч[аи]?"
)


def _replace_feminine_unit_words(text: str) -> str:
    """«22 минуты» -> «двадцать две минуты», «1 секунда» -> «одна секунда»."""
    pat = re.compile(
        rf"(?<![\d.,])({_NUM})\s+({_FEM_UNIT_WORDS})(?![а-я])",
        re.IGNORECASE,
    )

    def repl(m: re.Match[str]) -> str:
        whole, frac = _parse_number(m.group(1))
        number = decimal_words(whole, frac) if frac is not None else cardinal(whole, "f")
        return f"{number} {m.group(2)}"

    return pat.sub(repl, text)


_MONTHS_GEN = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
_MONTH_NUM = {name: i + 1 for i, name in enumerate(_MONTHS_GEN)}
_MONTHS_GEN_RE = "|".join(_MONTHS_GEN)


def _replace_dates_dotted(text: str) -> str:
    pat = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{2,4})(?![\d.])")

    def repl(m: re.Match[str]) -> str:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not (1 <= day <= 31 and 1 <= month <= 12):
            return m.group(0)
        if len(m.group(3)) == 2:
            year = 2000 + year if year < 70 else 1900 + year
        year_phrase = ordinal(year, "m_gen")
        return f"{ordinal(day, 'm_gen')} {_MONTHS_GEN[month - 1]} {year_phrase} года"

    return pat.sub(repl, text)


def _replace_dates_word(text: str) -> str:
    pat = re.compile(
        rf"(?<![\d.,])(\d{{1,2}})\s+({_MONTHS_GEN_RE})(?![а-я])",
        re.IGNORECASE,
    )

    def repl(m: re.Match[str]) -> str:
        day = int(m.group(1))
        month = m.group(2).lower()
        if not 1 <= day <= 31 or month not in _MONTH_NUM:
            return m.group(0)
        return f"{ordinal(day, 'm_gen')} {month}"

    return pat.sub(repl, text)


def _replace_time(text: str) -> str:
    pat = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")

    def repl(m: re.Match[str]) -> str:
        h, mi = int(m.group(1)), int(m.group(2))
        if not (0 <= h <= 23 and 0 <= mi <= 59):
            return m.group(0)
        hours = f"{cardinal(h)} {plural(h, ('час', 'часа', 'часов'))}"
        if mi == 0:
            return hours
        minutes = f"{cardinal(mi, 'f')} {plural(mi, ('минута', 'минуты', 'минут'))}"
        return f"{hours} {minutes}"

    return pat.sub(repl, text)


def _replace_ordinal_suffix(text: str) -> str:
    pat = re.compile(
        r"(?<![\d.,])(\d{1,4})\s*[-‑–]\s*(ый|ой|й|ого|го|ому|му|ом|м|я|е|х)(?![а-яa-z])",
        re.IGNORECASE,
    )

    def repl(m: re.Match[str]) -> str:
        form = _ORDINAL_SUFFIX_FORMS.get(m.group(2).lower())
        if not form:
            return m.group(0)
        return ordinal(int(m.group(1)), form)

    return pat.sub(repl, text)


def _replace_age_suffix(text: str) -> str:
    """«5-летие» -> «пять лет», «21-летие» -> «двадцать один год»."""
    pat = re.compile(r"(?<![\d.,-])(\d{1,3})\s*[-‑]\s*летие(?![а-яa-z])", re.IGNORECASE)

    def repl(m: re.Match[str]) -> str:
        n = int(m.group(1))
        return f"{cardinal(n)} {plural(n, ('год', 'года', 'лет'))}"

    return pat.sub(repl, text)


def _replace_signed_numbers(text: str) -> str:
    """«-10 °C» -> «минус десять °C», «+5» -> «плюс пять»."""
    pat = re.compile(r"(?<![\dA-Za-zА-Яа-я])([+−-])(\d)")

    def repl(m: re.Match[str]) -> str:
        word = "плюс" if m.group(1) == "+" else "минус"
        return f"{word} {m.group(2)}"

    return pat.sub(repl, text)


def _replace_year_word(text: str) -> str:
    pat = re.compile(
        r"(?<![\d.,])(\d{4})\s*(год|году|года|годом|годе|годы|годов|годах|гг\.|г\.)(?![а-яa-z])",
        re.IGNORECASE,
    )
    form_map = {
        "год": ("m_nom", "год"),
        "году": ("m_prep", "году"),
        "года": ("m_gen", "года"),
        "годом": ("m_ins", "годом"),
        "годе": ("m_prep", "годе"),
        "годы": ("pl_nom", "годы"),
        "годов": ("pl_gen", "годов"),
        "годах": ("pl_prep", "годах"),
    }

    def repl(m: re.Match[str]) -> str:
        word = m.group(2).lower()
        year = int(m.group(1))
        if word == "г.":
            before = text[max(0, m.start() - 6):m.start()].lower()
            if re.search(r"(?:^|\s)(?:в|во|о|об|при)\s*$", before):
                return f"{ordinal(year, 'm_prep')} году"
            if re.search(r"(?:^|\s)к\s*$", before):
                return f"{ordinal(year, 'm_dat')} году"
            return f"{ordinal(year, 'm_gen')} года"
        if word == "гг.":
            return f"{ordinal(year, 'pl_gen')} годов"
        form, tail = form_map[word]
        return f"{ordinal(year, form)} {tail}"

    return pat.sub(repl, text)


_ABBREV_UNITS: list[tuple[re.Pattern[str], tuple[str, str, str], str]] = [
    (re.compile(r"км/ч|км\s*/\s*ч", re.IGNORECASE), ("километр", "километра", "километров"), "m"),
    (re.compile(r"кг", re.IGNORECASE), ("килограмм", "килограмма", "килограммов"), "m"),
    (re.compile(r"км", re.IGNORECASE), ("километр", "километра", "километров"), "m"),
    (re.compile(r"см", re.IGNORECASE), ("сантиметр", "сантиметра", "сантиметров"), "m"),
    (re.compile(r"мм", re.IGNORECASE), ("миллиметр", "миллиметра", "миллиметров"), "m"),
    (re.compile(r"мл", re.IGNORECASE), ("миллилитр", "миллилитра", "миллилитров"), "m"),
    (re.compile(r"м", re.IGNORECASE), ("метр", "метра", "метров"), "m"),
    (re.compile(r"л", re.IGNORECASE), ("литр", "литра", "литров"), "m"),
    (re.compile(r"га", re.IGNORECASE), ("гектар", "гектара", "гектаров"), "m"),
    (re.compile(r"г", re.IGNORECASE), ("грамм", "грамма", "граммов"), "m"),
    (re.compile(r"мин", re.IGNORECASE), ("минута", "минуты", "минут"), "f"),
    (re.compile(r"сек\.?", re.IGNORECASE), ("секунда", "секунды", "секунд"), "f"),
    (re.compile(r"ч\.", re.IGNORECASE), ("час", "часа", "часов"), "m"),
    (re.compile(r"шт\.?", re.IGNORECASE), ("штука", "штуки", "штук"), "f"),
    (re.compile(r"чел\.?", re.IGNORECASE), ("человек", "человека", "человек"), "m"),
    (re.compile(r"т\.", re.IGNORECASE), ("тонна", "тонны", "тонн"), "f"),
]


def _replace_units(text: str) -> str:
    for unit_re, forms, gender in _ABBREV_UNITS:
        pat = re.compile(
            rf"(?<![\d.,а-яa-z])({_NUM})\s*({unit_re.pattern})(?![а-яa-z])",
            re.IGNORECASE,
        )

        def repl(m: re.Match[str], forms=forms, gender=gender) -> str:
            unit_text = m.group(2).lower()
            if unit_text.replace(" ", "") == "км/ч":
                base_forms = ("километр", "километра", "километров")
                base = _unit_after_number(m.group(1), base_forms, "m")
                return base + " в час"
            return _unit_after_number(m.group(1), forms, gender)

        text = pat.sub(repl, text)
    return text


def _replace_grouped_thousands(text: str) -> str:
    pat = re.compile(
        r"(?<![\d.,а-яa-z])(\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+)(?!\d)(?![ \u00a0\u202f\u2009]\d{3})"
    )

    def repl(m: re.Match[str]) -> str:
        clean = re.sub(r"[ \u00a0\u202f\u2009]", "", m.group(1))
        return cardinal(int(clean))

    return pat.sub(repl, text)


def _replace_ranges(text: str) -> str:
    pat = re.compile(r"(?<![\d.,])(\d+)\s*[-–—]\s*(\d+)(?![\d.,])")

    def repl(m: re.Match[str]) -> str:
        a, b = int(m.group(1)), int(m.group(2))
        return f"{cardinal(a)} — {cardinal(b)}"

    return pat.sub(repl, text)


def _replace_decimals(text: str) -> str:
    pat = re.compile(r"(?<![\d.,])(\d+)[.,](\d+)(?![\d.,])")

    def repl(m: re.Match[str]) -> str:
        return decimal_words(int(m.group(1)), m.group(2))

    return pat.sub(repl, text)


def _replace_plain_integers(text: str) -> str:
    pat = re.compile(r"(?<![\dA-Za-zА-Яа-я])(\d+)(?![\dA-Za-zА-Яа-я])")

    def repl(m: re.Match[str]) -> str:
        token = m.group(1)
        if len(token) > 1 and token.startswith("0"):
            return " ".join(_DIGIT_WORDS[int(d)] for d in token)
        n = int(token)
        if n >= 10**15:
            return " ".join(_DIGIT_WORDS[int(d)] for d in token)
        return cardinal(n)

    return pat.sub(repl, text)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

_ABBREV_WORDS = [
    (re.compile(r"(?<![а-яa-z])и\s+т\.\s*д\.(?![а-яa-z])", re.IGNORECASE), "и так далее"),
    (re.compile(r"(?<![а-яa-z])и\s+т\.\s*п\.(?![а-яa-z])", re.IGNORECASE), "и тому подобное"),
    (re.compile(r"(?<![а-яa-z])т\.\s*е\.(?![а-яa-z])", re.IGNORECASE), " то есть"),
    (re.compile(r"(?<![а-яa-z])т\.\s*к\.(?![а-яa-z])", re.IGNORECASE), " так как"),
    (re.compile(r"(?<![а-яa-z])др\.(?![а-яa-z])", re.IGNORECASE), " других"),
    (re.compile(r"№\s*"), " номер "),
    (re.compile(r"&"), " и "),
]


def normalize_for_tts(text: str, *, for_title: bool = False) -> str:
    """Готовит текст для озвучки: числа и сокращения — словами, пунктуация — читаемая."""
    if not text:
        return ""
    s = str(text)
    s = s.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2009", " ").replace("\u200b", "")
    s = s.replace("–", " — ").replace("−", " минус ").replace("‑", "-")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = s.strip()

    # Typographic clean-up.
    s = s.replace("“", "«").replace("”", "»").replace("„", "«")
    s = re.sub(r'"\s*([^"]+?)\s*"', r"«\1»", s)
    s = re.sub(r"\s+([,.;:!?…])", r"\1", s)
    s = re.sub(r"\.{3,}", "…", s)

    for pat, repl in _ABBREV_WORDS:
        s = pat.sub(repl, s)

    # Currency/% first (they consume numbers), then dates/time/years, then units,
    # then remaining numbers.
    s = _replace_percent(s)
    s = _replace_currency_symbol(s)
    s = _replace_currency_word(s)
    s = _replace_scale(s)
    s = _replace_time(s)
    s = _replace_dates_dotted(s)
    s = _replace_age_suffix(s)
    s = _replace_ordinal_suffix(s)
    s = _replace_year_word(s)
    s = _replace_dates_word(s)
    s = _replace_units(s)
    s = _replace_feminine_unit_words(s)
    s = _replace_signed_numbers(s)
    s = _replace_grouped_thousands(s)
    s = _replace_ranges(s)
    s = _replace_decimals(s)
    s = _replace_plain_integers(s)

    # Clean-up orphaned symbols and spaces.
    s = s.replace("%", " процентов")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\s+([,.;:!?…])", r"\1", s)
    s = re.sub(r"\(\s+", "(", s)
    s = re.sub(r"\s+\)", ")", s)
    s = re.sub(r"\s+—\s+", " — ", s)
    s = re.sub(r"^\s*—\s*", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def split_tts_lines(text: str, max_len: int = 200) -> list[str]:
    """Режет нормализованный текст на строки-предложения для Piper (каждая строка — вдох).

    Не разрезает внутри «кавычек» и скобок, поэтому названия вроде
    «Что? Где? Когда?» остаются одним предложением.
    """
    if not text:
        return []
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []

    sentences: list[str] = []
    start = 0
    i = 0
    n = len(text)
    angle = 0
    paren = 0
    while i < n:
        ch = text[i]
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
            while j < n and text[j] in ".!?…":
                j += 1
            while j < n and text[j] in "»\"”')]":
                j += 1
            k = j
            while k < n and text[k].isspace():
                k += 1
            if k > j and k < n and (text[k].isupper() or text[k].isdigit() or text[k] in "«\"'("):
                sentences.append(text[start:k].strip())
                start = k
                i = k
                continue
            i = j
            continue
        i += 1
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)

    lines: list[str] = []
    for sentence in sentences:
        p = sentence
        while len(p) > max_len:
            limit = max_len - 10
            candidates = [p.rfind(sep, 0, limit) for sep in (", ", " — ", ": ", "; ")]
            cut = max(candidates)
            if cut < 60:
                cut = p.rfind(" ", 0, limit)
            if cut < 40:
                break
            lines.append(p[: cut + 1].strip())
            p = p[cut + 1 :].strip()
            if p.startswith("—"):
                p = p.lstrip("— ").strip()
        if p:
            lines.append(p)
    return lines
