# Cyber-Lighthouse

<div align="center">
  <img src="static/logo.png" alt="Cyber-Lighthouse Logo" width="128" height="128" />
</div>

Real-time threat intelligence monitoring with semantic clustering, AI-driven analysis, and daily synthesis reports.

## Features

- **Real-time RSS monitoring** — 10 security feeds (CISA, SANS ISC, BleepingComputer, DarkReading, MS-ISAC, Krebs, Talos, Google Threat Intel, HIBP)
- **Web scraping** — Full article extraction via Trafilatura when RSS summaries are too short
- **Semantic clustering** — ML-powered topic grouping with sentence-transformers embeddings
- **AI analysis** — Gemini threat assessment (alert, impact, tags)
- **Teams integration** — Real-time notifications for new topics
- **Daily synthesis** — Executive reports with CISA correlation, archived to `reports/`
- **Web dashboard** — FastAPI UI at `http://localhost:8000`: grouped side-rail navigation, dense alert triage list with a detail drawer, dashboard KPIs, reports reader, history search and admin screens (Font Awesome, Vue, Chart.js, markdown-it vendored under `static/vendor/`; Tailwind loaded from `cdn.tailwindcss.com`)
- **Authentication** — Login-protected dashboard with `user`/`admin` roles, session cookies, admin-managed API keys

## Quick Start

### Docker (Recommended)

```bash
# Build
docker build -t cyber-lighthouse .

# Run (mount config + persistent data)
docker run -d --name lighthouse \
  --env-file .env \
  -v $(pwd)/data:/app/data \
  -v $(pwd)/cache:/app/cache \
  -v $(pwd)/logs:/app/logs \
  -v $(pwd)/reports:/app/reports \
  -p 8000:8000 \
  cyber-lighthouse

# Visit http://localhost:8000
```

### Manual Install

```bash
# Install dependencies
uv pip install trafilatura sentence-transformers scikit-learn

# Configure
export GOOGLE_API_KEY=your-key
export TEAMS_WEBHOOK_URL=optional  # for Teams notifications

# Real-time monitoring
python real_time.py --verbose

# Daily report
python daily_summary.py

# Web dashboard
python server.py
```

## Configuration (.env)

### AI Providers (at least one required)

```bash
# Option 1: Google Gemini API (legacy)
GOOGLE_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-2.5-flash

# Option 2: OpenRouter API (recommended)
OPENROUTER_API_KEY=your-openrouter-key
OPENROUTER_MODEL=meta-llama/llama-3.3-70b-instruct:free

# Option 3: OpenAI-compatible API (OpenAI, Mistral, Groq, vLLM, LM Studio...)
OPENAI_API_KEY=your-openai-key
OPENAI_BASE_URL=https://api.openai.com/v1   # any OpenAI-compatible endpoint
OPENAI_MODEL=gpt-4o-mini
OPENAI_TIMEOUT=60

# Option 4: Ollama (local/self-hosted)
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=llama3.2
OLLAMA_TIMEOUT=120

# Provider/model selection per AI role (leave empty for auto-select)
# - BASIC: relevance filtering, tags, clustering verification, rapid alerts
# - ANALYSIS: real-time article analysis + daily summary
AI_PROVIDER_BASIC=ollama
AI_MODEL_BASIC=llama3.2
AI_PROVIDER_ANALYSIS=openai
AI_MODEL_ANALYSIS=gpt-4o
```

Changing LLM is just editing these variables: any OpenAI-compatible
provider (OpenAI, Mistral, Groq, vLLM, LiteLLM, LM Studio…) can be used
by pointing `OPENAI_BASE_URL` at its endpoint. Each role can also use a
different model on the same provider via `AI_MODEL_*` overrides.

### Authentication & User Management

The dashboard is protected by a login page. Users are stored in the SQLite
database with two roles:

| Role | Access |
|---|---|
| `user` | Read alerts/reports/stats, manage own profile, reanalyze alerts |
| `admin` | Everything a user can do + settings/RSS feeds, task triggers, re-clustering, user management, API keys |

**First startup:** when no admin account exists, one is created automatically
with a random password printed **once** in the server output (logs/stdout).
The password change is forced at first login.

```bash
BOOTSTRAP_ADMIN_USERNAME=admin   # username of the auto-created admin
SESSION_TTL_HOURS=168            # session lifetime (7 days)
SECURE_COOKIES=false             # true when serving over HTTPS
API_KEY=                         # legacy single machine key (full admin access)
```

**API keys:** admins can generate named keys in the dashboard
(*API Keys* tab) for scripts/integrations — each key carries a `user` or
`admin` role, an optional expiry, and can be disabled or revoked at any
time. Only the key hash is stored; the secret is shown once at creation.
Send it via the `X-API-Key` header. The legacy `API_KEY` env var still
works as an all-or-nothing admin bypass.

Passwords are hashed with PBKDF2-HMAC-SHA256 (600 000 iterations) and a
mandatory unique random salt per password. Session tokens and API keys are
stored hashed (SHA-256).

### General Settings

```bash
API_KEY=your-secret-key                    # protect API access (optional)
TEAMS_WEBHOOK_URL=your-webhook             # Teams notifications (optional)
DATABASE_FILE=articles.db
TRAFILATURA_TIMEOUT=30
RSS_TIMEOUT=30
SEMANTIC_SIMILARITY_THRESHOLD=0.65          # Clustering sensitivity (0.0-1.0)
MIN_CONTENT_LENGTH_FOR_SCRAPING=300
API_DELAY_BETWEEN_REQUESTS=5
EMBEDDING_MODEL=all-MiniLM-L6-v2
TRENDING_TOPIC_MIN_ARTICLES=2               # Min articles in a topic to be "trending"
TOPIC_RETENTION_HOURS=168                   # 7 days — topics without recent articles are cleaned
TAG_STALE_DAYS=90                           # Days before an unused tag is purged
LOG_LEVEL=INFO
LOG_FILE=logs/cyber_lighthouse.log
REALTIME_INTERVAL=600                       # Seconds between RSS polls (10 min)
DAILY_SUMMARY_HOUR=1                        # Hour (0-23) for daily summary generation
```

## Scripts

| Script | Purpose |
|--------|---------|
| `real_time.py` | Fetch RSS feeds, analyze articles, cluster into topics, send Teams alerts |
| `daily_summary.py` | Generate executive daily summary report |
| `server.py` | FastAPI web dashboard (`http://localhost:8000`) |
| `reset.py` | Safe data reset (DB, cache, logs, reports) |
| `bump_version.py` | Semantic version bump — `python bump_version.py patch\|minor\|major` |

## Architecture

```
RSS Feeds → Scrape → AI Analysis → Topic Clustering → Teams Notifications
                ↓
            SQLite (articles, topics, article_topics)
                ↓
        Daily: Topics → Synthesis → CISA Correlation → Report
                ↓
        FastAPI Dashboard (modular: alerts, articles, reports, tags, topics, system)
```

### API Structure

| Module | Routes |
|--------|--------|
| `api/alerts.py` | `/api/alerts`, `/api/alerts/{id}`, `/api/alerts/{id}/reanalyze` |
| `api/articles.py` | `/api/articles` (search & filter) |
| `api/reports.py` | `/api/reports`, `/api/reports/{index}/toc`, `/api/export/report` |
| `api/tags_routes.py` | `/api/tags`, `/api/tags/suggestions/*` |
| `api/topics.py` | `/api/topics` (paginated) |
| `api/system.py` | `/api/stats`, `/api/system`, `/api/version`, `/api/export/alerts` |

### Filtering and pagination

`/api/alerts` and `/api/articles` filter, order and paginate **in SQL**, so
`total_count` describes the whole matching set and `offset` pages through it:

| Parameter | Effect |
|---|---|
| `limit`, `offset` | page window (applied once, in the query) |
| `severity` | `critical`, `high`, `medium` or `low` — reads the stored column |
| `search` | case-insensitive substring on title, analysis or content |
| `source` | comma-separated list of sources |
| `tag` | substring matched against the stored tags |
| `date_from`, `date_to` | publication date range (`YYYY-MM-DD`) |
| `deduplicate` | AI grouping of near-duplicate alerts (alerts only) |

`/api/alerts` also returns `filter_stats.severity_counts` (per-severity totals
for the whole filtered set, not the page) and `filter_stats.trending_tags`.
The trending ordering is applied in SQL: articles belonging to a trending topic
are ranked by that topic's latest article date across pages.

### Frontend

No bundler: `static/index.html` loads the vendored libraries and one ES module
entry point (`static/js/app.js`), which imports the rest.

| File | Role |
|---|---|
| `js/app.js` | entry point: routing (`#/alerts`, `#/admin-users`, …), auth gate, view composition |
| `js/store.js` | shared reactive state and per-view loading (each screen fetches only what it shows) |
| `js/api.js` | HTTP client: session cookie, API key header, CSRF header, 401/password-change events |
| `js/ui.js` | severity map, date/uptime formatting, click-outside, primitives (badges, drawer, modal, pagination, toasts) |
| `js/markdown.js` | alert/report rendering — always escaped, `html: false` (untrusted AI and feed content) |
| `js/components/` | `shell` (rail, top bar), `auth`, `alerts`, `dashboard`, `reports`, `history`, `admin` |
| `css/style.css` | design tokens and component classes (flat surfaces, one amber accent) |

### Background tasks

`server.py` starts a scheduler (`task_scheduler.py`) with three daemon loops,
all reported by `GET /api/tasks` and visible in the dashboard (*Dashboard* and
*Administration → System & tasks*):

| Loop | Cadence | What it does |
|---|---|---|
| Real-time monitoring | every `REALTIME_INTERVAL` s (default 600) | polls RSS feeds, analyses and clusters new articles, sends Teams alerts |
| Daily summary | at `DAILY_SUMMARY_HOUR`:00 | synthesises the day's topics into a report |
| Failed-analysis recovery | every 30 min (first run 30 s after boot) | `reprocess_failed_analyses()` re-queues articles whose AI analysis produced nothing |

The recovery loop claims at most 10 articles per cycle, respects the provider
rate limit, and never re-queues an article that already has an analysis. Retries
follow a quadratic backoff capped at 12 hours, up to 60 attempts
(`database.AnalysisRetryPolicy`): an article that failed during a transient AI
outage is picked up again instead of staying unanalysed forever. `/api/stats`
exposes `pending_analysis_articles` (waiting) and `stalled_analysis_articles`
(attempts exhausted → needs a manual *Re-analyze*).

Only the first two loops are manually triggerable from the UI; the recovery job
is scheduled on its own.

## Database

SQLite with three tables: `articles`, `topics`, `article_topics`. Embeddings stored as serialized NumPy arrays for semantic similarity matching.

`articles.severity` holds the severity derived from the analysis (`critical` /
`high` / `medium` / `low`), written when the analysis is stored and backfilled
once for rows that predate the column. Storing it is what makes severity
filtering, badge counts and pagination possible in SQL.

## Trending Topics & Lifecycle

Cyber-Lighthouse groups related articles into **topics** using semantic clustering. Topics that attract ongoing coverage are flagged as **trending** to surface them in the dashboard.

### What Makes a Topic "Trending"?

A topic is trending when it meets **both** conditions:

1. **Article count** ≥ `TRENDING_TOPIC_MIN_ARTICLES` (default: 2 articles)
2. **Recent activity** — at least one article created within `TOPIC_RETENTION_HOURS` (default: 168 hours / 7 days)

This prevents stale topics from cluttering the trending view while keeping active threat narratives visible.

### Topic Lifecycle

```
New Article → Semantic Clustering → Match Existing Topic? → Yes → Add to Topic
                                                          ↓ No
                                                    Create New Topic
                                                          ↓
                                                Is topic trending? (≥2 articles + recent)
                                                          ↓
                                                 Yes → #Trending tag, highlighted in UI
                                                          ↓
                                    Daily cleanup (1 AM) — any topic older than retention
                                    with NO recent articles → marked as processed
```

### Daily Cleanup (1 AM)

The daily summary runs at `DAILY_SUMMARY_HOUR` (default: 1 AM) and processes:

1. **Previous day summary** — all topics from 00:00-23:59 are synthesized into a report
2. **Topic cleanup** — inactive topics older than `TOPIC_RETENTION_HOURS` with no recent articles are marked as `processed_for_summary = 1`
3. **Trending topics preserved** — topics that are still active (have recent articles) are never cleaned, regardless of age
4. **Stale tag purge** — approved tags with no mentions in `TAG_STALE_DAYS` are removed

### Tag Lifecycle

```
AI/Keyword Extraction → Suggested Tag → 3+ Mentions → Auto-approved → Persisted to tags.json
                                                                    ↓
                                                         No mentions for TAG_STALE_DAYS → Purged
```

- **Discovery**: AI and keyword matching discover new tags (threat actors, TTPs, CVEs)
- **Auto-approval**: Tags mentioned 3+ times are automatically approved and persisted
- **Stale purge**: Tags unused for `TAG_STALE_DAYS` (default: 90) are automatically removed

## Error Handling

All optional features degrade gracefully — missing Trafilatura uses RSS content only, missing sentence-transformers treats articles as new topics, missing Teams webhook logs errors and continues.

## License

MIT License — see [LICENSE](LICENSE)
