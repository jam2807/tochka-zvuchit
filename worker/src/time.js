// Time grid helpers. The station lives in Minsk (UTC+3 all year round, no DST).
// All schedule boundaries are aligned to wall-clock ten-minute marks.

export const MINSK_OFFSET_SEC = 3 * 3600;
export const SEGMENT_SEC = 600;
export const CYCLE_SEC = 1800;

/**
 * Dayparts of the broadcast. Keep in sync with pipeline/prompts.py.
 */
export const DAYPARTS = {
  morning: {
    id: 'morning',
    title: 'Утро на Точке Звучит',
    short: 'Утро',
    description: 'Бодрый инди, ну-диско и мелодичный хаус, 110–122 BPM',
    bpm: [110, 122],
  },
  day: {
    id: 'day',
    title: 'День на Точке Звучит',
    short: 'День',
    description: 'Инди-электроника, альт-поп, синтвейв и лоу-фай, 95–115 BPM',
    bpm: [95, 115],
  },
  evening: {
    id: 'evening',
    title: 'Вечерний драйв',
    short: 'Вечер',
    description: 'Драйвовый саунд для дороги домой, 115–125 BPM',
    bpm: [115, 125],
  },
  attention: {
    id: 'attention',
    title: 'Точка внимания',
    short: 'Точка внимания',
    description: 'Спокойная музыка для вечера: инди, downtempo, лоу-фай',
    bpm: [82, 104],
  },
  night: {
    id: 'night',
    title: 'Ночная волна',
    short: 'Ночь',
    description: 'Эмбиент и лоу-фай до рассвета, 68–98 BPM',
    bpm: [68, 98],
  },
};

export const DAYPART_ORDER = ['morning', 'day', 'evening', 'attention', 'night'];

export function isValidDaypart(id) {
  return Object.prototype.hasOwnProperty.call(DAYPARTS, id);
}

/** Local (Minsk) hour 0..23 for an epoch second. */
export function minskHour(epochSec) {
  return Math.floor((Math.floor(epochSec) + MINSK_OFFSET_SEC) / 3600) % 24;
}

/** Local (Minsk) minute 0..59 for an epoch second. */
export function minskMinute(epochSec) {
  const m = Math.floor((Math.floor(epochSec) + MINSK_OFFSET_SEC) / 60) % 60;
  return m < 0 ? m + 60 : m;
}

/** Daypart id for the moment (based on the Minsk hour). */
export function daypartFor(epochSec) {
  const h = minskHour(epochSec);
  if (h >= 7 && h < 10) return 'morning';
  if (h >= 10 && h < 17) return 'day';
  if (h >= 17 && h < 20) return 'evening';
  if (h >= 20 && h < 23) return 'attention';
  return 'night';
}

/** Start of the ten-minute segment containing epochSec. */
export function segmentStartSec(epochSec) {
  return Math.floor(epochSec / SEGMENT_SEC) * SEGMENT_SEC;
}

export const ANALYSIS_FREQUENCIES = ['hourly', 'twice', 'off'];
export const ANALYSIS_FORMATS = ['dialogue', 'monologue'];

/**
 * Minutes (Minsk wall clock within an hour) reserved for the "Разбор" slot.
 *   hourly (default): :40
 *   twice:            :20 and :50
 *   off:              none
 */
export function analysisSlotsFor(settings = {}) {
  const frequency = settings?.analysis_frequency || settings?.frequency || 'hourly';
  if (frequency === 'off') return [];
  if (frequency === 'twice') return [20, 50];
  return [40];
}

export function analysisFormatFor(settings = {}) {
  const format = settings?.analysis_format || settings?.format || 'dialogue';
  return format === 'monologue' ? 'monologue' : 'dialogue';
}

/**
 * Which speech slot opens a segment that starts at segmentStart (aligned to 10 min).
 * Every ten-minute block opens with speech:
 *   :00 / :30 -> "digest"
 *   analysis minutes (default :40) -> "analysis"
 *   all other minutes (:10/:20/:30/:40/:50) -> "main"
 */
export function slotKindFor(segmentStart, analysisSlots = [40]) {
  const minute = minskMinute(segmentStart);
  if (Array.isArray(analysisSlots) && analysisSlots.includes(minute)) return 'analysis';
  const inCycle = minute % 30;
  if (inCycle === 0) return 'digest';
  return 'main';
}

export function slotLabel(slot) {
  if (slot === 'digest') return 'Дайджест';
  if (slot === 'main') return 'Главная тема';
  if (slot === 'analysis') return 'Разбор';
  return 'Музыка';
}

/** "ЧЧ:ММ" in Minsk for an epoch second. */
export function minskClock(epochSec) {
  const h = minskHour(epochSec);
  const m = minskMinute(epochSec);
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
}

/** Human date/time label in Minsk, e.g. "30 дек, 07:00". */
export function minskDateTimeLabel(epochSec) {
  const d = new Date((Math.floor(epochSec) + MINSK_OFFSET_SEC) * 1000);
  const months = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
  return `${d.getUTCDate()} ${months[d.getUTCMonth()]}, ${minskClock(epochSec)}`;
}

export function round3(x) {
  return Math.round(x * 1000) / 1000;
}
