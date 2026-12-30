"""Промпты и детерминированное планирование музыки для ACE-Step 1.5.

Музыка инструментальная (без вокала и текста), чтобы эфир оставался
русскоязычным. Пять частей суток повторяют сетку Worker.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date

DAYPART_ORDER = ("morning", "day", "evening", "attention", "night")


@dataclass(frozen=True)
class DaypartProfile:
    subtitle: str
    bpm_low: int
    bpm_high: int
    energy_low: float
    energy_high: float
    genres: tuple[str, ...]
    titles: tuple[str, ...]
    styles: tuple[str, ...]


PROFILES: dict[str, DaypartProfile] = {
    "morning": DaypartProfile(
        subtitle="Утро на Точке Звучит",
        bpm_low=112,
        bpm_high=122,
        energy_low=0.66,
        energy_high=0.80,
        genres=("indie electronic", "nu-disco"),
        titles=(
            "Первый луч", "Кофе на рассвете", "Новый день", "Солнце в окне",
            "Утренний маршрут", "Ясный старт", "Лёгкий шаг", "Город просыпается",
            "Тёплый свет", "Восход", "Бодрое утро", "Свежий воздух",
        ),
        styles=(
            "Upbeat instrumental indie electronic groove for a morning radio music bed, {bpm} BPM, warm analog synth arpeggios, crisp drum machine, clean electric guitar riffs, optimistic and bright",
            "Bright instrumental nu-disco and indie pop for a morning radio music bed, {bpm} BPM, funky bass line, shimmering synths, claps and light percussion, sunny and energizing",
            "Fresh instrumental melodic house for a morning radio music bed, {bpm} BPM, bouncy synth plucks, warm pads, soft four-on-the-floor kick, hopeful and clean",
            "Light instrumental synth-pop for a morning radio music bed, {bpm} BPM, sparkling arpeggios, tight drums, gentle guitar hooks, uplifting and airy",
        ),
    ),
    "day": DaypartProfile(
        subtitle="День на Точке Звучит",
        bpm_low=98,
        bpm_high=112,
        energy_low=0.54,
        energy_high=0.68,
        genres=("melodic house", "downtempo"),
        titles=(
            "Ровный ритм", "Дневной свет", "В рабочем темпе", "Городской полдень",
            "Ясная линия", "Между делами", "Точка опоры", "Спокойный ход",
            "В центре города", "Открытое окно", "Дневная волна", "Легко и точно",
        ),
        styles=(
            "Smooth instrumental melodic house for a daytime radio music bed, {bpm} BPM, warm deep bass, soft synth plucks, airy pads, steady groove, focused and easy",
            "Refined instrumental downtempo electronica for a daytime radio music bed, {bpm} BPM, mellow electric keys, subtle percussion, warm analog textures, calm and modern",
            "Clean instrumental indie dance for a daytime radio music bed, {bpm} BPM, hypnotic bassline, crisp hats, bright chord stabs, optimistic and breezy",
            "Laid-back instrumental nu-disco for a daytime radio music bed, {bpm} BPM, groovy guitar chops, round synth bass, smooth pads, elegant and light",
        ),
    ),
    "evening": DaypartProfile(
        subtitle="Вечерний драйв",
        bpm_low=116,
        bpm_high=124,
        energy_low=0.76,
        energy_high=0.88,
        genres=("synthwave", "indie dance"),
        titles=(
            "Вечерний драйв", "Огни города", "Дорога домой", "Закатный маршрут",
            "Пульс вечера", "Скорость света", "Тёплый асфальт", "Вдоль набережной",
            "Час пик", "Синий вечер", "Яркий финиш", "Вечерняя линия",
        ),
        styles=(
            "Driving instrumental synthwave for an evening drive radio music bed, {bpm} BPM, punchy analog bass, glowing arpeggios, tight drums, cinematic and energetic",
            "Energetic instrumental indie dance for an evening drive radio music bed, {bpm} BPM, funky bass, bright synth leads, crisp percussion, confident and uplifting",
            "Neon instrumental nu-disco for an evening drive radio music bed, {bpm} BPM, slapping bass line, disco guitar, shimmering strings, stylish and lively",
            "Uplifting instrumental melodic house for an evening drive radio music bed, {bpm} BPM, rolling bassline, warm chord progressions, bright plucks, forward motion",
        ),
    ),
    "attention": DaypartProfile(
        subtitle="Точка внимания",
        bpm_low=86,
        bpm_high=102,
        energy_low=0.40,
        energy_high=0.55,
        genres=("ambient pop", "downtempo"),
        titles=(
            "Точка внимания", "Тихий фокус", "Внутренний ритм", "Мягкий контур",
            "Пауза", "Спокойная мысль", "Ровное дыхание", "Глубина",
            "Тонкая настройка", "Без спешки", "Ясность", "Тишина внутри",
        ),
        styles=(
            "Calm instrumental ambient pop for a focused radio music bed, {bpm} BPM, soft piano keys, warm pads, gentle electronic pulse, spacious and attentive",
            "Minimal instrumental downtempo for a focused radio music bed, {bpm} BPM, muted kick, soft bass, glassy mallets, subtle textures, unhurried and clear",
            "Atmospheric instrumental chillout for a focused radio music bed, {bpm} BPM, warm analog pads, gentle guitar harmonics, sparse beat, introspective and balanced",
            "Gentle instrumental lo-fi electronica for a focused radio music bed, {bpm} BPM, dusty electric keys, soft tape warmth, light percussion, cozy and thoughtful",
        ),
    ),
    "night": DaypartProfile(
        subtitle="Ночная волна",
        bpm_low=72,
        bpm_high=94,
        energy_low=0.28,
        energy_high=0.45,
        genres=("ambient", "lo-fi"),
        titles=(
            "Ночная волна", "Огни не спят", "Полночный эфир", "Тёмное небо",
            "Тихий город", "Звёздная пыль", "Ночной дозор", "Сонный ритм",
            "Между строк", "Лунная дорога", "После полуночи", "Мягкий закат",
        ),
        styles=(
            "Dreamy instrumental ambient for a late-night radio music bed, {bpm} BPM, slow evolving pads, soft sub bass, distant bell tones, peaceful and nocturnal",
            "Mellow instrumental downtempo for a late-night radio music bed, {bpm} BPM, warm electric piano chords, brushed percussion, deep round bass, calm and sleepy",
            "Atmospheric instrumental lo-fi for a late-night radio music bed, {bpm} BPM, soft tape texture, gentle piano, muted drums, quiet and intimate",
            "Slow instrumental chillout for a late-night radio music bed, {bpm} BPM, lush pads, soft plucked synth, sparse rhythm, serene and starry",
        ),
    ),
}

KEYS = ("A minor", "C major", "D minor", "F major", "E minor", "G major", "B minor", "D major")
PROMPT_SUFFIX = (
    ", key of {key}, instrumental only, no vocals, no lyrics, no spoken word, "
    "clean radio-friendly mix, polished production, steady arrangement, no sudden loud intro"
)


def _hash_bytes(seed: str, length: int = 8) -> bytes:
    return hashlib.sha256(seed.encode("utf-8")).digest()[:length]


def _pick(seq, seed: str):
    # seq can be tuple/list; use digest bytes as an integer.
    value = int.from_bytes(_hash_bytes(seed, 4), "big")
    return seq[value % len(seq)]


def _frac(seed: str) -> float:
    return int.from_bytes(_hash_bytes(seed, 4), "big") / float(0xFFFFFFFF)


def default_daypart(day_iso: str) -> str:
    ordinal = date.fromisoformat(day_iso).toordinal()
    return DAYPART_ORDER[ordinal % len(DAYPART_ORDER)]


def expand_dayparts(dayparts: list[str] | tuple[str, ...] | str | None, day_iso: str) -> list[str]:
    """Разворачивает список частей суток; None/['all'] -> ['all'] для циклов."""
    if dayparts is None:
        return [default_daypart(day_iso)]
    if isinstance(dayparts, str):
        items = [p.strip().lower() for p in dayparts.replace(" ", ",").split(",") if p.strip()]
    else:
        items = [str(p).strip().lower() for p in dayparts if str(p).strip()]
    if not items:
        return [default_daypart(day_iso)]
    if "all" in items:
        return list(DAYPART_ORDER)
    out: list[str] = []
    for item in items:
        if item not in PROFILES:
            raise ValueError(f"Неизвестная часть суток: {item}")
        if item not in out:
            out.append(item)
    return out


def make_track_spec(
    daypart: str,
    *,
    day_iso: str,
    variant: int = 0,
    salt: str = "",
    duration: int = 150,
) -> dict:
    """Собирает детерминированное описание трека (без обращения к сети)."""
    if daypart not in PROFILES:
        raise ValueError(f"Неизвестная часть суток: {daypart}")
    if not (30 <= int(duration) <= 600):
        raise ValueError("Длительность трека должна быть в диапазоне 30..600 секунд")
    profile = PROFILES[daypart]
    compact_day = day_iso.replace("-", "")
    # Длительность входит в seed/id: трек с другой длительностью получит новый id
    # и никогда не перезапишет уже опубликованный immutable-файл.
    base_seed = f"{day_iso}|{daypart}|{variant}|{salt}|{int(duration)}"
    digest = _hash_bytes(base_seed, 8)

    bpm = profile.bpm_low + int.from_bytes(_hash_bytes(base_seed + "|bpm", 2), "big") % (
        profile.bpm_high - profile.bpm_low + 1
    )
    style = _pick(profile.styles, base_seed + "|style")
    title = _pick(profile.titles, base_seed + "|title")
    key = _pick(KEYS, base_seed + "|key")
    energy = round(profile.energy_low + _frac(base_seed + "|energy") * (profile.energy_high - profile.energy_low), 2)
    prompt = style.format(bpm=bpm) + PROMPT_SUFFIX.format(key=key)
    track_hash = _hash_bytes(base_seed + "|id", 4).hex()[:6]
    track_id = f"ace_{daypart}_{compact_day}_{track_hash}"
    return {
        "id": track_id,
        "daypart": daypart,
        "title": title,
        "subtitle": profile.subtitle,
        "bpm": int(bpm),
        "key": key,
        "genres": list(profile.genres),
        "energy": energy,
        "duration": int(duration),
        "prompt": prompt,
        "seed": int.from_bytes(digest, "big") % 2_000_000_000,
        "dayIso": day_iso,
        "variant": variant,
    }


def plan_tracks(
    *,
    day_iso: str,
    count: int | None = None,
    dayparts: list[str] | tuple[str, ...] | str | None = None,
    duration: int = 150,
    salt: str = "",
    auto_bootstrap: bool = False,
    existing_real_tracks: int = 0,
) -> list[dict]:
    """План генерации.

    - явный count + dayparts: count треков по кругу указанных частей суток;
    - auto_bootstrap при отсутствии count: если в библиотеке меньше 5 «настоящих»
      треков — по 2 на каждую часть суток (10), иначе 1 трек для части суток дня;
    - иначе 1 трек (или count) для выбранных частей суток.
    """
    if int(duration) < 30 or int(duration) > 600:
        raise ValueError("duration вне 30..600")
    if count is not None and int(count) < 1:
        raise ValueError("count должен быть >= 1")
    if count is not None and int(count) > 30:
        raise ValueError("За один запуск не больше 30 треков")

    if count is None and auto_bootstrap and existing_real_tracks < 5:
        selected = list(DAYPART_ORDER)
        total = len(selected) * 2
    elif count is None and dayparts is None:
        selected = [default_daypart(day_iso)]
        total = 1
    elif count is None:
        selected = expand_dayparts(dayparts, day_iso)
        total = len(selected)
    else:
        total = int(count)
        if dayparts is None:
            # count без dayparts: распределяем по всем частям суток по кругу,
            # начиная с части суток сегодняшнего дня.
            start = DAYPART_ORDER.index(default_daypart(day_iso))
            rotated = list(DAYPART_ORDER[start:]) + list(DAYPART_ORDER[:start])
            selected = rotated
        else:
            selected = expand_dayparts(dayparts, day_iso)

    # variant — сколько треков этой части суток уже запланировано в этом запуске.
    seen: dict[str, int] = {}
    specs: list[dict] = []
    for i in range(total):
        daypart = selected[i % len(selected)]
        variant = seen.get(daypart, 0)
        seen[daypart] = variant + 1
        specs.append(
            make_track_spec(
                daypart,
                day_iso=day_iso,
                variant=variant,
                salt=salt,
                duration=int(duration),
            )
        )
    return specs
