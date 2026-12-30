# Точка Звучит

**Портал, который звучит.** Автоматическое онлайн-радио для [tochka.by](https://tochka.by/): новости портала и инструментальная музыка, сгенерированная нейросетью ACE-Step 1.5. Круглосуточно, полностью на русском, без бюджета и без изменений в Битриксе или на сайте портала — только встраиваемый HTML-виджет.

- Публичный плеер: `https://tochka-zvuchit.jam85.workers.dev/`
- Пульт редакции: `https://tochka-zvuchit.jam85.workers.dev/admin/`
- API и статика: один Cloudflare Worker `tochka-zvuchit` (D1 + KV + Workers Static Assets)

> Почему не `pages.dev`: домены `*.pages.dev` заблокированы в Беларуси (МТС отдаёт заглушку «Доступ к ресурсу ограничен», HTTP 451). Поэтому сайт, виджет, аудио и API живут на `workers.dev`, который в Беларуси открывается. При появлении своего домена Worker можно перенести на него без изменения кода.

---

## Как это устроено

```
tochka.by/articles/rss/
        │  каждые 10 минут (GitHub Actions: news.yml)
        ▼
белый список рубрик → стоп-слова → дедупликация → шаблонный текст
        │
        ▼
Piper TTS (dmitri, запасной denis) → ffmpeg: голос + тихая подложка → AAC 64k моно
        │  POST /api/pipeline/ingest → KV (аудио) + D1 (метаданные, seen)
        ▼
POST /api/pipeline/rebuild → Worker пересобирает будущие 10-минутные отрезки

ACE-Step 1.5 на Hugging Face Space
        │  раз в сутки (GitHub Actions: music.yml)
        ▼
FLAC → ffmpeg: loudnorm −16 LUFS → AAC 96k стерео → коммит в репозиторий (резервная копия)
        │  python -m pipeline.music publish
        ▼
POST /api/pipeline/music/upload → KV Worker (аудио трека)
POST /api/pipeline/music       → D1 (манифест) + пересборка расписания
```

Worker (`worker/`) хранит состояние в D1, аудио новостных капсул и музыку — в KV. Статику сайта (HTML, `embed.js`, админка, джингл, fallback-петля) Worker отдаёт через биндинг `ASSETS` из каталога `public/`. Плеер раз в минуту запрашивает `/api/now`, получает текущий 10-минутный отрезок и играет его по секундам серверного времени. Уже начатый отрезок неизменен, свежие новости попадают в следующие окна; при сбое всегда остаётся музыкальная подложка.

### Сетка вещания

Цикл 30 минут, время — минское (UTC+3 круглый год):

| Минуты | Что звучит |
|---|---|
| `:00`, `:30` | дайджест (до 4 материалов, приоритет разнообразию рубрик) + музыка |
| `:10`, `:40` | главная тема (самый свежий новый материал) + музыка |
| `:20`, `:50` | только музыка |

Части суток (совпадают в Worker и конвейере):

| Часть суток | Время (Минск) | Настроение | BPM |
|---|---|---|---|
| `morning` | 07:00–10:00 | бодрое утро | 112–122 |
| `day` | 10:00–17:00 | ровный день | 98–112 |
| `evening` | 17:00–20:00 | вечерний драйв | 116–124 |
| `attention` | 20:00–23:00 | точка внимания, спокойнее | 86–102 |
| `night` | 23:00–07:00 | ночная волна | 72–94 |

### Редакционная политика

- Только белый список рубрик: `economics/Деньги`, `technology/Техника`, `drive/Драйв`, `sport/Спорт`, `turizm/Туризм`, `dacha/Дача`, `weekend/Уик-энд`, `lifestyle/Лайфстайл`, `life/Жизнь`.
- Полностью исключаются здоровье/медицина, астрология, политика/власть, происшествия/криминал, реклама и партнёрские материалы, а также материалы со стоп-словами (трагедии, смерть, ДТП, суды, знаменитости и т.п.) — даже в разрешённой рубрике.
- Никакой LLM-переписки: только заголовок и анонс из RSS, шаблонные связки и нормализация чисел/сокращений для озвучки (`pipeline/textnorm.py`).
- Ссылка на первоисточник передаётся в плеер.
- Материал старше 36 часов или без пригодного анонса не попадает в эфир.
- Капсулы старше 72 часов автоматически деактивируются при пересборке расписания.

---

## Структура репозитория

```
worker/                 Cloudflare Worker: API эфира, админка, pipeline-эндпоинты + статика
  src/                  time, schedule, store, manifest, index, auth, http, github
  migrations/0001_init.sql
  wrangler.jsonc        конфиг Worker (D1, KV, ASSETS, vars)
  test/                 Node-тесты Worker (node --test, node:sqlite)
public/                 статика сайта (отдаётся Worker через биндинг ASSETS)
  embed.js              встраиваемый виджет (Shadow DOM)
  index.html, site.js   лендинг станции
  widget-frame.html     запасной вариант через iframe
  admin/                пульт редакции («Запустить эфир» и т.д.)
  media/fallback/       launch.m4a (джингл старта), loop.m4a (подложка)
  media/music/          сгенерированные треки (резервная копия в git; в эфире — из KV)
  music/manifest.json   музыкальный манифест (резервная копия; в эфире — из D1)
  _headers              заголовки CORS/кэширования для статики
pipeline/               Python-конвейеры
  news.py               RSS → фильтр → TTS → ffmpeg → Worker
  music.py              ACE-Step → ffmpeg → generate / publish (загрузка в KV + манифест)
  editorial.py          парсинг RSS, белый список, стоп-слова, отбор
  capsules.py           шаблонные тексты и метаданные капсул
  textnorm.py           числа, даты, валюты, сокращения → слова
  speech.py             Piper CLI, голоса dmitri/denis, очистка конфига
  audio.py              ffmpeg/ffprobe, loudnorm, QA капсул и музыки
  prompts.py            профили частей суток и промпты ACE-Step
  api.py                HTTP-клиент Worker с retry и безопасными ошибками
  acestep_payload.json  проверенный 49-аргументный payload Space
  tests/                unittest-тесты (stdlib)
scripts/
  set_endpoints.mjs     прописывает URL Worker в embed.js и admin/admin.js
  check_assets.mjs      проверка fallback-аудио, манифеста и файлов
  make_icons.mjs        генерация PNG-иконок
.github/workflows/      ci.yml, news.yml, music.yml
```

---

## Локальная проверка

Нужны Node.js 24+ (из-за `node:sqlite` в тестах Worker), Python 3.10+ (проверено на 3.12/3.14), `ffmpeg` и `ffprobe` в `PATH`.

```bash
npm test                                  # 24 Node-теста Worker
npm run test:py                           # Python-тесты конвейера
node scripts/check_assets.mjs             # fallback-аудио, манифест, целостность файлов

python -m pipeline.news --dry-run         # живой RSS: что прошло фильтр и какой план
python -m pipeline.music generate --dry-run --auto-bootstrap --date 2026-12-30
```

Полезные локальные переменные (все секреты — только в окружении, не в файлах репозитория):

| Переменная | Назначение |
|---|---|
| `PIPELINE_TOKEN` | Bearer-токен pipeline-эндпоинтов Worker |
| `WORKER_URL` / `TZ_API_BASE` | адрес Worker; по умолчанию `https://tochka-zvuchit.jam85.workers.dev` |
| `HF_TOKEN` | read-токен Hugging Face для ACE-Step (можно анонимно, но с токеном надёжнее) |
| `TZ_ACESTEP_SPACES` | список Space через запятую; по умолчанию `Kansasfan/Ace-Step-v1.5,Blursed/Ace-Step-v1.5` |
| `TZ_RSS_URL` | переопределить RSS (по умолчанию `https://tochka.by/articles/rss/`) |
| `PIPER_BIN` | готовый бинарник Piper (иначе скачивается релиз `2023.11.14-2`) |
| `TZ_VOICES_DIR` | каталог голосов (иначе `.pipeline-cache/voices`) |
| `TZ_CACHE_DIR` | кэш конвейера (по умолчанию `.pipeline-cache`) |
| `TZ_MUSIC_SALT` | соль для уникальности плана треков |

Новостному workflow хватает `pipeline/requirements-news.txt` (только `certifi`). Музыкальному нужен `pipeline/requirements.txt` (`gradio_client==2.7.2`, `huggingface_hub`, `certifi`). Пакеты Python `piper-tts` не используются: на Windows они падают, поэтому вызывается официальный CLI Piper.

Пример локального запуска новостей против настоящего Worker:

```powershell
$env:PIPELINE_TOKEN="..."; $env:WORKER_URL="https://tochka-zvuchit.jam85.workers.dev"
python -X utf8 -m pipeline.news --cap 2
```

Публикация музыки (загружает в KV только те треки, которых там ещё нет, затем отправляет манифест):

```powershell
$env:PIPELINE_TOKEN="..."; $env:WORKER_URL="https://tochka-zvuchit.jam85.workers.dev"
python -X utf8 -m pipeline.music publish
```

---

## Развёртывание с нуля

Ниже — порядок для бесплатного контура: GitHub + Cloudflare Workers/D1/KV. Банковская карта не требуется, R2 и Cloudflare Pages не используются.

### 1. GitHub-репозиторий и секреты

Репозиторий публичный: `jam2807/tochka-zvuchit` (ветка `main`).

1. Запушьте проект в `main`.
2. `Settings → Actions → General → Workflow permissions`: **Read and write permissions** — workflow `music.yml` коммитит новые треки и манифест от имени `github-actions[bot]`.
3. `Settings → Secrets and variables → Actions`:

| Тип | Имя | Зачем |
|---|---|---|
| Secret | `PIPELINE_TOKEN` | тот же токен, что задан в Worker; загрузка капсул, аудио музыки, манифеста, отчётов |
| Secret | `HF_TOKEN` | read-токен Hugging Face для ACE-Step (необязателен, но рекомендуется) |
| Variable | `WORKER_URL` | `https://tochka-zvuchit.jam85.workers.dev` — адрес Worker для конвейеров |
| Variable | `TZ_ACESTEP_SPACES` | необязательно: свой список Space для ACE-Step |
| Variable | `TZ_RSS_URL` | необязательно: другой RSS |

Секреты Cloudflare (`CLOUDFLARE_*`) в GitHub Actions больше не нужны: музыка загружается в KV через API Worker по `PIPELINE_TOKEN`, а не деплоем статики.

### 2. Cloudflare: D1, KV, Worker

Понадобится бесплатный аккаунт Cloudflare и авторизация Wrangler (`npx wrangler login` или `CLOUDFLARE_API_TOKEN` с правами Workers Scripts/KV/D1/Pages: Edit, Account Settings: Read).

```bash
# 1. База D1
npx wrangler d1 create tochka-zvuchit-db
#    → database_id в worker/wrangler.jsonc → d1_databases[0].database_id

# 2. KV для аудио капсул и музыки
npx wrangler kv namespace create CAPSULES
#    → id в worker/wrangler.jsonc → kv_namespaces[0].id

# 3. Миграция (таблицы settings, capsules, seen, segments, events)
npx wrangler d1 migrations apply tochka-zvuchit-db --remote --config worker/wrangler.jsonc

# 4. Секреты Worker (значения не попадают в репозиторий)
npx wrangler secret put PIPELINE_TOKEN --config worker/wrangler.jsonc
npx wrangler secret put ADMIN_TOKEN --config worker/wrangler.jsonc
npx wrangler secret put GITHUB_TOKEN --config worker/wrangler.jsonc

# 5. Деплой Worker вместе со статикой из public/
npx wrangler deploy --config worker/wrangler.jsonc
```

- `PIPELINE_TOKEN` — длинная случайная строка (например, `openssl rand -hex 32`); то же значение укажите в GitHub Actions secret `PIPELINE_TOKEN`.
- `ADMIN_TOKEN` — отдельная длинная случайная строка для входа в `/admin/`. В браузере она хранится только в `localStorage`/`sessionStorage` и уходит только в заголовке `Authorization` на ваш Worker.
- `GITHUB_TOKEN` — токен с правом **Actions: Read and write** на репозиторий (нужен Worker, чтобы по кнопке «Запустить эфир»/«Пересобрать» запускать `news.yml`). Если токена нет, эфир всё равно работает, но ручной dispatch новостей из админки не сработает. OAuth-токен `gh` живёт ограниченное время; для постоянной работы выпустите fine-grained PAT с Actions: Read and write.
- Переменные `ASSETS_BASE`, `GITHUB_REPO`, `GITHUB_REF` заданы в `worker/wrangler.jsonc`. `ASSETS_BASE` — публичный адрес Worker (для ссылок на джингл, подложку и аудио музыки).

Проверьте после деплоя:

```bash
curl https://tochka-zvuchit.jam85.workers.dev/api/health
curl -I https://tochka-zvuchit.jam85.workers.dev/embed.js
```

### 3. Адреса в виджете и админке

`public/embed.js` и `public/admin/admin.js` обращаются к Worker напрямую. Если имя Worker или аккаунт другие, пропишите адрес и задеплойте Worker заново:

```bash
node scripts/set_endpoints.mjs --worker https://tochka-zvuchit.jam85.workers.dev
npx wrangler deploy --config worker/wrangler.jsonc
```

Скрипт идемпотентно заменяет `DEFAULT_API_BASE` в обоих файлах. `public/index.html` и `public/embed.js` (`HOME_URL`) тоже содержат публичный адрес — при смене домена обновите их.

### 4. Первый запуск эфира

1. В GitHub Actions запустите вручную workflow **Music pipeline** (`auto_bootstrap=true`, `duration=150`, остальные поля пустыми). Пока в библиотеке меньше 5 настоящих треков, он сгенерирует 10 треков — по 2 на каждую часть суток; затем закоммитит их в репозиторий и командой `publish` загрузит аудио в KV Worker и опубликует манифест. Генерация одного трека занимает около 40–60 секунд, десять треков — несколько минут.
2. Запустите вручную workflow **News pipeline**. Он соберёт главную тему и дайджест из свежих материалов RSS.
3. Откройте `https://tochka-zvuchit.jam85.workers.dev/admin/`, введите `ADMIN_TOKEN` и нажмите **«Запустить эфир»**. Worker включит вещание, вставит стартовый блок (джингл `launch.m4a` + музыка) и пересоберёт расписание; плееры переключатся на эфир в течение минуты.
4. Проверьте `https://tochka-zvuchit.jam85.workers.dev/` и встроенный виджет на тестовой странице.

Дальше всё работает автоматически: `news.yml` — каждые 10 минут, `music.yml` — ежедневно в 01:15 UTC (04:15 Минска), по одному новому треку с ротацией части суток.

---

## Встраивание на сайт

Любая HTML-страница или CMS (вставка HTML-блока):

```html
<div data-tochka-zvuchit data-layout="compact"></div>
<script src="https://tochka-zvuchit.jam85.workers.dev/embed.js" async></script>
```

Вариант «строка-бар»:

```html
<div data-tochka-zvuchit data-layout="bar" data-theme="auto"></div>
<script src="https://tochka-zvuchit.jam85.workers.dev/embed.js" async></script>
```

Запасной вариант через `iframe`, если сторонние скрипты запрещены:

```html
<iframe src="https://tochka-zvuchit.jam85.workers.dev/widget-frame.html?layout=compact"
        style="width:100%;max-width:440px;height:300px;border:0"
        title="Точка Звучит — прямой эфир" loading="lazy"></iframe>
```

Параметры контейнера:

| Атрибут | Значения | По умолчанию |
|---|---|---|
| `data-layout` | `compact`, `expanded`, `bar` | `compact` |
| `data-theme` | `light`, `dark`, `auto` | `light` |
| `data-home` | URL страницы станции для ссылки «Открыть плеер» | `https://tochka-zvuchit.jam85.workers.dev/` |
| `data-api` | переопределить URL API | адрес Worker из `embed.js` |

Виджет работает в изолированном Shadow DOM, не конфликтует со стилями сайта, показывает живую волну (Web Audio API, с CSS-фолбэком) и на iOS Safari запускает звук после первого нажатия кнопки Play. Звук синхронизируется с серверным временем: все слушатели слышат один и тот же эфир.

---

## API Worker (кратко)

| Метод | Путь | Доступ | Назначение |
|---|---|---|---|
| GET | `/` , `/admin/`, `/embed.js`, … | публичный | статика сайта из `public/` (биндинг `ASSETS`) |
| GET | `/api/health` | публичный | проверка живости |
| GET | `/api/now` | публичный | текущий отрезок, offset, очередь, `enabled` |
| GET/HEAD | `/api/audio/capsule/:id.m4a` | публичный | аудио капсулы из KV с Range |
| GET/HEAD | `/api/audio/music/:id.m4a` | публичный | аудио трека из KV с Range |
| POST | `/api/pipeline/check` | `PIPELINE_TOKEN` | какие `guid` уже обработаны + недавние капсулы |
| POST | `/api/pipeline/ingest` | `PIPELINE_TOKEN` | загрузка 1–6 капсул (base64 M4A, 10–120 с) |
| POST | `/api/pipeline/rebuild` | `PIPELINE_TOKEN` или `ADMIN_TOKEN` | пересборка будущих сегментов (1–36 ч) |
| POST | `/api/pipeline/music/check` | `PIPELINE_TOKEN` | список id треков, аудио которых уже в KV |
| POST | `/api/pipeline/music/upload` | `PIPELINE_TOKEN` | загрузка аудио трека (base64 M4A) в KV |
| POST | `/api/pipeline/music` | `PIPELINE_TOKEN` | публикация музыкального манифеста в D1 |
| POST | `/api/pipeline/report` | `PIPELINE_TOKEN` | запись события в журнал |
| GET | `/api/admin/status` | `ADMIN_TOKEN` | состояние эфира, очереди, события |
| POST | `/api/admin/start` | `ADMIN_TOKEN` | «Запустить эфир» (+ dispatch `news.yml`) |
| POST | `/api/admin/stop` | `ADMIN_TOKEN` | остановить эфир |
| POST | `/api/admin/rebuild` | `ADMIN_TOKEN` | пересобрать расписание (+ dispatch `news.yml`) |
| POST | `/api/admin/emergency` | `ADMIN_TOKEN` | аварийный режим «только музыка» вкл/выкл |

---

## Бесплатные лимиты и риски

- **GitHub Actions** для публичных репозиториев — без лимита минут; cron может задерживаться на 5–15 минут, поэтому новость попадает в эфир обычно через 10–20 минут после публикации.
- **Cloudflare Workers** — 100 000 запросов/день к API; статика через Workers Static Assets не расходует этот лимит. Каждый слушатель опрашивает `/api/now` раз в минуту и скачивает аудио; для пилота этого достаточно, при большой аудитории понадобится собственный домен и кэширование.
- **Cloudflare KV** — 1 000 записей/день, 1 ГБ хранения. Загрузка капсул, аудио треков (1–10 в день) и манифеста укладывается с запасом; при росте библиотеки старые треки нужно выводить из манифеста и удалять из KV.
- **Cloudflare D1** — 100 000 записей/день (пересборка расписания и события; с запасом).
- **Домен `workers.dev`** открывается в Беларуси (проверено на МТС). Если в будущем понадобится свой домен — достаточно привязать его к Worker и обновить `ASSETS_BASE` и адреса в `embed.js`/`admin.js`.
- **Git-история** растёт примерно на 1,8 МБ в день (один трек 150 с в AAC 96 кбит/с) — около 0,6 ГБ в год: файлы коммитятся в `public/media/music` как резервная копия. Старые треки из манифеста автоматически не удаляются; чистите вручную только те, что уже не нужны эфиру.
- **ACE-Step Space** — публичные Space могут быть заняты или перезапускаться; конвейер перебирает `Kansasfan/Ace-Step-v1.5` и `Blursed/Ace-Step-v1.5`, а при полном отказе не меняет манифест и сообщает об ошибке. Уже опубликованная музыка и fallback-луп продолжают звучать.
- **Квота Hugging Face ZeroGPU** — бесплатный аккаунт HF ограничивает суммарное GPU-время в сутки (один запуск ACE-Step запрашивает 180 с). Поэтому первичное наполнение может дать 1–2 трека за запуск вместо 10: остальные доберутся в следующие дни, а до этого эфир заполняется готовыми треками и fallback-петлёй. После накопления 5 настоящих треков ежедневный запуск генерирует один трек в сутки (при доступной квоте).
- **Piper** — бинарник и голоса кэшируются в GitHub Actions; при смене версии/голосов обновите ключ кэша в `news.yml`.
- **Сбой после ingest** — если капсулы загружены, а `/api/pipeline/rebuild` не ответил, запустите «Пересобрать» в админке или повторный запуск `News pipeline` с `force=true`.

---

## Безопасность

- Токены и пароли не хранятся в репозитории: только GitHub Secrets, Cloudflare Worker Secrets и локальные файлы вне репозитория.
- `PIPELINE_TOKEN` и `ADMIN_TOKEN` должны быть разными; `ADMIN_TOKEN` не попадает в логи и отчёты.
- Ошибки API в конвейере не печатают заголовки авторизации и токены.
- Публичный виджет не требует токенов и обращается только к `/api/now` и аудио.
- Админка отдаётся с `Cache-Control: no-store`, `X-Robots-Tag: noindex, nofollow`.
- Репозиторий публичный — перед коммитом проверяйте, что `.env`, `Token*.txt`, `creds*.txt` и `.pipeline-cache/` не попали в индекс (они перечислены в `.gitignore`).
