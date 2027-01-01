# Personal Video Bot — technical plan

Status: APPROVED

This plan records the 63 architecture decisions from the interview. The [approved specification](spec.md) owns behavior and acceptance criteria. The [glossary](../GLOSSARY.md) defines domain terms. Later decisions below incorporate the agreed corrections to earlier proposals. This document does not authorize implementation or define the task backlog.

## 1. Architecture and runtime

**ARCH-001** — Use a conventional layered monolith. One Python application process handles Telegram updates, one active acquisition and periodic maintenance. External services run separately. No independent worker or message broker.

**ARCH-002** — Use three layers with downward dependencies.

| Layer | Responsibility | Boundary |
| --- | --- | --- |
| Presentation | Handlers, keyboards, messages, callbacks, filters and middleware | Validate interaction context and call services |
| Services | Authorization, navigation, selection, queue, delivery, media and storage policies | Coordinate operations, call other services without cycles and own transactions |
| Data access and clients | Repositories, API clients and process adapters | Persist state or perform external I/O without deciding business policy |

Keep Telegram types at the presentation and Telegram client boundaries. Background operations invoke the same services as interactive flows.

**ARCH-003** — Use explicit constructor injection. Assemble dependencies centrally in `bootstrap.py`. Reuse clients and manage their lifetime explicitly. Avoid mutable globals and a DI container. Introduce interfaces only when needed.

**ARCH-004** — Target standard GIL-enabled CPython 3.14 and asyncio in development and production, conditional on full dependency compatibility. Use current patch releases within the selected minor line. If compatibility fails, bring the conflict to the developer before changing versions.

**ARCH-005** — Use uv, `pyproject.toml`, committed `uv.lock`, `.python-version` and local `.venv/`. Separate development dependencies. Verify the complete locked environment on the target platform before accepting compatibility.

## 2. Telegram and navigation

Covers REQ-001 through REQ-007, REQ-031 through REQ-039, REQ-053, REQ-063 and REQ-064.

**ARCH-006** — Use aiogram 3.x routers, filters and middleware. Check configured Telegram IDs on every interaction before serving private data. Ignore outsiders and report attempts under the access policy. Leave groups and notify the owner. Keep owner controls separate from temporary access to user features.

**ARCH-007** — Use one long polling consumer against the local Telegram Bot API server inside Docker. No webhook listener. Keep media operations outside update handlers.

**ARCH-008** — Use typed CallbackData without a dialogue FSM. Carry compact identifiers for titles, seasons, episodes and actions. Accept free-text titles directly. Persistent navigation under delivered messages must work after restarts without temporary search state.

**ARCH-009** — Store temporary navigation context in Redis by user and message. Preserve query, page and origin for back navigation. Support independent messages. Expired context prompts a new search.

**ARCH-010** — Redis holds navigation, TMDB responses, access counters, notification limits and the personalization cooldown. SQLite owns durable application records and cancellation confirmation under ARCH-054. Test mode lives only in process memory.

**ARCH-011** — Configure expiry by purpose. Reading metadata never extends its TTL. Do not cache API errors or Prowlarr results.

| Data | Default lifetime or window |
| --- | --- |
| Navigation context | 24 h |
| TMDB title search | 1 h |
| Movie card | 24 h |
| Series card, seasons, episodes | 6 h |
| Individual access aggregation | 1 h, preserve counts until summarized |
| Global individual alert limit | 1 min |
| Overflow events | Until summarized, at most once per 5 min |
| Personalization cooldown | 30 min |

Choose personalized wording for 30% of eligible primary user messages outside the cooldown. Avoid consecutive identical phrases. Keep owner, progress, cancellation and error messages neutral. Follow the Russian text, navigation and pagination rules in the specification.

**ARCH-012** — Run Redis in a separate container with a named volume. Use AOF with `appendonly yes`, `appendfsync everysec` and `save ""`. Expirations still apply after restart. Recent writes can be lost during a crash.

**ARCH-013** — Set `maxmemory 64mb` and `maxmemory-policy noeviction`. Alert at 80% and suspend new TMDB cache writes at 90%. Make thresholds configurable. Handle rejected writes explicitly. This limit does not bound total process memory or AOF rewrite overhead.

**ARCH-014** — Degrade affected features on Redis failure without an in-memory or SQLite fallback cache. Query TMDB directly, disable temporary navigation storage and personalization, preserve authorization, history, favorites, cancellation and running downloads. Reconnect and restore dependent functions. See ARCH-055 for alert handling.

## 3. Persistence and transactions

Covers REQ-038 through REQ-043 and REQ-055.

**ARCH-015** — Use SQLite on a local persistent Docker volume. The single process and low write concurrency suit SQLite's single-writer model.

**ARCH-016** — Use SQLAlchemy 2.x ORM with aiosqlite, AsyncEngine, AsyncSession, async_sessionmaker, DeclarativeBase, Mapped and mapped_column.

**ARCH-017** — One engine and session factory per application. Services open short transaction contexts for independent operations. Never share an AsyncSession across concurrent tasks. Repositories may flush but never commit or roll back. Release transactions before HTTP calls, torrent operations, subprocesses or waiting for user input.

Persist intent before sending. After a confirmed send, commit the verified file identifier, history update and job completion together. If the external send may have succeeded but local persistence failed, reconcile available evidence before any retry. SQLite cannot make Telegram delivery atomic.

**ARCH-018** — Use Alembic autogeneration with mandatory manual review and `render_as_batch=True`. Version migrations in Git. Leave applied revisions unchanged. Use migrations rather than production `create_all()`. Obtain separate approval for destructive changes. Budget temporary disk space for table copies.

**ARCH-019** — Set persistent `journal_mode=WAL` at initialization. Apply `foreign_keys=ON`, `busy_timeout=5000`, `synchronous=FULL` and `wal_autocheckpoint=1000` to each connection. Keep database, WAL and SHM files together on local storage.

**ARCH-020** — Six tables. The following lists required information and relationships, leaving exact DDL to the schema review.

| Table | Contents |
| --- | --- |
| users | Telegram ID, creation time. Configuration grants access independently of row existence |
| titles | TMDB ID, media type, localized and original titles, release year, poster path and metadata update time |
| favorites | User and title references, addition time |
| history | User, title, optional season and episode, last confirmed delivery time |
| video_cache | Title, optional season and episode, originating source ID, file_id, file_unique_id, resolution, audio version, size and save time |
| download_jobs | User, title, optional season and episode, status, attempt count and tried releases, torrent identity, paths, progress message ID, timestamps, deadlines, cancellation request, pending cleanup and error details |

Keep user lists separate. Group history by title for display while preserving per-episode marks. Repeated delivery updates the last delivery time. History clearing preserves favorites and the independent video cache.

**ARCH-021** — Use `users.telegram_id` as the natural primary key. Use SQLite-generated integer IDs elsewhere. Enforce foreign keys, unique titles by (tmdb_id, media_type) and unique favorites by (user_id, title_id). Never infer access from a numeric ID.

**ARCH-022** — Store movie season and episode as two NULLs. Require both values for episodes with season ≥ 0 and episode > 0. Use explicit paired nullability checks and check consistency with title type. Season zero represents specials. Use separate partial unique indexes for movies and episodes.

| Table | Both numbers absent | Both present |
| --- | --- | --- |
| history | user_id, title_id | user_id, title_id, season_number, episode_number |
| video_cache | title_id | title_id, season_number, episode_number |

Allow successive jobs for the same title. Enforce active concurrency separately.

**ARCH-023** — Completed, failed and cancelled jobs become eligible for removal after 48 hours, configurable. Sweep daily and on startup. Exclude active, waiting, unresolved delivery and pending cleanup records. Job retention does not extend file retention or delete favorites, history or cached identifiers.

## 4. Queue and recovery

Covers REQ-026 through REQ-029, REQ-032, REQ-040, REQ-042 through REQ-048 and REQ-054 through REQ-055.

**ARCH-024** — Use asyncio.TaskGroup, a single DownloadManager, asyncio.Lock for admission and launch coordination, and asyncio.timeout for deadlines. Isolate expected operation failures and propagate cancellation after cleanup. Allow one running job and five waiting jobs by default. Queue capacity is configurable. Never count waiting time against execution.

**ARCH-025** — Show a single progress message with ordered waiting items, occupancy and controls for individual removal, confirmed queue clearing and current cancellation. Clearing preserves active work. Reject duplicates and report capacity exhaustion. After confirmed delivery remove the status, keep the video and create a fresh status for the next job. A failed episode does not cancel later requests.

**ARCH-026** — Persist each status transition as a StrEnum string with a database CHECK. Track attempts separately. Read live progress from qBittorrent instead of persisting every refresh. Keep `cleanup_pending` independent of status.

| Status | Meaning and recovery |
| --- | --- |
| PENDING | Waiting in SQLite, no workspace or running deadline yet |
| SEARCHING | Find eligible candidates, preserving attempted identities |
| FETCHING_METADATA | Resolve files and target size, reconcile torrent ownership |
| DOWNLOADING | Resume the owned target when possible |
| VALIDATING | Repeat inspection of retained input |
| REMUXING | Remove incomplete output and repeat processing if needed |
| UPLOADING | Check evidence before taking any further send action |
| COMPLETED | Delivery confirmed, finish outstanding cleanup |
| FAILED | Terminal failure, clean up |
| CANCELLED | Stop without release fallback, clean up |
| DELIVERY_UNKNOWN | Release active slot, preserve evidence and follow ARCH-029 |

Normal execution follows the first seven stages, skipping remux when unnecessary, then completes. Retryable acquisition failures return to search after cleanup if budgets allow. Cached delivery without acquisition creates no download job.

**ARCH-027** — SQLite is authoritative. Atomically check capacity, duplicates and eligibility when adding work. Enforce a single active job in the database as well as in process. Select FIFO by (created_at, id), subject to primary user priority. Signal asyncio.Event after commit. Recheck durable work before sleeping to avoid lost signals. Scan on startup. No polling loop or parallel Redis queue.

A primary download preempts an owner test download before sending. Notify the owner and finish cleanup before replacement. Once transmission begins ask the primary user to wait. Never let owner work interrupt primary work.

**ARCH-028** — On SIGTERM or SIGINT stop intake and dispatch, checkpoint active state and retain waiting jobs. Allow qBittorrent to continue if available. Stop FFmpeg safely, discard partial output and bound in-flight send completion. Notify the owner while connected, then close clients, Redis and SQLite resources. Allow 30 seconds for application shutdown and 45 seconds for Docker.

Recover before accepting new work. Count downtime against active deadlines, reset test mode, cancel queued owner jobs, restore primary FIFO order and recover eligible running owner work. Reconcile ownership and pending cleanup before sweeping orphan files. Notify the requester about recovery.

**ARCH-029** — On ambiguous delivery, never resend automatically. Prompt after reconnection with «✅ Видео получено» and «🔄 Отправить повторно». Explicit confirmation updates history without fabricating a file ID. Reuse an available file on explicit request. After the original deadline treat resend as a new request. Apply ARCH-056 even during outages.

### Time budgets

| Operation | Default |
| --- | --- |
| Metadata / first target bytes / target stall | 60 / 120 / 180 seconds |
| Download from first target bytes | min(1800, max(300, target_bytes / 1250000)) seconds |
| Overall execution including retries | 1800 seconds |
| Extension only for an already running send | Up to 600 additional seconds |
| Required service recovery | Up to 60 seconds within remaining budget |
| Distinct releases | At most five per request |
| Confirmed transient Telegram send failure | Three retries after 5, 15, 30 seconds within main budget |

Only growth in downloaded target bytes resets the stall timer. Stop and clean up before changing releases. Do not start a new send after the main deadline. A permanent send failure ends retries. Configuration must preserve these independent deadline semantics.

## 5. Periodic maintenance

**ARCH-030** — Use APScheduler for maintenance in the bot process. DownloadManager owns acquisition and the application task group owns the main asynchronous lifecycle.

**ARCH-031** — Use AsyncIOScheduler with MemoryJobStore, timezone Asia/Yekaterinburg, max_instances=1, coalesce=True and replace_existing=True for jobs with stable IDs. Register on each startup and explicitly check overdue work. Scheduler memory never owns the delivery queue.

Isolate the untyped APScheduler 3 integration behind an adapter with an explicitly typed application-facing interface. Limit any `import-untyped` suppression to the integration boundary. The library remains dynamically typed inside that boundary, so exercise the adapter against the real scheduler in integration tests.

**ARCH-032** — Configure intervals independently. Keep maintenance failures isolated and support shutdown cancellation.

| Operation | Default schedule |
| --- | --- |
| cleanup_expired_jobs | Every 24 hours and on startup |
| cleanup_orphaned_files | Hourly, after recovery checks on startup |
| check_disk_space | Every 5 minutes and independently before each attempt |
| check_redis_memory | Every 5 minutes |
| check_unknown_deliveries | Every 30 seconds |
| send_security_summaries | Check every minute, send only when due |
| check_service_health | Every 5 minutes |
| SQLite backup | 04:00 daily, see ARCH-047 |

DownloadManager checks the active torrent every two seconds and refreshes Telegram progress every five seconds. Enforce expiry when handling actions, even before the next maintenance sweep.

## 6. External services and media

Covers REQ-011, REQ-012, REQ-015 through REQ-025, REQ-044 through REQ-046 and REQ-048 through REQ-060.

**ARCH-033** — Use separate reusable aiohttp ClientSessions for TMDB metadata, Prowlarr release search and qBittorrent Web API including cookies. Bound connections per service. Handle authentication in clients, redact secrets and close sessions on shutdown. Use aiogram for Telegram.

**ARCH-034** — Configurable HTTP budgets in seconds. Total time per call includes connection time. Retries must fit remaining operation, service recovery and job deadlines.

| Client | Connect | Total per call | Extra attempts |
| --- | ---: | ---: | ---: |
| TMDB | 5 | 10 | 2 |
| Prowlarr | 5 | 30 | 2 |
| qBittorrent | 3 | 5 | 2 |
| Health checks | 3 | 5 | 0 |

Use standard Python backoff of 1 and 2 seconds plus 0–0.5 seconds of jitter. Honor Retry-After for 429. Check authentication on 401 and renew sessions where applicable. Do not retry 400, 403 or 404. Retry safe requests on network timeouts and 500, 502, 503 or 504. Reconcile actual state before repeating any mutation, including adding a torrent. Do not stack HTTP retries onto Telegram delivery retries.

**ARCH-035** — Validate consumed response fields in clients with Pydantic v2. Model optional values explicitly, ignore extra fields and surface required-field errors at integration boundaries. Return typed objects to services. Keep ORM models separate from external schemas.

**ARCH-036** — Install FFmpeg and FFprobe in the bot image. Use asyncio.create_subprocess_exec with separate arguments and no shell. Bound runtime by remaining deadlines, handle cancellation, reap children and check exit codes. Parse FFprobe JSON via Pydantic. Avoid loading entire media into RAM.

Accept MP4, MKV or AVI up to 2000 MB for the target file. Select one video stream and one eligible Russian audio stream. Copy H.264 and AAC streams when compatible and transcode other streams to H.264 and AAC. Use CRF 18 for video transcoding and limit video encoding to one thread, enforce the deadline and output size, and reserve disk space. Remove extra streams and attachments and prepare MP4 with faststart. Inspect processed output, including duration, before sending by local path via sendVideo. Pass the inspected display width and height to Telegram. Store dimensions with cached file identifiers and refresh older cache entries whose dimensions are unknown. No splitting or document fallback.

**ARCH-037** — Create `/data/downloads/job_<id>/` only when work starts. Put original files in `source/` and processed files in `output/video.mp4`. Preserve original filenames where possible. Use pathlib, derive workspace names from internal IDs and reject traversal, symlink escapes and paths outside owned roots. Check free space for input, neighboring pieces, simultaneous output and retained uncertain deliveries. Preserve 1 GB free. Remove only unused bot data, recheck, seek a smaller eligible option and report failure if none fits.

**ARCH-038** — Deploy under `/opt/video-bot/` with compose.yaml, private .env and downloads/. Bind-mount downloads at the same absolute container path for the bot and qBittorrent (read/write) and local Telegram server (read-only). No media access for Redis or Prowlarr. Use separate named volumes for SQLite at /data/database, backups at /data/backups, Redis AOF, Prowlarr configuration, qBittorrent configuration and Telegram server data. Only the bot accesses its database. Validate filesystem permissions with actual container identities.

## 7. Configuration, access and networking

Covers REQ-002 through REQ-015 and REQ-061 through REQ-064.

**ARCH-039** — Load environment values once through pydantic-settings and inject validated settings. Group Telegram, database, Redis, integrations, downloads, scheduler and logging settings. Validate required values, numeric bounds and related limits before serving traffic. Use SecretStr and avoid logging credentials. Exclude .env from Git and images. Commit placeholder-only .env.example. Restart to apply changes.

**ARCH-040** — Use Docker Engine 28.0.0 or later and a dedicated bridge network. Keep service authentication enabled. Bind Prowlarr 9696 and qBittorrent Web UI 8080 to host 127.0.0.1 only, accessible to the owner via SSH tunnels. Keep Redis 6379 and local Telegram API 8081 unpublished. No public bot listener, reverse proxy or VPN component.

**ARCH-041** — Use fixed TCP and UDP port 6881 for BitTorrent peers where permitted by the provider. Disable random port selection, UPnP and NAT-PMP. Keep peer traffic separate from administration.

## 8. Observability and operations

**ARCH-042** — Integrate structlog with standard logging and contextvars. Use human-readable development logs and JSON in production on stdout/stderr. Correlate by job_id and component. Use DEBUG for diagnostics, INFO for transitions, WARNING for temporary failures, ERROR for failed operations and CRITICAL for fatal conditions. Avoid blocking the event loop. Exclude tokens, credentials, cookies, release links, magnet URIs, raw API bodies, personal data and user messages or searches.

**ARCH-043** — Configure Docker local logging for all five containers with max-size=10m, max-file=3 and compression. The nominal pre-compression budget is 150 MB. Separately check service-managed log files.

**ARCH-044** — Combine application checks and Docker health checks. Monitor SQLite, Redis and memory thresholds, TMDB, Prowlarr, qBittorrent, Telegram, disk and DownloadManager. Docker defaults are interval 30s, timeout 5s, retries 3 and start_period 60s. No Prometheus or Grafana. Report outages and recovery per ARCH-061. A fully offline host cannot send alerts.

**ARCH-045** — Use restart policy `unless-stopped` for all five containers. Exit nonzero after orderly shutdown on unrecoverable internal errors. Degrade on transient external failures. Unhealthy status alone does not restart the process.

**ARCH-046** — Run `alembic upgrade head` in the bot entrypoint on every start after checking backup prerequisites. Start the application only after migration success. No separate migration container or automatic downgrade. Surface migration errors and account for possible restart loops.

**ARCH-047** — Use SQLite Online Backup API with integrity checks. Keep seven days of daily backups and the last three pre-migration copies in a separate volume. Back up an existing database before pending migrations. Configure schedule and retention. Alert on backup failures. Restore manually. Exclude Redis and temporary media. Local copies share the host's failure domain.

## 9. Delivery pipeline and verification

**ARCH-048** — Multi-stage Docker build with matching pinned python:3.14-slim bases, conditional on ARCH-004. Install production dependencies using `uv sync --frozen --no-dev`. Copy the environment at a compatible path, application, migrations and entrypoint. Include FFmpeg and FFprobe without recommended extras. Run unprivileged. Cache dependency layers and exclude local environments, Git, secrets, tests and caches via .dockerignore.

**ARCH-049** — GitHub Actions checks pull requests and builds the production image after successful main branch checks. Publish privately to GHCR tagged by commit SHA. The owner selects the version and manually pulls and starts it using Compose. Keep server SSH keys outside CI. Check schema compatibility before rolling back an image.

**ARCH-050** — Follow TDD for business rules where practical. Use pytest, pytest-asyncio, pytest-cov, aiohttp test servers, fakeredis and unittest.mock. Isolate fixtures and parameterize boundaries. Exercise real temporary SQLite files, migrations, controlled Redis and FFmpeg fixtures in integration tests. Simulate external APIs and faults with controlled local aiohttp servers. Keep live integration checks controlled and separate from ordinary tests. Never use production secrets or private fixtures.

**ARCH-051** — CI requires at least 80% overall coverage with branch measurement. Component goals are review targets. Aim for 100% in authorization, timeout calculations and safe file deletion, 95% in ranking, queue and state transitions, 90% in retry/error logic and repositories, 85% in clients and 80% in handlers. Verify critical behaviors regardless of percentages. Test migrations separately and avoid artificial exclusions.

**ARCH-052** — Use Ruff lint and format with 88 columns, four spaces, double quotes, Python 3.14 and import sorting. Enable E, W, F, I, B, UP, ASYNC, SIM, C4, S, RUF and T20. Review applicable test and migration rules. Use mypy strict, warn_unreachable, show_error_codes and pretty. Pre-commit runs formatting, lint, type checks, YAML/TOML/JSON checks, whitespace and final newline fixes and private-key detection.

Planned verification commands once the project exists:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy app tests
uv run pre-commit run --all-files
uv run pytest --cov=app --cov-branch --cov-report=term-missing --cov-report=xml --cov-fail-under=80
```

**ARCH-053** — Create modules only as approved tasks need them. Package initializers omitted below. Group cohesive components, avoid compulsory base classes and prevent cycles.

```text
app/
  main.py                 application lifetime
  bootstrap.py            dependency assembly
  config/                 settings, telegram, database, redis, integrations, downloads, scheduler, logging
  handlers/               start, search, movies, series, favorites, history, downloads, queue, admin
  keyboards/              common, search, movies, series, favorites, history, downloads
  callbacks/              navigation, movies, series, downloads
  middlewares/            auth, dependencies, logging
  filters/                access
  messages/               common, movies, series, downloads, errors, admin, personalization
  services/               auth, search, favorites, history, selection, download, delivery, queue,
                          media, storage, cache, notification, personalization, backup
  repositories/           user, title, favorite, history, video_cache, download_job
  models/                 base, user, title, favorite, history, video_cache, download_job
  schemas/                tmdb, prowlarr, qbittorrent, ffprobe
  clients/                tmdb, prowlarr, qbittorrent, telegram, redis, ffmpeg
  database/               engine, session
  background/             download_manager, scheduler, recovery, cleanup, monitoring
  enums/                  jobs, media
  exceptions/             base, integrations, downloads, media
  utils/                  formatting, retry
tests/                    conftest.py, unit/, integration/, fixtures/, factories/
alembic/                  versions/, env.py, script.py.mako
docker/                   entrypoint.sh
.github/workflows/        ci.yml, build.yml
docs/                     spec.md, plan.md, tasks.md
```

Root files include AGENTS.md, GLOSSARY.md, README.md, Dockerfile, compose.yaml, alembic.ini, pyproject.toml, uv.lock, .python-version, .env.example, .dockerignore, .gitignore and .pre-commit-config.yaml.

## 10. Final decisions and edge cases

**ARCH-054** — Use nullable `download_jobs.cancel_requested_at` in SQLite instead of Redis. Check owner, job, expiry and cancellable state at confirmation. Continue work while awaiting a response. Restore progress after 30 seconds or a decline. Stop and clean up on valid confirmation without trying another release. Reject cancellation once sending begins.

**ARCH-055** — During Redis outages, keep blocking outsiders, pause individual security notices and summaries, and report the outage to the owner. Rate-limit anonymized technical logs. Resume notices after recovery without replaying missed events. Do not rely on Redis for checking authorization.

**ARCH-056** — Retain an idle prepared file until the earlier of 60 minutes from entering DELIVERY_UNKNOWN and 10 minutes from successful prompt dispatch. Both limits are configurable. Without a prompt, the absolute limit still applies. Protect in-use files, account for retained space and clean expired files without inferring success. Accept late explicit receipt confirmation. A missing file requires a new acquisition request.

**ARCH-057** — Reuse authorized Telegram file IDs without occupying the download slot, even during another download. Only confirmed invalidity invalidates the identifier. Preserve history, start when idle or append to FIFO with capacity, duplicate and owner preemption rules. Refresh the identifier after successful delivery. Never treat transient transport failure as invalidity.

**ARCH-058** — Apply the following selection rules before and after transfer.

1. Match the Russian or original name, media type, year, season and episode as applicable. Reject missing or mismatched film years. A series may use the requested season's TMDB year. For a pack with a continuous sequence of unique absolute episode numbers starting at one, map the requested regular episode using the TMDB counts of preceding seasons. Match each title in a slash-separated list against the Russian or original title. Allow a punctuated season subtitle after the full series title. When title matching fails, offer otherwise eligible releases for requester selection. Persist the selected source and infohash with the new job, and revalidate them on execution. Do not match by external catalog IDs.
2. Isolate the target from an episode, season or series pack. Exclude extras and samples. Recognize season folders and episode numbers, including a combined season-and-episode prefix. If the identified episode exceeds the size cap after requester selection, try other eligible releases only when a single explicit voice attribution matches exactly. Preserve the existing attempt budget, deadline, hash deduplication and source checks. If no same-voice release succeeds, report the size and offer other eligible releases for requester selection. When file matching remains ambiguous, offer eligible video files in a paginated requester choice, limiting to the requested season where identifiable and revalidating the selected index against the same infohash before transfer. If necessary obtain target size from torrent metadata before video transfer. Allow unavoidable boundary pieces. Never apply the 2000 MB limit to an entire multi-file pack.
3. Require original Russian audio for Russian-language works or a confirmed full Russian dub for foreign works. Reject voice-over, missing language evidence, contradictory metadata and ambiguous track choice. For a single untagged track, allow explicit source confirmation. Prefer the default flag and then file order among equivalent eligible tracks. For TMDB Russian originals only, a release without explicit audio evidence may proceed provisionally unless contradicted by metadata. For a sole untagged track without contradictory markers, allow a presumed Russian original and label it as presumed in delivery. Require unambiguous identification for multiple tracks. For foreign works with unverified audio, require requester selection of a release before transfer, then ask for explicit selection of a track claimed to be a full Russian dub after inspection. Exclude tracks explicitly marked foreign-language, voice-over or commentary. Label the result as requester-selected. If prepared output reaches the size cap, retry only releases with the same explicit attribution as the requester-selected track. Automatically select a matching track only when exactly one track carries that attribution; otherwise ask the requester again. Persist the size-fallback state and an attribution digest in the job for restart recovery. Wait at most five minutes within the job deadline, without releasing the active slot, and repeat the prompt if an interrupted job is recovered.
4. Reject unknown seed counts and zero seeds. Rank official dubs with at least three seeds first, official dubs with one or two second, then other full dubs with at least three. Unknown official status counts as other full dubbing. Russian originals require three seeds.
5. Within a tier prefer 1080p, 720p, 480p, then unknown resolution. Break equal resolution ties by descending seeds. Prefer verified technical characteristics otherwise equal. Exclude known incompatibility. Resolve unknown codecs, resolution or track details through inspection before delivery.
6. Group identical infohashes across sources for attempt accounting. A failed transfer or incompatible downloaded file consumes a release attempt. Keep attempted identities scoped to the current job.

**ARCH-059** — Search owner-verified Prowlarr sources automatically without a separate allowlist or per-download confirmation. Only acquire content whose terms permit delivery and the agreed cleanup lifecycle. Store the originating source ID. Confirmed source removal or disablement invalidates its cache entries only. Preserve favorites and history. On demand search other authorized sources. Temporary API failure alone does not revoke cached identifiers. Reuse requires continuing permission.

**ARCH-060** — Recheck ownership and live state before acting on callbacks. Use answerCallbackQuery for stale controls, remove or refresh obsolete buttons and restore active controls on restart. If sending starts during cancellation confirmation, continue sending and report that cancellation is unavailable. Keep permanent video navigation usable.

**ARCH-061** — Send owner alerts for startup, graceful shutdown, crash recovery, service outages and recovery, critical disk shortage, cleanup failure, unhandled errors and exhausted attempts. Defer Telegram outage reporting until reconnection. Suppress repeated technical alerts by component and error type for 30 minutes. Report recovery immediately and reset suppression. Keep technical alerts independent of the access quota. Exclude ordinary searches, no-match results, cancellations and successful deliveries.

For outsiders, report the first attempt immediately within the ten-individual-alerts-per-minute limit. Include Telegram ID, available names and username, timestamp and interaction type. Summarize repeats per user after one hour only when present. Aggregate excess traffic at most every five minutes with time range, unique users and event count. Never count an event twice. Exclude message content, photos and language preferences.

**ARCH-062** — Owner-only `/test_on` accepts whole minutes from 1 to 1440, default 60. All three values are configurable. A valid repeat activation resets expiry from now. Reject invalid input without changing state. Support `/test_status` and `/test_off`. On deactivation cancel waiting owner tasks and allow running work to finish subject to primary priority.

**ARCH-063** — Each episode is an independent job, including consecutive episodes with the same infohash. Do not switch file priorities inside a retained torrent to serve the next job.

1. Mark the bot-owned torrent and select the target in its own workspace. Stop it on download completion.
2. After confirmed delivery, cancellation or terminal failure, remove only the owned torrent and its temporary data. Track incomplete cleanup and verify removal.
3. For the next episode, add the release afresh only after previous removal and required cleanup are confirmed. If cleanup is delayed, never create a second conflicting torrent. Do not touch unrelated torrents.
4. An uncertain delivery releases the execution slot under ARCH-029. If the retained job still owns the same infohash, the no-conflict rule still applies. Preserve the retained video until its agreed deadline or resolution.

## 11. Verification before deployment

Use the [acceptance scenarios](spec.md#27-acceptance-criteria) as the behavioral baseline. The following checks are pending. They are not results of this design interview.

| Area | Evidence to collect |
| --- | --- |
| Runtime | Resolve the complete uv lock on CPython 3.14, build the runtime image, exercise imports, subprocesses and scheduled jobs |
| Resource fit | Measure all five containers together on one core, 1 GB RAM, 10 GB NVMe and a 1 Gbit/s link. Include AOF rewrite, image layers, backups, retained files and remux peak storage |
| Concurrency | Race competing admissions, cancellation and send initiation. Verify one running job, five waiting and no missed wakeups |
| Shared releases | Delay removal of the first owned torrent. Assert no second add before confirmation, then a fresh add in the next workspace |
| Recovery | Restart at each durable state. Exercise interrupted send, lost acknowledgement, expired deadlines, owner deactivation and pending cleanup |
| Storage | Verify mount access, traversal rejection, preservation of unrelated files, backup integrity and isolated restore before migration testing |
| Degradation | Exercise Redis rejection and outage, API timeouts, Telegram disconnection, alert suppression and stale callbacks |

### Review notes

The original approval of Python 3.14 remains conditional. The 1 GB deployment has not been load tested. The interview specified a conflict guard for repeated infohashes but no separate cleanup retry schedule or special queue reordering policy. Preserve FIFO and the guard. If cleanup cannot be confirmed, surface the failure under REQ-061. Any additional fallback policy requires developer review.
