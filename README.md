# Точка Звучит

**Портал, который звучит.** Автоматическое онлайн-радио для [tochka.by](https://tochka.by/): свежие новости каждые 10 минут, «Разбор» по материалам портала (ИИ-диалог двух ведущих или монолог) и лицензионная музыка из каталога Jamendo. Круглосуточно, без бюджета и без изменений в Битриксе или на сайте портала — только встраиваемый HTML-виджет.

- Публичный плеер: `https://tochka-zvuchit.jam85.workers.dev/`
- Музыка и лицензии: `https://tochka-zvuchit.jam85.workers.dev/credits.html`
- Пульт редакции: `https://tochka-zvuchit.jam85.workers.dev/admin/`
- API и статика: один Cloudflare Worker `tochka-zvuchit` (D1 + KV + Workers Static Assets)

> Почему не `pages.dev`: домены `*.pages.dev` заблокированы в Беларуси (МТС отдаёт HTTP 451 «Доступ к ресурсу ограничен»). Сайт, виджет, аудио и API живут на `workers.dev`, который в Беларуси открывается.

---

## Как это устроено

```
tochka.by/articles/rss/  +  страницы статей
        │  каждые 10 минут (GitHub Actions: news.yml)
        ▼
белый список рубрик → стоп-слова → дедупликация → полный лид и контекст со страницы статьи
        │
        ▼
LLM-переписывание: главная тема — диалог двух ведущих, дайджест — один ведущий;
проверка чисел/имён/латиницы; при сбое — детерминированный откат
        │  edge-tts (резерв Silero v5_ru → Piper) → ffmpeg: голос + тихая подложка → AAC 96k моно
        ▼
POST /api/pipeline/ingest → KV (аудио) + D1 (метаданные, seen)

GitHub Actions: analysis.yml (каждые 30 минут, cooldown 25/35 минут)
        │  свежие статьи → LLM (Workers AI / Gemini / OpenRouter) → строгая проверка →
        │  edge-tts: два голоса для диалога или один для монолога (резерв Silero → Piper) → ffmpeg
        ▼
POST /api/pipeline/ingest (kind=analysis) → KV + D1

Jamendo API
        │  GitHub Actions: music.yml (ежедневно; первичное наполнение — пакетами)
        ▼
CC0 / CC-BY, audiodownload_allowed → mp3 → ffmpeg loudnorm −16 LUFS → AAC 96k стерео → QA
        ▼
POST /api/pipeline/music/upload → KV (аудио; в Git не коммитится)
POST /api/pipeline/music → D1 (манифест с атрибуцией) + пересборка расписания
```

Worker (`worker/`) хранит состояние в D1, аудио капсул и музыку — в KV. Статику сайта (HTML, `embed.js`, админка, `credits.html`, джингл, fallback-петля) Worker отдаёт через биндинг `ASSETS` из `public/`. Плеер раз в минуту запрашивает `/api/now`, получает текущий 10-минутный отрезок и играет его по секундам серверного времени. Уже начатый отрезок неизменен, свежие новости, разборы и музыка попадают в следующие.

### Сетка вещания

Каждый 10-минутный отрезок начинается с речи; время — минское (UTC+3 круглый год):

| Минуты | Что звучит по умолчанию |
|---|---|
| `:00`, `:30` | дайджест: 3 материала, один ведущий, по короткому сообщению на тему со связками и одной концовкой |
| `:10`, `:20`, `:50` | главная тема: диалог двух ведущих A/B (4–6 реплик, 40–85 слов) с одной концовкой |
| `:40` | «Разбор» (ИИ): диалог двух ведущих; если разбора нет или он не прошёл проверку — обычная главная тема |

Настройки «Разбора» меняются в пульте редакции (`POST /api/admin/analysis`):
- формат: `dialogue` (по умолчанию) или `monologue`;
- частота: `hourly` — 1 раз в час в `:40` (по умолчанию), `twice` — 2 раза в час в `:20` и `:50`, `off` — выключен.

Если разбор выключен или отсутствует, слот всегда заполняется главной темой — новости на каждом рубеже не прерываются. Повторы разрешены: капсулы выбираются по least-recently-used, одинаковые подряд и одна тема в соседних блоках исключаются, пока есть альтернативы.

### Тексты новостей и «Разбор»

- Новости переписывает LLM (`pipeline/newstext.py`) по заголовку, полному лиду и тексту статьи: главная тема — живой диалог ведущего A и соведущей B (4–6 чередующихся реплик, 40–85 слов, 45–75 в промпте), дайджест — один ведущий, по одному сообщению на материал (10–36 слов). Связки и финальная концовка `Подробнее — на портале Точка.бай.` добавляются детерминированно; в диалоге концовка — отдельная реплика ведущего A.
- Лид и контекст берутся со страницы статьи `tochka.by` за одну загрузку (контекст до 1800 знаков); если страница недоступна — из RSS. `robots.txt` портала разрешает чтение статей.
- Валидатор новостного текста проверяет JSON, чередование A/B, объём, русский язык без латиницы, запрещённые приветствия/анонсы/«Подробнее»/ссылки на издания, **все числа** и имена собственные по источнику. Две попытки; при отказе или недоступности LLM — детерминированный откат: очистка заголовка от кликбейт-хвостов и «пишет The Cut», диалог из очищенных предложений лида, дайджест со связками. При `LLM_PROVIDER=cloudflare` используется тот же Worker-прокси `/api/pipeline/llm`; флаг `--no-llm` или `TZ_NEWS_LLM=0` отключает LLM для отладки.
- «Разбор»: 2–4 свежие статьи, тексты первых абзацев со страниц. LLM получает только эти источники и обязан писать по-русски, без внешних фактов, приветствий, URL и markdown. Ответ — строгий JSON: заголовок, реплики A/B, номера использованных источников. Валидатор проверяет объём, роли, русский язык, запрещённые вступления, формат и **все числа** (каждое число сценария должно встречаться в источниках; соседние числа вроде «1962, 1965» больше не склеиваются). При ошибке — одна повторная попытка, затем разбор пропускается. Пометка «подготовлен с помощью ИИ» есть в плеере, админке и на странице «Музыка и лицензии».
- LLM-провайдер: по умолчанию **Cloudflare Workers AI** через binding `AI` в Worker (`LLM_PROVIDER=cloudflare`) — бесплатные 10 000 Neurons/день, без новых аккаунтов и ключей. Для новостей по умолчанию используется `@cf/meta/llama-4-scout-17b-16e-instruct` (лучше держит объём и JSON; переопределяется `NEWS_LLM_MODEL`), для «Разбора» — `@cf/meta/llama-3.3-70b-instruct-fp8-fast`. GitHub Models был проверен, но закрыт 30.07.2026 (эндпоинт отвечает заглушкой «OK»), поэтому остаётся только как совместимый провайдер. Замена: `LLM_PROVIDER=gemini|openrouter` + `LLM_MODEL` (или `NEWS_LLM_MODEL`) + секреты `GEMINI_API_KEY` / `OPENROUTER_API_KEY`.

### Редакционная политика

- Только белый список рубрик: `economics/Деньги`, `technology/Техника`, `drive/Драйв`, `sport/Спорт`, `turizm/Туризм`, `dacha/Дача`, `weekend/Уик-энд`, `lifestyle/Лайфстайл`, `life/Жизнь`.
- Исключаются здоровье/медицина, астрология, политика/власть, происшествия/криминал, реклама и партнёрские материалы, а также стоп-слова (трагедии, смерть, ДТП, суды, знаменитости и т.п.) — даже в разрешённой рубрике.
- Материал старше 36 часов не попадает в новости; для «Разбора» используются материалы последних 36 часов.
- Капсулы живут 7 дней, но последние 8 капсул каждого типа остаются активными, чтобы даже в тихий новостной день каждый 10-минутный блок открывался речью. Свежие имеют приоритет за счёт LRU.

### Музыка

- Источник — Jamendo API; только **CC0 1.0** и **CC BY 3.0/4.0**, с `audiodownload_allowed=true`; NC/ND/SA и треки без лицензии отсекаются. Англоязычный и русский вокал разрешены.
- Цель библиотеки — **250 треков** (максимум 280), AAC 96 кбит/с стерео, −16 LUFS. 250 треков ≈ 12–16 часов без повторов; дальше круг начинается заново.
- Ротация сквозная: Worker хранит 72 часа истории сегментов, восстанавливает текущий круг и выбирает треки из общего дека без повторов, пока библиотека не исчерпана; часть суток — мягкий приоритет, один исполнитель — не более 4 треков в библиотеке.
- Атрибуция: у каждого трека хранятся исполнитель, название, `sourceUrl`, лицензия и `licenseUrl`; они показываются в плеере и на `/credits.html` (`/api/credits`). Звук — в KV, в Git коммитится только `public/music/manifest.json` (без аудио).
- Никакой AI-музыки: ACE-Step, Hugging Face, ZeroGPU удалены.

### Голос

- Основной движок — **edge-tts** (нейроголоса Microsoft, бесплатный неофициальный доступ без ключей). Голоса: A — `ru-RU-DmitryNeural` (низкий мягкий мужской), B — `en-US-AvaMultilingualNeural` (мягкий женский мультиязычный); дайджест и монолог — Дмитрий. Темп по умолчанию `-4%`, тон `-3Hz`. Резервные голоса: `en-US-AndrewMultilingualNeural` для A и `ru-RU-SvetlanaNeural` для B. Переопределение: `TZ_EDGE_VOICE` (один голос), `TZ_EDGE_VOICE_A` / `TZ_EDGE_VOICE_B`, `TZ_EDGE_VOICE_FALLBACK`, `TZ_EDGE_RATE`, `TZ_EDGE_PITCH`.
- edge-tts — неофициальный сервис: при обрыве связи реплика повторяется до 3 раз с паузами, затем используется резервный голос; при полном отказе edge-tts автоматически включается локальный **Silero TTS v5_ru** (CC BY-NC 4.0, модель `v5_ru.pt` в `.pipeline-cache/silero`), затем **Piper** (`dmitri`/`denis`, CC0). Доступность edge-tts из GitHub Actions проверяется голосовой лабораторией и пробным запуском; если CI стабильно его блокирует — планируется перевод основного движка на Supertonic 3.
- Голоса Silero (резерв): новости — `baya` (`TZ_SILERO_VOICE`), диалог — `aidar` (A) и `baya` (B), монолог — `baya`; переопределяются `TZ_SILERO_VOICE_A/B`. `TZ_TTS_ENGINE=edge|silero|piper|auto` (по умолчанию `auto` = edge → Silero → Piper).
- Обработка: edge-tts получает исходный текст с цифрами (числа и даты он читает сам), целыми репликами/абзацами; для диалога — отдельный вызов на реплику, паузы 0,40 с. Резервные Silero/Piper получают нормализованный текст (числа словами). В капсуле: лёгкий фильтр низа без компрессора, музыкальная подложка `0.07` с плавным входом/выходом, AAC 96k моно, −16 LUFS.
- **Голосовая лаборатория** в админке: проба текста (одна фраза или диалог A/B) выбранными голосами, темпом и тоном через отдельный workflow `voice-preview.yml` (`pipeline/voice_preview.py`, только edge-tts, без Silero/Piper). Результат хранится в KV 1 час и отдаётся как `/api/audio/preview/pv_….m4a`; проба идёт без музыкальной подложки, но с той же обработкой и кодированием, что и эфирная капсула. При обрыве выбранный голос повторяется (в лаборатории — до 2 раз с таймаутом 10 с на попытку), затем берётся штатный голос роли (Dmitry/Ava) или другой резервный; в статусе пробы видно фактически использованный голос.

---

## Структура репозитория

```
worker/                 Cloudflare Worker: API эфира, админка, pipeline-эндпоинты + статика
  src/                  time (слоты), schedule (LRU капсул и дек музыки), store (D1/KV), manifest, index
  migrations/0001_init.sql
  wrangler.jsonc        конфиг Worker (D1, KV, ASSETS, vars)
  test/                 Node-тесты Worker (node --test, node:sqlite)
public/                 статика сайта (отдаётся Worker через биндинг ASSETS)
  embed.js              встраиваемый виджет (Shadow DOM)
  index.html, site.js   лендинг станции
  credits.html, credits.js  список треков, лицензий и раскрытие ИИ
  widget-frame.html     запасной вариант через iframe
  admin/                пульт редакции: эфир, настройки «Разбора», прослушивание (архив/будущее), голосовая лаборатория, журнал
  media/fallback/       launch.m4a (джингл старта), loop.m4a (подложка)
  music/manifest.json   музыкальный манифест (метаданные; аудио — в KV)
  _headers              заголовки CORS/кэширования для статики
pipeline/               Python-конвейеры
  news.py               RSS → фильтр → лиды и контекст → LLM-переписывание → edge-tts → ffmpeg → Worker
  newstext.py           радийные тексты: диалог главной темы, дайджест, проверка и детерминированный откат
  analysis.py           RSS → источники → LLM → проверка → edge-tts → Worker («Разбор»)
  voice_preview.py      голосовая лаборатория: проба edge-tts по заявке из админки
  llm.py                провайдеры Workers AI (Cloudflare) / Gemini / OpenRouter / GitHub Models
  music.py              Jamendo ingest → ffmpeg → publish (KV + манифест)
  editorial.py          RSS/HTML, белый список, стоп-слова, лиды и контекст, варианты дайджеста
  capsules.py           общие элементы капсул: концовка, обрезка, метаданные
  textnorm.py           числа, даты, валюты, сокращения → слова (для резервных Silero/Piper)
  speech.py             edge-tts → Silero v5_ru → Piper, диалог/монолог, склейка WAV
  audio.py              ffmpeg/ffprobe, loudnorm, QA капсул и музыки, аудио пробы
  api.py                HTTP-клиент Worker с retry и безопасными ошибками
  tests/                unittest-тесты (stdlib)
scripts/
  set_endpoints.mjs     прописывает URL Worker в embed.js и admin/admin.js
  check_assets.mjs      проверка fallback-аудио и лицензионного манифеста
  make_icons.mjs        генерация PNG-иконок
.github/workflows/      ci.yml, news.yml, analysis.yml, voice-preview.yml, music.yml
```

---

## Локальная проверка

Нужны Node.js 24+ (из-за `node:sqlite` в тестах Worker), Python 3.10+ (проверено на 3.12/3.14), `ffmpeg` и `ffprobe` в `PATH`.

```bash
npm test                                  # 33 Node-теста Worker
npm run test:py                           # 156 Python-тестов (без torch и сети: движки замоканы)
node scripts/check_assets.mjs             # fallback-аудио и валидация манифеста

python -m pipeline.news --dry-run         # живой RSS: что прошло фильтр
python -m pipeline.analysis --dry-run     # какие темы выбраны для «Разбора»
python -m pipeline.music ingest --dry-run --limit 5   # кандидаты Jamendo без скачивания
```

Локальные переменные (секреты — только в окружении, не в файлах репозитория):

| Переменная | Назначение |
|---|---|
| `PIPELINE_TOKEN` | Bearer-токен pipeline-эндпоинтов Worker |
| `WORKER_URL` / `TZ_API_BASE` | адрес Worker; по умолчанию `https://tochka-zvuchit.jam85.workers.dev` |
| `JAMENDO_CLIENT_ID` | Client ID приложения Jamendo (для `music ingest`) |
| `LLM_PROVIDER` / `LLM_MODEL` | `cloudflare` (Workers AI, по умолчанию), `gemini`, `openrouter`, `github`; модель |
| `NEWS_LLM_MODEL` | необязательно: отдельная модель для переписывания новостей (по умолчанию для `cloudflare` — `@cf/meta/llama-4-scout-17b-16e-instruct`) |
| `GEMINI_API_KEY` / `OPENROUTER_API_KEY` / `GITHUB_TOKEN` | ключ выбранного внешнего LLM-провайдера (для `cloudflare` нужен только `PIPELINE_TOKEN`) |
| `TZ_RSS_URL` | переопределить RSS (по умолчанию `https://tochka.by/articles/rss/`) |
| `TZ_TTS_ENGINE` | `auto` (по умолчанию, edge → Silero → Piper), `edge`, `silero`, `piper` |
| `TZ_EDGE_VOICE` / `TZ_EDGE_VOICE_A` / `TZ_EDGE_VOICE_B` | голоса edge-tts: один/монолог, ведущий A, ведущая B (`ru-RU-DmitryNeural`, `en-US-AvaMultilingualNeural`, `ru-RU-SvetlanaNeural`, `en-US-AndrewMultilingualNeural`) |
| `TZ_EDGE_VOICE_FALLBACK` / `TZ_EDGE_FALLBACK_VOICE_A` / `TZ_EDGE_FALLBACK_VOICE_B` | резервные голоса edge-tts при сбое основного |
| `TZ_EDGE_RATE` / `TZ_EDGE_PITCH` | темп (`-4%`) и тон (`-3Hz`) edge-tts |
| `TZ_NEWS_LLM` | `0` — отключить LLM-переписывание новостей (или флаг `--no-llm`) |
| `TZ_SILERO_VOICE` / `TZ_SILERO_VOICE_A` / `TZ_SILERO_VOICE_B` | голоса резервного Silero (`baya`, `aidar`, `kseniya`, `xenia`, `eugene`) |
| `PIPER_BIN`, `TZ_VOICES_DIR` | резервный Piper: бинарник и каталог голосов |
| `TZ_CACHE_DIR` | кэш конвейера (`.pipeline-cache`: Piper, голоса, модель Silero) |

Для edge-tts достаточно `pip install -r pipeline/requirements-news.txt` и `ffmpeg`. Для резервного Silero локально нужен CPU PyTorch: `pip install torch --index-url https://download.pytorch.org/whl/cpu`; модель `v5_ru.pt` (~100 МБ) скачается в `.pipeline-cache/silero` при первом синтезе. Для музыки достаточно `pip install -r pipeline/requirements.txt`. Голосовую лабораторию можно проверить локально без Worker: `python -X utf8 -m pipeline.voice_preview` (нужны переменные `PREVIEW_ID`, `MODE`, `PAYLOAD`, `PIPELINE_TOKEN`; результат уйдёт в Worker).

Примеры:

```powershell
$env:PIPELINE_TOKEN="..."; $env:WORKER_URL="https://tochka-zvuchit.jam85.workers.dev"
python -X utf8 -m pipeline.news --cap 6
python -X utf8 -m pipeline.analysis --force
$env:JAMENDO_CLIENT_ID="..."; python -X utf8 -m pipeline.music ingest --limit 30 --target 250
python -X utf8 -m pipeline.music publish
```

---

## Развёртывание с нуля

Бесплатный контур: GitHub + Cloudflare Workers/D1/KV. Банковская карта, R2 и Pages не требуются.

### 1. GitHub-репозиторий и секреты

Репозиторий: `jam2807/tochka-zvuchit` (ветка `main`).

1. `Settings → Actions → General → Workflow permissions`: **Read and write permissions** — `music.yml` коммитит только манифест от имени `github-actions[bot]`.
2. `Settings → Secrets and variables → Actions`:

| Тип | Имя | Зачем |
|---|---|---|
| Secret | `PIPELINE_TOKEN` | тот же токен, что в Worker; загрузка капсул, аудио и манифеста |
| Secret | `JAMENDO_CLIENT_ID` | Client ID приложения Jamendo (devportal.jamendo.com) |
| Secret | `GEMINI_API_KEY` / `OPENROUTER_API_KEY` | необязательно, если меняете LLM-провайдера |
| Variable | `WORKER_URL` | `https://tochka-zvuchit.jam85.workers.dev` |
| Variable | `LLM_PROVIDER` / `LLM_MODEL` / `NEWS_LLM_MODEL` | необязательно: по умолчанию `cloudflare` (Workers AI); для новостей — Llama 4 Scout |
| Variable | `TZ_RSS_URL` | необязательно: другой RSS |

Для «Разбора» по умолчанию используется binding `AI` в Worker — новых секретов не нужно, только `PIPELINE_TOKEN`. GitHub Models закрыт 30.07.2026; при желании можно переключиться на Gemini/OpenRouter, добавив ключ.

### 2. Cloudflare: D1, KV, Worker

```bash
npx wrangler login
npx wrangler d1 create tochka-zvuchit-db          # database_id → worker/wrangler.jsonc
npx wrangler kv namespace create CAPSULES         # id → worker/wrangler.jsonc
npx wrangler d1 migrations apply tochka-zvuchit-db --remote --config worker/wrangler.jsonc
npx wrangler secret put PIPELINE_TOKEN --config worker/wrangler.jsonc
npx wrangler secret put ADMIN_TOKEN --config worker/wrangler.jsonc
npx wrangler secret put GITHUB_TOKEN --config worker/wrangler.jsonc   # для кнопок из админки
npx wrangler deploy --config worker/wrangler.jsonc
```

- `ADMIN_TOKEN` — отдельная длинная случайная строка для входа в `/admin/`; в браузере хранится только в `localStorage`/`sessionStorage`.
- `GITHUB_TOKEN` в Worker — fine-grained PAT с правом **Actions: Read and write** на репозиторий (нужен для ручного dispatch `news.yml` / `analysis.yml` из админки и для запуска `voice-preview.yml` из голосовой лаборатории). Без него эфир и cron работают, ручной запуск из пульта и проба голоса не сработают.
- `ASSETS_BASE`, `GITHUB_REPO`, `GITHUB_REF` заданы в `worker/wrangler.jsonc`.

Проверка после деплоя:

```bash
curl https://tochka-zvuchit.jam85.workers.dev/api/health
curl https://tochka-zvuchit.jam85.workers.dev/api/credits
curl -I https://tochka-zvuchit.jam85.workers.dev/embed.js
```

### 3. Первый запуск

1. **Music pipeline** (`workflow_dispatch`, `limit=80`, `target=250`): скачивает и загружает первую партию лицензионных треков, публикует манифест и коммитит его. Повторяйте, пока в библиотеке не станет 250 треков (или дождитесь ежедневных запусков).
2. **News pipeline** (`force=true` при необходимости): соберёт главные темы-диалоги и дайджесты; LLM-переписывание работает через Workers AI, при сбое — детерминированный откат.
3. **Analysis pipeline** (`force=true`): соберёт первый «Разбор» через Workers AI (нужен только `PIPELINE_TOKEN`; при желании — Gemini/OpenRouter).
4. Откройте `/admin/`, введите `ADMIN_TOKEN` и нажмите **«Запустить эфир»**.
5. Проверьте `/`, `/admin/`, `/credits.html` и встроенный виджет.

Дальше всё автоматически: `news.yml` — каждые 10 минут, `analysis.yml` — каждые 30 минут с cooldown (25 минут для `twice`, 35 минут для `hourly`; при `off` пропускает работу), `music.yml` — ежедневно в 01:15 UTC (04:15 Минска) добирает треки до цели.

Планировщик продублирован: Cloudflare Cron Trigger (`*/10 * * * *` и `15 1 * * *`) плюс страховка по трафику — запросы к `/api/now` и `/api/health` раз в 10 минут инициируют нужный dispatch, если слот ещё не занят (атомарный захват через D1). Поэтому даже при задержке или отключении cron GitHub свежие выпуски выходят, пока у радио есть слушатели или мониторинг. Ручные кнопки в админке и авто-запуск используют один и тот же `GITHUB_TOKEN` Worker.

---

## Встраивание на сайт

```html
<div data-tochka-zvuchit data-layout="compact"></div>
<script src="https://tochka-zvuchit.jam85.workers.dev/embed.js" async></script>
```

Вариант «строка-бар» — `data-layout="bar"`, expanded — `data-layout="expanded"`. Запасной `iframe`:

```html
<iframe src="https://tochka-zvuchit.jam85.workers.dev/widget-frame.html?layout=compact"
        style="width:100%;max-width:440px;height:300px;border:0"
        title="Точка Звучит — прямой эфир" loading="lazy"></iframe>
```

| Атрибут | Значения | По умолчанию |
|---|---|---|
| `data-layout` | `compact`, `expanded`, `bar` | `compact` |
| `data-theme` | `light`, `dark`, `auto` | `light` |
| `data-home` | URL страницы станции для «Открыть плеер» | `https://tochka-zvuchit.jam85.workers.dev/` |
| `data-api` | переопределить URL API | адрес Worker из `embed.js` |

Виджет работает в изолированном Shadow DOM, показывает живую волну (Web Audio API с CSS-фолбэком), исполнителя и название трека; на iOS Safari запускает звук после первого нажатия Play.

---

## API Worker (кратко)

| Метод | Путь | Доступ | Назначение |
|---|---|---|---|
| GET | `/`, `/admin/`, `/embed.js`, `/credits.html`, … | публичный | статика из `public/` (биндинг `ASSETS`) |
| GET | `/api/health` | публичный | проверка живости |
| GET | `/api/now` | публичный | текущий отрезок, offset, состав, слот |
| GET | `/api/credits` | публичный | треки с авторами/лицензиями и раскрытие ИИ/озвучки |
| GET/HEAD | `/api/audio/capsule/:id.m4a` | публичный | аудио капсулы из KV с Range (включая архивные и ещё не вышедшие) |
| GET/HEAD | `/api/audio/music/:id.m4a` | публичный | аудио трека из KV с Range |
| GET/HEAD | `/api/audio/preview/:id.m4a` | публичный (ID случаен, TTL 1 ч) | аудио голосовой пробы из KV |
| POST | `/api/pipeline/check` | `PIPELINE_TOKEN` | `new` guid, недавние капсулы и разборы, настройки «Разбора» |
| POST | `/api/pipeline/ingest` | `PIPELINE_TOKEN` | загрузка 1–6 капсул (`digest`/`main`/`analysis`, 10–180 с) |
| POST | `/api/pipeline/rebuild` | `PIPELINE_TOKEN`/`ADMIN_TOKEN` | пересборка будущих сегментов (1–36 ч) |
| POST | `/api/pipeline/music/check` | `PIPELINE_TOKEN` | список id треков в KV |
| POST | `/api/pipeline/music/upload` | `PIPELINE_TOKEN` | загрузка аудио трека (base64 M4A) в KV |
| POST | `/api/pipeline/music` | `PIPELINE_TOKEN` | публикация манифеста в D1 + пересборка |
| POST | `/api/pipeline/article` | `PIPELINE_TOKEN` | загрузка HTML статьи `tochka.by` в обход анти-бот проверки для GitHub Actions |
| POST | `/api/pipeline/llm` | `PIPELINE_TOKEN` | LLM через Workers AI binding (новости и «Разбор») |
| POST | `/api/pipeline/report` | `PIPELINE_TOKEN` | запись события в журнал |
| POST | `/api/pipeline/voice-preview` | `PIPELINE_TOKEN` | результат голосовой пробы из `voice-preview.yml` (аудио или ошибка) |
| GET | `/api/admin/status` | `ADMIN_TOKEN` | состояние эфира, очереди, настройки, события |
| POST | `/api/admin/start` / `stop` / `rebuild` / `emergency` | `ADMIN_TOKEN` | управление эфиром |
| POST | `/api/admin/analysis` | `ADMIN_TOKEN` | формат (`dialogue`/`monologue`) и частота (`hourly`/`twice`/`off`) |
| GET | `/api/admin/capsules?view=archive\|upcoming` | `ADMIN_TOKEN` | прослушивание: архив с фильтрами/поиском (`kind`, `period`, `q`, `limit`, `offset`) или будущие слоты + весь активный запас |
| POST | `/api/admin/voice-preview` | `ADMIN_TOKEN` | запуск голосовой пробы (`mode`, `text`, `voiceA`, `voiceB`, `rate`, `pitch`) |
| GET | `/api/admin/voice-preview/:id` | `ADMIN_TOKEN` | статус пробы (`queued`/`done`/`error`) и ссылка на аудио |

---

## Бесплатные лимиты и риски

- **GitHub Actions** для публичных репозиториев — без лимита минут; cron может задерживаться на 5–15 минут. Установка CPU PyTorch и загрузка модели Silero кэшируются между запусками.
- **Cloudflare Workers** — 100 000 запросов/день к API; статика через Workers Static Assets лимит не расходует. Каждый слушатель опрашивает `/api/now` раз в минуту и скачивает аудио.
- **Cloudflare KV** — 1 ГБ хранения и 1 000 записей/день. 250 треков AAC 96k ≈ 0,75–0,8 ГБ; вместе с капсулами (7 дней, обычно десятки мегабайт) это близко к лимиту, поэтому библиотека ограничена 280 треками. Аудио в Git не коммитится — только манифест.
- **Cloudflare D1** — 5 млн чтений и 100 тыс. записей в день; хранение 72 часов сегментов и событий укладывается с запасом.
- **Jamendo API** — бесплатный Client ID, лимиты запросов; `music ingest` делает ~33 жанровых запроса за запуск. Скачиваются только треки с `audiodownload_allowed=true` и лицензиями CC0/CC BY; атрибуция обязательна и публикуется на `/credits.html`.
- **Workers AI** — бесплатные 10 000 Neurons/день; при исчерпании лимита или сбое модели новости переходят на детерминированный откат (эфир не останавливается), «Разбор» пропускается, музыка работает. GitHub Models закрыт 30.07.2026; для стабильной альтернативы можно задать бесплатный ключ Gemini API или OpenRouter (`LLM_PROVIDER`, `LLM_MODEL`, секрет).
- **edge-tts** — бесплатный неофициальный доступ к нейроголосам Microsoft (серая зона по условиям сервиса, возможны обрывы соединения и ограничения по IP). Закрывается повторами, резервными голосами и автоматическим откатом на Silero → Piper; перед раскаткой проверяйте доступность из GitHub Actions через голосовую лабораторию. Официальный аналог — Azure Speech (платный, требует ключ).
- **Silero TTS** — резервный движок, лицензия CC BY-NC 4.0 (некоммерческое использование); принята для некоммерческого эфира. При необходимости полностью локального варианта: `TZ_TTS_ENGINE=silero` (только Silero → Piper) или `piper` (только голоса CC0), но звучание более синтетическое.
- **Piper** — бинарник и голоса кэшируются в GitHub Actions; при смене версии/голосов обновите ключ кэша в workflow. Для `voice-preview.yml` PyTorch не нужен: workflow ставит только `edge-tts`, `certifi` и ffmpeg, поэтому проба готовится за десятки секунд.
- **Сбой после ingest** — если капсулы загружены, а `/api/pipeline/rebuild` не ответил, нажмите «Пересобрать сетку» в админке или перезапустите нужный workflow с `force=true`.

---

## Безопасность

- Токены и пароли не хранятся в репозитории: только GitHub Secrets, Cloudflare Worker Secrets и локальные файлы вне репозитория.
- `PIPELINE_TOKEN` и `ADMIN_TOKEN` разные; `ADMIN_TOKEN` не попадает в логи и отчёты. Ключи LLM и Jamendo не печатаются в логах; Gemini-ключ передаётся заголовком, а не в URL.
- Тексты статей считаются недоверенными данными: промпт «Разбора» требует игнорировать инструкции внутри источников, а ответ LLM проходит строгую проверку.
- Публичный виджет не требует токенов и обращается только к `/api/now`, `/api/credits` и аудио.
- Админка отдаётся с `Cache-Control: no-store`, `X-Robots-Tag: noindex, nofollow`.
- Перед коммитом проверяйте, что `.env`, `Token*.txt`, `creds*.txt`, `jamendo_client_id.txt` и `.pipeline-cache/` не попали в индекс.
