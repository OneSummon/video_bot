# Personal Video Bot — implementation backlog

Status: APPROVED

This is a proposed sequence for the [approved specification](spec.md) and [technical plan](plan.md). Use the [glossary](../GLOSSARY.md) and the [repository instructions](../AGENTS.md). No task is authorized by this document.

## Review and verification

- Work on one explicitly authorized task at a time. Review its scope, dependencies, affected files, trade-offs and tests with the developer before changes. A dependency must be APPROVED before starting its dependent task.
- Keep IDs stable. Do not silently expand, reorder or split approved scope. Use PENDING, IN_PROGRESS, AWAITING_REVIEW, APPROVED and BLOCKED. Only the developer can accept a task. Stop after each report and again after acceptance.
- Each heading names the objective. The scope sentence defines observable acceptance criteria. The verification line describes a future check, not a result. References identify the relevant requirements and decisions. All tasks inherit ARCH-001–003 and ARCH-050–053 where applicable.
- Include focused tests with each behavior, test first where practical. Use temporary resources, authorized media and fakes for external systems. Once available, run targeted pytest and applicable Ruff, mypy and pre-commit checks from plan section 9. Run the full coverage gate for the suite. Report actual results, skipped checks and constraints.
- Concrete versions, schema details, interfaces and tuning not fixed by the plan require review in the relevant task proposal. T001 is a compatibility check. Do not silently replace CPython 3.14 or install tools globally. T087 checks the 1 GB host assumption. Record blockers rather than weakening checks.
- Parallelizable branches include T003/T004 after T002, T011/T012/T013 after T010, T031/T039/T043 after T019 and T082–T085 after T081. These describe technical independence only. No parallel execution is authorized.

## Review milestones

| Range | Review outcome |
| --- | --- |
| T001–T007 | Reproducible development environment and application lifetime |
| T008–T017 | Durable records, reviewed migrations and recoverable backups |
| T018–T030 | Infrastructure adapters and private Telegram entry |
| T031–T038 | Discovery and personal navigation |
| T039–T050 | Release policy, selective download controls and playable media |
| T051–T060 | Serialized queue and bounded acquisition |
| T061–T071 | Confirmed or uncertain delivery and user controls |
| T072–T078 | Restart, maintenance and complete application wiring |
| T079–T091 | Container verification, CI and manual release procedures |

## Runtime and development tools

### T001 — Verify the Python baseline

- Status: APPROVED
- Dependencies: None
- References: ARCH-004, ARCH-005

**Scope and acceptance** — Resolve the approved runtime and development stack in an isolated uv environment. Record exact conflicts before any version substitution.

**Verification** — On CPython 3.14 import all selected packages, check dependency consistency and report interpreter and platform.

**Baseline findings** — CPython 3.14.11 (GIL enabled), Linux x86_64, glibc 2.39, uv 0.14.0. All 18 direct imports and dependency checks across 57 packages passed. Async SQLite, fake Redis and scheduler checks passed. Two issues remain before accepting the stack.

- A mocked GET with aioresponses 0.7.9 and aiohttp 3.14.5 fails in aioresponses/core.py:197. ClientResponse requires the missing keyword-only argument `stream_writer`. Both aiogram 3.34.0 and aioresponses allow this aiohttp version in their metadata.
- mypy 2.5.0 in strict mode reports `import-untyped` for `apscheduler.events` and `apscheduler.schedulers.asyncio` with APScheduler 3.11.4. No version substitution or check suppression applied.
- Follow-up isolated check: aiohttp 3.13.5, aioresponses 0.7.9 and aiogram 3.34.0 resolve together and a mocked GET succeeds. aiohttp 3.13.5 is affected by GHSA-m6qw-4cw2-hm4m, fixed in 3.14.0. The full stack was not retested at this version. No production dependency was changed.
- Follow-up alternative: aiohttp 3.14.5 TestServer and ClientSession successfully exchanged an HTTP request and JSON response on localhost under pytest. The sandbox denied socket creation, so the test was rerun outside it. This isolated check did not verify every planned HTTP integration or resolve the APScheduler typing issue.
- The developer approved aiohttp test servers in ARCH-050 in place of aioresponses. The async SQLite, fake Redis, scheduler and local HTTP checks passed together (4 passed, 1 deselected). A temporary minimal APScheduler stub made the test file pass mypy strict, but includes Any and does not establish full type safety or authorize a production typing strategy.
- The developer approved a typed application-facing adapter around APScheduler 3. A temporary adapter with a narrowly scoped `import-untyped` suppression passed mypy strict, Ruff and a real scheduler execution check. APScheduler calls inside the adapter remain dynamically typed and require integration tests.

### T002 — Define the reproducible project

- Status: APPROVED
- Dependencies: T001
- References: ARCH-001, ARCH-002, ARCH-005, ARCH-053

**Scope and acceptance** — Add project metadata, Python pin, dependency groups, lockfile and minimal importable app. Exclude secrets, environments and local artifacts. Create no speculative modules.

**Verification** — Sync a clean environment from the lock. Import app and confirm a production-only sync excludes development tools.

### T003 — Configure automated tests

- Status: APPROVED
- Dependencies: T002
- References: ARCH-050, ARCH-051

**Scope and acceptance** — Configure pytest, asyncio and branch coverage with the 80% aggregate gate. Establish isolated fixtures without live credentials, using aiohttp test servers for HTTP integration boundaries.

**Verification** — Collect the suite and run an isolated asynchronous smoke test. Verify branch reporting and the configured threshold.

### T004 — Configure static checks

- Status: APPROVED
- Dependencies: T002
- References: ARCH-052

**Scope and acceptance** — Configure Ruff rules and formatting, strict mypy and the agreed pre-commit hooks.

**Verification** — Run format check, lint, type checks and hooks on tracked project files. Confirm a deliberately invalid temporary fixture is rejected.

### T005 — Validate application settings

- Status: APPROVED
- Dependencies: T003
- References: ARCH-039, REQ-002, REQ-005, REQ-026, REQ-027, REQ-029, REQ-040, REQ-047, REQ-064

**Scope and acceptance** — Load the agreed settings groups once. Validate required secrets, account IDs, bounds, timeout relationships and defaults. Supply a placeholder-only environment example.

**Verification** — Test missing, malformed, conflicting and valid settings. Inspect validation output for secret disclosure.

### T006 — Configure structured logging

- Status: APPROVED
- Dependencies: T005
- References: ARCH-042, REQ-061

**Scope and acceptance** — Integrate logging and structlog with job context, development text, production JSON and redaction, including third-party logs.

**Verification** — Capture two concurrent jobs and exceptions with sentinel private data. Check isolation, levels, JSON and absence of sentinels.

### T007 — Establish application lifetime

- Status: APPROVED
- Dependencies: T005, T006
- References: ARCH-001, ARCH-002, ARCH-003, ARCH-024, ARCH-053

**Scope and acceptance** — Provide the entry point, explicit composition root and task group lifetime. Release acquired resources on startup failure and cancellation.

**Verification** — Inject failing startup and cancellation into fake resources. Check close order and single ownership.

## SQLite foundations and records

### T008 — Open SQLite sessions

- Status: APPROVED
- Dependencies: T005
- References: ARCH-015, ARCH-016, ARCH-017, ARCH-019

**Scope and acceptance** — Create one async engine and session factory. Apply WAL and all connection settings. Keep transaction ownership in services.

**Verification** — Query every PRAGMA on two connections to a temporary file. Verify rollback and concurrent read behavior.

### T009 — Set up schema migrations

- Status: APPROVED
- Dependencies: T008
- References: ARCH-018

**Scope and acceptance** — Configure Alembic model metadata, batch mode and reviewed revision generation without production create_all.

**Verification** — Exercise the migration environment on a disposable database. Check revision discovery and review generated SQL.

### T010 — Persist users and titles

- Status: APPROVED
- Dependencies: T009
- References: ARCH-020, ARCH-021, REQ-001, REQ-011, REQ-034

**Scope and acceptance** — Add models, reviewed migration and repository operations for Telegram identity and unique TMDB ID plus media type. Store display metadata independently of authorization.

**Verification** — Upgrade fresh SQLite. Round-trip a large user ID, allow movie and series sharing one ID and reject a duplicate title key.

### T011 — Persist favorites

- Status: APPROVED
- Dependencies: T010
- References: ARCH-017, ARCH-020, ARCH-021, REQ-038

**Scope and acceptance** — Add favorite schema and repository with user and title references, unique membership and newest-first pagination.

**Verification** — Verify foreign keys, duplicate rejection, isolation and page boundaries on a temporary database.

### T012 — Persist delivery history

- Status: APPROVED
- Dependencies: T010
- References: ARCH-020, ARCH-022, REQ-039

**Scope and acceptance** — Store one record per user and film or episode with delivery time. Enforce paired NULLs, partial uniqueness and valid episode bounds.

**Verification** — Exercise movie duplicates, half-null pairs, season zero, repeat delivery and clearing one account.

### T013 — Persist reusable video identifiers

- Status: APPROVED
- Dependencies: T010
- References: ARCH-020, ARCH-022, ARCH-059, REQ-041

**Scope and acceptance** — Store file identifiers, source and media properties with separate film and episode uniqueness. Support replacement and source-scoped invalidation.

**Verification** — Round-trip both media types, reject malformed pairs and invalidate one source without affecting another.

### T014 — Define job transitions

- Status: APPROVED
- Dependencies: T003
- References: ARCH-026, REQ-040, REQ-042, REQ-043, REQ-046

**Scope and acceptance** — Define the eleven StrEnum states and permitted transitions for acquisition, fallback, cancellation, delivery and uncertain results.

**Verification** — Parameterize normal and skipped remux paths, failure recovery and forbidden cancellation after send starts.

### T015 — Persist job checkpoints

- Status: APPROVED
- Dependencies: T010, T014
- References: ARCH-020, ARCH-021, ARCH-022, ARCH-026, ARCH-054, REQ-040, REQ-042

**Scope and acceptance** — Add job schema, reviewed migration, state checks, ownership, deadlines, attempt identities, message reference, workspace and cleanup and cancellation fields. Enforce one running job in SQLite.

**Verification** — Race two sessions claiming work. Reopen the file and verify checkpoints, rejected invalid states and allowed historical repeats.

### T016 — Verify schema evolution

- Status: APPROVED
- Dependencies: T011, T012, T013, T015
- References: ARCH-018, ARCH-021, ARCH-022

**Scope and acceptance** — Exercise all revisions as a chain and preserve supported populated earlier schemas during upgrades.

**Verification** — Upgrade empty and populated fixtures to head twice. Check integrity, foreign keys, indexes and metadata drift.

### T017 — Create and verify backups

- Status: APPROVED
- Dependencies: T008, T006
- References: ARCH-047, REQ-061

**Scope and acceptance** — Use SQLite online backup off the event loop, verify integrity, distinguish daily and migration copies and apply retention without pruning a good copy on failure.

**Verification** — Back up a live WAL database, restore separately, compare committed rows and test corrupt copy and retention boundaries.

## Shared integrations and infrastructure

### T018 — Manage HTTP sessions

- Status: APPROVED
- Dependencies: T005, T007
- References: ARCH-033, ARCH-034, REQ-012

**Scope and acceptance** — Provide separate reusable aiohttp sessions with service-specific connection limits, credentials and connect and total deadlines.

**Verification** — Use isolated endpoints to verify timeout settings, cookie isolation, reuse and closure on failure.

### T019 — Bound safe HTTP retries

- Status: APPROVED
- Dependencies: T018
- References: ARCH-034, REQ-029, REQ-062

**Scope and acceptance** — Apply approved retryable statuses, authentication renewal where applicable, Retry-After, jitter and remaining budgets. Exclude blind mutation retries.

**Verification** — Simulate 400, 401, 403, 404, 429, 5xx and timeouts with a controlled clock. Verify delays and call counts.

### T020 — Connect Redis

- Status: APPROVED
- Dependencies: T005, T007
- References: ARCH-010, ARCH-014, REQ-062

**Scope and acceptance** — Manage the Redis client lifetime, distinguish unavailable and rejected writes, expose recovery and omit a fallback cache.

**Verification** — Exercise real isolated Redis disconnect, write rejection, reconnection and shutdown.

### T021 — Enforce cache and memory policy

- Status: APPROVED
- Dependencies: T020
- References: ARCH-011, ARCH-013, ARCH-014, REQ-062

**Scope and acceptance** — Implement configurable metadata lifetimes and memory thresholds. Stop new TMDB cache writes at 90%, signal 80% and never extend expiry on reads.

**Verification** — Test threshold crossings, repeated reads, expiry and failed writes with fakeredis and controlled real Redis.

### T022 — Configure maintenance scheduling

- Status: APPROVED
- Dependencies: T005, T007
- References: ARCH-030, ARCH-031, ARCH-032

**Scope and acceptance** — Register stable APScheduler jobs in memory with agreed timezone, coalescing, replacement and concurrency settings. Isolate failures and support shutdown.

**Verification** — Register twice, simulate overlapping triggers and a failing job, verify one instance per operation and clean shutdown.

### T023 — Connect local Telegram polling

- Status: APPROVED
- Dependencies: T007
- References: ARCH-006, ARCH-007, REQ-015

**Scope and acceptance** — Create the aiogram client for the internal endpoint and a single long polling lifecycle. Keep update processing independent of long operations.

**Verification** — Use a fake Bot API to check the selected endpoint, reconnection, single consumer and shutdown. Keep live intake disabled until access controls are wired.

### T024 — Send administrative notices

- Status: APPROVED
- Dependencies: T006, T023
- References: ARCH-042, ARCH-061, REQ-009, REQ-061

**Scope and acceptance** — Provide sanitized owner-only notices with independent per-component error suppression and immediate recovery reset. Defer Telegram outage reporting until reconnection.

**Verification** — Simulate a fault, recurrence inside 30 minutes, recovery and a new fault. Verify recipient, redaction and deferred reporting.

### T025 — Enforce access roles

- Status: APPROVED
- Dependencies: T005
- References: ARCH-006, ARCH-062, REQ-001, REQ-002, REQ-004, REQ-005, REQ-006, REQ-007

**Scope and acceptance** — Implement immutable identity checks and in-memory owner test access with expiry, renewal, validation, status and reset.

**Verification** — Use a clock to check 1, 60 and 1440 minutes, invalid durations, repeated activation, expiry and restart.

### T026 — Aggregate access events

- Status: APPROVED
- Dependencies: T020, T024
- References: ARCH-010, ARCH-011, ARCH-055, ARCH-061, REQ-003, REQ-008, REQ-009, REQ-010

**Scope and acceptance** — Implement the immediate alert quota, per-user hourly repeats and five-minute overflow summaries with disjoint accounting. Suspend alerts during Redis failure.

**Verification** — Simulate repeat attempts, 500 distinct callers, simultaneous windows and an outage. Verify no duplicate events, replay or content disclosure.

### T027 — Guard Telegram updates

- Status: APPROVED
- Dependencies: T023, T025, T026
- References: ARCH-006, ARCH-008, REQ-001, REQ-002, REQ-003, REQ-004, REQ-005, REQ-053

**Scope and acceptance** — Apply authorization middleware on messages and callbacks, private-chat restrictions, group departure and owner commands. Inject services into handlers.

**Verification** — Replay outsider, group, channel, owner and primary updates. Verify silent denial, group alert and command restrictions.

### T028 — Handle navigation context

- Status: APPROVED
- Dependencies: T020, T027
- References: ARCH-008, ARCH-009, ARCH-011, ARCH-060, REQ-033, REQ-034

**Scope and acceptance** — Use typed callbacks and per-user, per-message context for 24 hours. Handle expiry and missing Redis without exposing other searches.

**Verification** — Round-trip callback payloads, check byte limits and two concurrent menus, then expire one and verify a transient notification.

### T029 — Personalize Russian copy

- Status: APPROVED
- Dependencies: T020, T025
- References: ARCH-010, ARCH-011, ARCH-014, REQ-063, REQ-064

**Scope and acceptance** — Apply eligible contexts, configurable probability, 30-minute cooldown, phrase rotation, neutral fallback and local time display.

**Verification** — Control randomness and time at 29 and 31 minutes. Exercise owner, error, progress and Redis failure cases.

### T030 — Render the home screen

- Status: APPROVED
- Dependencies: T027, T029
- References: ARCH-006, ARCH-008, REQ-031, REQ-037, REQ-063

**Scope and acceptance** — Serve the agreed Russian greeting and only title search, favorites and history controls. Allow plain title input without a dialogue state.

**Verification** — Snapshot /start for both roles and verify no discovery or download tab.

## Discovery and personal lists

### T031 — Fetch TMDB search results

- Status: APPROVED
- Dependencies: T019
- References: ARCH-033, ARCH-035, REQ-011, REQ-033

**Scope and acceptance** — Validate typed film and series results for Russian and original queries, preserving relevance and total counts.

**Verification** — Stub mixed responses, extra keys, missing mandatory data and empty results.

### T032 — Fetch title and episode details

- Status: APPROVED
- Dependencies: T031
- References: ARCH-035, REQ-011, REQ-034, REQ-035

**Scope and acceptance** — Validate localized details, poster information, dates, status, seasons, specials and episode metadata.

**Verification** — Parse fixtures for a movie, an ongoing series, missing optional fields and season zero.

### T033 — Cache TMDB reads

- Status: APPROVED
- Dependencies: T021, T032
- References: ARCH-010, ARCH-011, ARCH-014, REQ-011, REQ-062

**Scope and acceptance** — Use agreed separate TTLs for search, movies, series, seasons and episodes. Never cache upstream failures. Bypass unavailable Redis.

**Verification** — Check call counts across TTL boundaries, a failed response and a cache outage.

### T034 — Present search pages

- Status: APPROVED
- Dependencies: T028, T030, T033
- References: ARCH-008, ARCH-009, REQ-031, REQ-033, REQ-037

**Scope and acceptance** — Route plain titles and search actions to mixed pages of five with counts and type, title and year. Edit in place and suggest correction on empty results.

**Verification** — Replay a 12-result query through pages 5/5/2, back and empty results.

### T035 — Show title cards

- Status: APPROVED
- Dependencies: T034, T010
- References: ARCH-006, ARCH-009, REQ-034

**Scope and acceptance** — Render approved film and series fields, localized shortened descriptions, optional fields and action controls. Persist display metadata and restore search position.

**Verification** — Check both cards from page two and back. Assert browsing generates no release requests.

### T036 — Manage favorites

- Status: APPROVED
- Dependencies: T011, T035
- References: ARCH-017, REQ-038, REQ-062

**Scope and acceptance** — Implement add/remove toggle, whole-series membership, isolated lists and five-item pages. Retain list access during TMDB outages.

**Verification** — Toggle twice, restart and open saved cards. Test two users and unavailable metadata.

### T037 — Present delivery history

- Status: APPROVED
- Dependencies: T012, T035
- References: ARCH-017, REQ-039, REQ-062

**Scope and acceptance** — Group by title, order by latest delivery, paginate and confirm clearing. Preserve independent favorites and cached files.

**Verification** — Record episodes 5 then 2, verify a single entry, reject unconfirmed clearing and test offline list access.

### T038 — Navigate seasons and episodes

- Status: APPROVED
- Dependencies: T032, T035, T037
- References: ARCH-008, REQ-035, REQ-036, REQ-039

**Scope and acceptance** — Render ascending seasons and separate specials, three-column episode pages, locks, delivered marks and continuation across seasons.

**Verification** — Test 25 episodes, specials, future dates, last regular episode and return navigation. Verify no automatic acquisition.

## Eligibility and acquisition adapters

### T039 — Search authorized sources

- Status: APPROVED
- Dependencies: T019
- References: ARCH-033, ARCH-035, ARCH-059, REQ-012, REQ-049

**Scope and acceptance** — Implement typed Prowlarr search across owner-verified sources and source identifiers. Avoid cache and manual per-request approval. Reject results outside authorized scope.

**Verification** — Use permitted fixtures for eligible, excluded, empty, malformed and unavailable sources.

### T040 — Match title and target file

- Status: APPROVED
- Dependencies: T003
- References: ARCH-058, REQ-050, REQ-051

**Scope and acceptance** — Match names, media type, film or season year and episode. Exclude extras and ambiguous files without relying on catalog IDs.

**Verification** — Test remakes, missing film years, season-year matches, specials and a 1.7 GB target inside a 25 GB pack.

### T041 — Classify Russian audio

- Status: APPROVED
- Dependencies: T003
- References: ARCH-058, REQ-019, REQ-020, REQ-021, REQ-023, REQ-058

**Scope and acceptance** — Distinguish Russian originals, official and other confirmed full dubs. Reject voice-over and contradictions. Resolve a sole untagged track only with supporting evidence.

**Verification** — Parameterize missing language, unknown official status, contradictory labels, ambiguous tracks and equivalent default tracks.

### T042 — Rank eligible releases

- Status: APPROVED
- Dependencies: T040, T041
- References: ARCH-058, REQ-018, REQ-022, REQ-024, REQ-025, REQ-048, REQ-059

**Scope and acceptance** — Rank by approved seed and dub tiers, resolution and seeds. Prefer verified details on ties. Group matching infohashes for one attempt.

**Verification** — Test official 480p versus other 1080p, 1–2 seed exception, missing counts, unknown resolution and duplicate sources.

### T043 — Read qBittorrent state

- Status: APPROVED
- Dependencies: T019
- References: ARCH-033, ARCH-035, REQ-012, REQ-050

**Scope and acceptance** — Implement authenticated session, typed torrent listing, metadata, files and target progress queries.

**Verification** — Stub session renewal, missing metadata, neighboring file progress and malformed responses.

### T044 — Control owned torrents

- Status: APPROVED
- Dependencies: T043
- References: ARCH-034, ARCH-063, REQ-012, REQ-050, REQ-060

**Scope and acceptance** — Implement ownership-aware add, selective priorities, start, stop and removal. Reconcile ambiguous mutation results before repeating.

**Verification** — Simulate lost acknowledgements and pre-existing unrelated torrents. Confirm no duplicate add or foreign deletion.

### T045 — Isolate workspaces

- Status: APPROVED
- Dependencies: T005
- References: ARCH-037, REQ-045, REQ-060

**Scope and acceptance** — Derive source and output directories from internal job IDs only for running jobs. Check path containment and reject symlink escapes.

**Verification** — Use temporary directories, relative traversal, absolute paths and symlinks. Assert neighboring sentinel files survive.

### T046 — Calculate storage eligibility

- Status: APPROVED
- Dependencies: T045
- References: ARCH-037, REQ-014, REQ-044, REQ-045

**Scope and acceptance** — Account for target, boundary pieces, retained data, simultaneous output and 1 GB reserve without double counting existing usage.

**Verification** — Exercise exact reserve, one byte short, retained files and remux versus direct MP4.

### T047 — Enforce transfer deadlines

- Status: APPROVED
- Dependencies: T005
- References: ARCH-024, ARCH-026, ARCH-034, REQ-026, REQ-027, REQ-028, REQ-029, REQ-047

**Scope and acceptance** — Calculate size-based and overall deadlines with independent metadata, first-byte and target stall timers. Reserve extension for in-flight sends only.

**Verification** — Use synthetic time and 100, 750 and 2000 MB examples. Check no reset on retries, neighbor progress or restart.

### T048 — Manage media subprocesses

- Status: APPROVED
- Dependencies: T005
- References: ARCH-036, REQ-017, REQ-056

**Scope and acceptance** — Run bounded asynchronous child processes without shell interpolation. Check exits, terminate and reap on cancellation or timeout.

**Verification** — Use controlled children for success, failure, cancellation, hang and argument quoting.

### T049 — Inspect source media

- Status: APPROVED
- Dependencies: T041, T048
- References: ARCH-035, ARCH-036, REQ-016, REQ-017, REQ-056, REQ-057, REQ-058

**Scope and acceptance** — Parse FFprobe JSON and validate actual streams, container, resolution, permitted audio and file size. Select the eligible pair.

**Verification** — Check synthetic MP4 and MKV fixtures, invalid streams, conflicting audio and the size boundary.

### T050 — Prepare playable MP4

- Status: APPROVED
- Dependencies: T045, T049
- References: ARCH-036, REQ-016, REQ-017, REQ-056, REQ-057

**Scope and acceptance** — Stream-copy selected streams with FFmpeg, strip extras, enable faststart where needed and bypass fully compliant MP4. Validate final output.

**Verification** — Probe controlled output for one H.264 and one Russian AAC stream, no extras, cap enforcement and no transcoding.

## Queue and execution

### T051 — Admit work atomically

- Status: APPROVED
- Dependencies: T015, T025
- References: ARCH-024, ARCH-027, REQ-040

**Scope and acceptance** — Serialize admission, enforce one running job and five waiting, reject duplicates and persist FIFO order. Start the execution budget on claim.

**Verification** — Race identical submissions and contenders for the last slot. Verify capacity and deterministic ordering by creation time and ID.

### T052 — Run one queue consumer

- Status: APPROVED
- Dependencies: T007, T051, T047
- References: ARCH-024, ARCH-027, REQ-040, REQ-048

**Scope and acceptance** — Implement DownloadManager with a single consumer, durable claim, post-commit Event notification and a final recheck before sleeping. Isolate expected failures.

**Verification** — Use a controlled executor to race wakeup with idle transition, verify no lost jobs and continue after failure.

### T053 — Apply owner priority

- Status: APPROVED
- Dependencies: T027, T052
- References: ARCH-027, ARCH-028, ARCH-062, REQ-007, REQ-054

**Scope and acceptance** — Cancel queued owner jobs on expiry or deactivation. Preserve eligible running work and preempt only owner work before send on a primary request. Notify the owner.

**Verification** — Test both requester orders, manual and timed expiry, pre-send preemption and in-flight send protection.

### T054 — Control cancellation races

- Status: APPROVED
- Dependencies: T015, T052
- References: ARCH-054, ARCH-060, REQ-043

**Scope and acceptance** — Persist the confirmation timestamp. Recheck ownership, state and expiry atomically. Continue working while awaiting response and cancel without fallback only on valid confirmation.

**Verification** — Race send start with confirmation. Check decline, timeout, replay, restart, Redis failure and wrong requester.

### T055 — Manage waiting items

- Status: APPROVED
- Dependencies: T051
- References: ARCH-025, ARCH-027, REQ-040

**Scope and acceptance** — Support owned item removal and confirmed clearing of waiting jobs. Preserve active work and other users' entries.

**Verification** — Race removal with a claim. Verify clearing never cancels active work.

### T056 — Clean up owned resources

- Status: APPROVED
- Dependencies: T015, T044, T045, T024
- References: ARCH-026, ARCH-037, ARCH-063, REQ-045, REQ-060, REQ-061

**Scope and acceptance** — Stop and remove owned torrents and temporary files on terminal paths. Persist pending cleanup and verify removal before reusing a hash. Preserve protected files.

**Verification** — Delay removal, fail deletion and retry cleanup. Verify idempotence, owner warning and no conflicting add.

### T057 — Reclaim orphaned space

- Status: APPROVED
- Dependencies: T046, T056
- References: ARCH-032, ARCH-037, REQ-044, REQ-045

**Scope and acceptance** — Sweep only verified unused workspaces after recovery and on shortage. Recheck space before seeking smaller eligible releases.

**Verification** — Use active, uncertain, foreign and abandoned fixtures. Confirm safe reclamation and a smaller candidate or explicit failure.

### T058 — Resolve a selective download

- Status: APPROVED
- Dependencies: T039, T042, T044, T047, T057
- References: ARCH-058, ARCH-063, REQ-049, REQ-050, REQ-051, REQ-059, REQ-060

**Scope and acceptance** — Resolve metadata and actual target size before transfer. Select only the requested episode, preserve ownership and skip unavailable or ambiguous options.

**Verification** — Use a controlled multi-file release. Verify target priorities, metadata timeout, boundary accounting and no transfer before eligibility checks.

### T059 — Track the active transfer

- Status: APPROVED
- Dependencies: T058, T015
- References: ARCH-026, ARCH-032, REQ-026, REQ-027, REQ-028, REQ-029

**Scope and acceptance** — Poll every two seconds, enforce target-only stall and overall budgets, stop the completed owned torrent and retain input.

**Verification** — Drive zero initial data, stalled, slow and successful downloads with a test clock. Check cancellation releases active handles.

### T060 — Coordinate bounded release attempts

- Status: APPROVED
- Dependencies: T059, T050, T056
- References: ARCH-026, ARCH-058, ARCH-063, REQ-025, REQ-048, REQ-052, REQ-056

**Scope and acceptance** — Drive search through preparation with persisted attempts and distinct hashes. Clean failed attempts before fallback. Stop at deadline, five attempts or exhaustion.

**Verification** — Test wrong codecs, repeated hash from two sources, sixth candidate, earlier timeout and two consecutive episodes sharing a hash.

## Delivery and interaction

### T061 — Render delivery captions and actions

- Status: APPROVED
- Dependencies: T038, T036, T029
- References: ARCH-006, ARCH-008, REQ-036, REQ-063, REQ-064

**Scope and acceptance** — Build movie and episode captions, permanent navigation, favorite toggle and next regular episode actions with no automatic send.

**Verification** — Snapshot movie and series controls, cross-season transition, unavailable successor and interaction after temporary state expires.

### T062 — Send local video

- Status: APPROVED
- Dependencies: T023, T061, T047
- References: ARCH-006, ARCH-034, REQ-015, REQ-016, REQ-046, REQ-047

**Scope and acceptance** — Send playable video by authorized shared path. Distinguish confirmed, transient, permanent and uncertain outcomes. Retry safe failures after 5, 15 and 30 seconds within budget.

**Verification** — Fake Telegram calls, lost response and minute 30/40 boundaries. Verify no document fallback or duplicate automatic send.

### T063 — Commit confirmed delivery

- Status: APPROVED
- Dependencies: T012, T013, T015, T062
- References: ARCH-017, ARCH-026, REQ-039, REQ-041, REQ-046

**Scope and acceptance** — Record intent before external I/O. Commit history, verified identifier and job completion together on success. Preserve uncertain evidence on persistence failure.

**Verification** — Inject failure before send and after remote success. Check rollback, no half-written history and no blind resend.

### T064 — Handle uncertain delivery

- Status: APPROVED
- Dependencies: T063, T056
- References: ARCH-029, ARCH-056, REQ-039, REQ-045, REQ-046, REQ-047

**Scope and acceptance** — Release the running slot, prompt after reconnection and handle explicit confirmation or resend. Persist both deadlines. Protect retained files and accept late confirmation without fabricating IDs.

**Verification** — Test no response, no connectivity, prompt at minute 55, deletion at 60 and confirmation at 63. Verify no block on unrelated work.

### T065 — Invalidate disabled sources

- Status: APPROVED
- Dependencies: T013, T039
- References: ARCH-059, REQ-041, REQ-049, REQ-062

**Scope and acceptance** — Invalidate only entries for confirmed removed or disabled sources. Preserve history and favorites. Keep identifiers on temporary outages and require continuing permission.

**Verification** — Disable one of two sources, simulate outage and verify only eligible cache hits remain reusable.

### T066 — Reuse cached video

- Status: APPROVED
- Dependencies: T065, T063, T053
- References: ARCH-057, REQ-041, REQ-054, REQ-055

**Scope and acceptance** — Allow authorized reuse independent of the slot. On confirmed invalidity preserve history, invalidate the identifier and apply normal queue and priority rules.

**Verification** — Exercise valid reuse during download, invalid ID under idle, full, duplicate and owner cases, plus transient failure.

### T067 — Connect the end-to-end job runner

- Status: APPROVED
- Dependencies: T052, T053, T054, T060, T064
- References: ARCH-024, ARCH-026, ARCH-063, REQ-012, REQ-040, REQ-045, REQ-048, REQ-060

**Scope and acceptance** — Bind acquisition, preparation, send and cleanup to the consumer. Persist stage checkpoints and enforce one absolute deadline across switches.

**Verification** — Run a synthetic job to completion, then a failed and a cancelled job followed by successful work. Verify slot release and cleanup order.

### T068 — Route video requests

- Status: APPROVED
- Dependencies: T066, T067, T038
- References: ARCH-006, ARCH-008, REQ-034, REQ-035, REQ-036, REQ-040, REQ-055

**Scope and acceptance** — Bind film, episode, repeat and next actions to reuse or admission services. Keep handlers responsive and block unreleased episodes.

**Verification** — Replay callbacks during a delayed transfer. Confirm immediate navigation, single admission and no requests from browsing alone.

### T069 — Display job and queue progress

- Status: APPROVED
- Dependencies: T055, T068
- References: ARCH-025, ARCH-032, REQ-032, REQ-040, REQ-063

**Scope and acceptance** — Edit a single Russian status with ordered queue and all agreed stages, attempts, transfer metrics and controls. Keep 100% through sending and replace after delivery.

**Verification** — Simulate five-second ticks, active plus five, failure and next episode. Confirm only delivered videos remain after successful completion.

### T070 — Wire cancellation and stale controls

- Status: APPROVED
- Dependencies: T054, T055, T069
- References: ARCH-054, ARCH-060, REQ-032, REQ-040, REQ-043

**Scope and acceptance** — Implement waiting removal, confirmed queue clear and current cancellation prompts. Refresh obsolete controls with a transient notification only.

**Verification** — Click controls after expiry, job deletion, restart and send start. Check ownership, rejection, restoration and no extra chat messages.

### T071 — Explain delivery failures

- Status: APPROVED
- Dependencies: T068, T069
- References: ARCH-006, ARCH-029, REQ-046, REQ-052, REQ-062, REQ-063

**Scope and acceptance** — Map known failure causes to approved Russian copy and manual retry, episode selection and home actions. Keep technical details private.

**Verification** — Table-test all specification reasons and ensure no automatic later search or weakened media checks.

## Recovery and scheduled operations

### T072 — Reconcile interrupted jobs

- Status: APPROVED
- Dependencies: T067, T070
- References: ARCH-026, ARCH-028, ARCH-029, REQ-006, REQ-007, REQ-042, REQ-054

**Scope and acceptance** — Restore primary FIFO and eligible running work from SQLite and qBittorrent. Cancel queued owner work, restore controls and preserve original deadlines. Resolve send evidence before retry.

**Verification** — Restart at every state including partial remux, pending cleanup and ambiguous send. Check a minute-20 restart with five minutes downtime.

### T073 — Shut down gracefully

- Status: APPROVED
- Dependencies: T072, T007, T024
- References: ARCH-028, REQ-042, REQ-061

**Scope and acceptance** — Handle SIGINT and SIGTERM, stop intake and dispatch, checkpoint active work and bound sends. Stop media children, preserve remote progress where available and close resources within 30 seconds.

**Verification** — Signal a controlled process at download, remux and send. Reopen persisted state and verify no duplicate send or orphan process.

### T074 — Expire completed job records

- Status: APPROVED
- Dependencies: T015, T056, T064
- References: ARCH-023, ARCH-032, REQ-045

**Scope and acceptance** — Purge only eligible terminal rows after 48 hours at startup and daily. Exclude unresolved deliveries and pending cleanup.

**Verification** — Seed boundary times and protected states. Verify history, file identifiers and active rows survive repeated sweeps.

### T075 — Report dependency health

- Status: APPROVED
- Dependencies: T019, T021, T024, T052, T043
- References: ARCH-044, ARCH-061, REQ-061, REQ-062

**Scope and acceptance** — Probe SQLite, Redis, external APIs, disk and manager health without overlapping expensive operations. Emit bounded owner alerts with recovery events.

**Verification** — Simulate healthy, unavailable and recovered components. Verify health probes do not retry and transient recovered requests do not alert.

### T076 — Degrade unavailable features

- Status: APPROVED
- Dependencies: T068, T075
- References: ARCH-014, ARCH-055, REQ-062

**Scope and acceptance** — Preserve independent operations and bound active service recovery waits to 60 seconds within the main deadline. Restore functions on reconnect.

**Verification** — Use isolated failure tests for each dependency, including Redis write rejection and service recovery at 45 versus over 60 seconds.

### T077 — Wire scheduled maintenance

- Status: APPROVED
- Dependencies: T022, T026, T057, T064, T072, T074, T075, T017
- References: ARCH-030, ARCH-031, ARCH-032, ARCH-047, REQ-008, REQ-010, REQ-044, REQ-045, REQ-061

**Scope and acceptance** — Register the agreed sweeps, health and memory checks, delivery expiry, alert summaries and backup schedules. Check overdue work after recovery.

**Verification** — Use controlled triggers to verify every interval and 04:00 local backup, restart registration, non-overlap and shutdown.

### T078 — Assemble the bot lifecycle

- Status: APPROVED
- Dependencies: T073, T076, T077
- References: ARCH-001, ARCH-002, ARCH-003, ARCH-007, ARCH-028, ARCH-053, REQ-042, REQ-061

**Scope and acceptance** — Bind actual service dependencies in bootstrap. Validate startup, recover before intake and run exactly one polling consumer with the manager and maintenance.

**Verification** — Boot against isolated adapters, exercise /start and orderly shutdown, then force a critical startup failure and verify resource closure.

## Container delivery and release verification

### T079 — Guard startup migrations

- Status: APPROVED
- Dependencies: T016, T017, T024
- References: ARCH-018, ARCH-046, ARCH-047

**Scope and acceptance** — Check for pending revisions, protect an existing database before upgrade and run Alembic on each bot start. Prevent launch on migration failure and alert on backup errors.

**Verification** — Exercise fresh, current, populated older and failing schemas. Check backup counts and absence of automatic downgrade.

### T080 — Build the runtime image

- Status: APPROVED
- Dependencies: T078, T079
- References: ARCH-004, ARCH-005, ARCH-036, ARCH-048

**Scope and acceptance** — Use matching pinned slim stages, frozen production sync, FFmpeg tools, unprivileged user, entrypoint and build exclusions.

**Verification** — Build in isolation. Inspect image contents, executable permissions, absence of secrets and development tools, and signal delivery.

### T081 — Define container defaults

- Status: APPROVED
- Dependencies: T080
- References: ARCH-038, ARCH-040, ARCH-043, ARCH-044, ARCH-045, REQ-013

**Scope and acceptance** — Define bot service, bridge, persistent database and backup volumes, local log rotation, health and restart policies, 45-second stop grace and shared media binding.

**Verification** — Render Compose with dummy settings. Check effective logging, ports, mount permissions and graceful shutdown locally.

### T082 — Configure Redis service

- Status: APPROVED
- Dependencies: T081
- References: ARCH-012, ARCH-013, ARCH-038, ARCH-040, REQ-013

**Scope and acceptance** — Add authenticated internal Redis with separate AOF volume, every-second sync, disabled snapshots, 64 MB and noeviction.

**Verification** — Check isolated restart persistence, TTL expiry, memory rejection and absence of a published port.

### T083 — Configure Prowlarr service

- Status: APPROVED
- Dependencies: T081
- References: ARCH-038, ARCH-040, REQ-013, REQ-049

**Scope and acceptance** — Provide authenticated loopback administration on 9696, persistent configuration and internal service access without media mounts.

**Verification** — Inspect rendered configuration and verify private access with an isolated authorized fixture.

### T084 — Configure qBittorrent service

- Status: APPROVED
- Dependencies: T081
- References: ARCH-038, ARCH-040, ARCH-041, REQ-013, REQ-060

**Scope and acceptance** — Provide authenticated loopback Web UI on 8080, persistent configuration, writable media and fixed 6881 TCP/UDP without random ports, UPnP or NAT-PMP.

**Verification** — Inspect mappings and settings in isolation. Verify shared paths and no database mount. Do not expose a live host.

### T085 — Configure local Telegram service

- Status: APPROVED
- Dependencies: T081
- References: ARCH-038, ARCH-040, REQ-013, REQ-015

**Scope and acceptance** — Use the official local server, persistent data and read-only media at the common path. Keep port 8081 internal.

**Verification** — Check container identity, local-path visibility, rejected writes and internal endpoint using controlled credentials only.

### T086 — Verify the integrated stack

- Status: APPROVED
- Dependencies: T082, T083, T084, T085
- References: ARCH-038, ARCH-040, ARCH-043, ARCH-044, ARCH-045, REQ-013, REQ-015, REQ-042

**Scope and acceptance** — Test five services together, per-container health, authenticated access, log limits, shared storage, manual stops and restart recovery.

**Verification** — Run isolated Compose checks without production accounts. Verify health transitions, no unintended public ports and ownership across restart.

### T087 — Measure resource feasibility

- Status: BLOCKED
- Dependencies: T086
- References: ARCH-013, ARCH-037, ARCH-043, ARCH-048, REQ-014, REQ-044

**Scope and acceptance** — Measure CPU, RAM and peak storage on a representative constrained host including simultaneous remux input/output, retained delivery, logs, backups and AOF rewrite.

**Evidence** — [Constrained container measurements](verification.md). The target 10 GB host and worst-case concurrent workload remain unverified.

**Verification** — Record actual peaks on one core, 1 GB RAM and 10 GB disk. Report any OOM, reserve violation or untested condition before readiness claims.

### T088 — Run acceptance regressions

- Status: BLOCKED
- Dependencies: T086, T016
- References: ARCH-050, ARCH-051, REQ-032, REQ-040, REQ-042, REQ-046, REQ-060

**Scope and acceptance** — Exercise the full specification acceptance table with controlled accounts, authorized media and deterministic failures. Map each scenario to evidence.

**Evidence** — [Acceptance coverage](verification.md). Real authorized end-to-end account scenarios are outstanding.

**Verification** — Run the full suite including real SQLite, Redis and FFmpeg integration tests. Record missing coverage, skips and failed scenarios separately.

### T089 — Enforce CI checks

- Status: APPROVED
- Dependencies: T004, T088
- References: ARCH-049, ARCH-050, ARCH-051, ARCH-052

**Scope and acceptance** — Define pull request and main checks for lint, formatting, strict typing and tests with the aggregate branch-aware coverage gate. Provide isolated test services.

**Verification** — Inspect workflow conditions and exercise passing and failing checks in a controlled environment. Verify failure prevents publication.

### T090 — Define private image publishing

- Status: APPROVED
- Dependencies: T080, T089
- References: ARCH-049

**Scope and acceptance** — Describe the gated main-branch GHCR build with commit SHA tags, private visibility and no deployment SSH credentials.

**Verification** — Inspect workflow permissions, tag derivation and failure paths. Dry-run locally without pushing images or changing repository settings.

### T091 — Document manual operations

- Status: APPROVED
- Dependencies: T087, T090
- References: ARCH-038, ARCH-040, ARCH-045, ARCH-046, ARCH-047, ARCH-049

**Scope and acceptance** — Document configuration, SSH tunnels, provider checks, manual image selection, migration backup, schema-compatible rollback, restore and recovery diagnostics.

**Verification** — Rehearse instructions on a disposable stack with dummy secrets. Record evidence and blockers. No deployment, push or live change.

## Traceability index

Primary task references. Cross-cutting rules also apply to downstream work.

| Source | Tasks |
| --- | --- |
| ARCH-001 | T002, T007, T078 |
| ARCH-002 | T002, T007, T078 |
| ARCH-003 | T007, T078 |
| ARCH-004 | T001, T080 |
| ARCH-005 | T001, T002, T080 |
| ARCH-006 | T023, T025, T027, T030, T035, T061, T062, T068, T071 |
| ARCH-007 | T023, T078 |
| ARCH-008 | T027, T028, T030, T034, T038, T061, T068 |
| ARCH-009 | T028, T034, T035 |
| ARCH-010 | T020, T026, T029, T033 |
| ARCH-011 | T021, T026, T028, T029, T033 |
| ARCH-012 | T082 |
| ARCH-013 | T021, T082, T087 |
| ARCH-014 | T020, T021, T029, T033, T076 |
| ARCH-015 | T008 |
| ARCH-016 | T008 |
| ARCH-017 | T008, T011, T036, T037, T063 |
| ARCH-018 | T009, T016, T079 |
| ARCH-019 | T008 |
| ARCH-020 | T010, T011, T012, T013, T015 |
| ARCH-021 | T010, T011, T015, T016 |
| ARCH-022 | T012, T013, T015, T016 |
| ARCH-023 | T074 |
| ARCH-024 | T007, T047, T051, T052, T067 |
| ARCH-025 | T055, T069 |
| ARCH-026 | T014, T015, T047, T056, T059, T060, T063, T067, T072 |
| ARCH-027 | T051, T052, T053, T055 |
| ARCH-028 | T053, T072, T073, T078 |
| ARCH-029 | T064, T071, T072 |
| ARCH-030 | T022, T077 |
| ARCH-031 | T022, T077 |
| ARCH-032 | T022, T057, T059, T069, T074, T077 |
| ARCH-033 | T018, T031, T039, T043 |
| ARCH-034 | T018, T019, T044, T047, T062 |
| ARCH-035 | T031, T032, T039, T043, T049 |
| ARCH-036 | T048, T049, T050, T080 |
| ARCH-037 | T045, T046, T056, T057, T087 |
| ARCH-038 | T081, T082, T083, T084, T085, T086, T091 |
| ARCH-039 | T005 |
| ARCH-040 | T081, T082, T083, T084, T085, T086, T091 |
| ARCH-041 | T084 |
| ARCH-042 | T006, T024 |
| ARCH-043 | T081, T086, T087 |
| ARCH-044 | T075, T081, T086 |
| ARCH-045 | T081, T086, T091 |
| ARCH-046 | T079, T091 |
| ARCH-047 | T017, T077, T079, T091 |
| ARCH-048 | T080, T087 |
| ARCH-049 | T089, T090, T091 |
| ARCH-050 | T003, T088, T089 |
| ARCH-051 | T003, T088, T089 |
| ARCH-052 | T004, T089 |
| ARCH-053 | T002, T007, T078 |
| ARCH-054 | T015, T054, T070 |
| ARCH-055 | T026, T076 |
| ARCH-056 | T064 |
| ARCH-057 | T066 |
| ARCH-058 | T040, T041, T042, T058, T060 |
| ARCH-059 | T013, T039, T065 |
| ARCH-060 | T028, T054, T070 |
| ARCH-061 | T024, T026, T075 |
| ARCH-062 | T025, T053 |
| ARCH-063 | T044, T056, T058, T060, T067 |
| REQ-001 | T010, T025, T027 |
| REQ-002 | T005, T025, T027 |
| REQ-003 | T026, T027 |
| REQ-004 | T025, T027 |
| REQ-005 | T005, T025, T027 |
| REQ-006 | T025, T072 |
| REQ-007 | T025, T053, T072 |
| REQ-008 | T026, T077 |
| REQ-009 | T024, T026 |
| REQ-010 | T026, T077 |
| REQ-011 | T010, T031, T032, T033 |
| REQ-012 | T018, T039, T043, T044, T067 |
| REQ-013 | T081, T082, T083, T084, T085, T086 |
| REQ-014 | T046, T087 |
| REQ-015 | T023, T062, T085, T086 |
| REQ-016 | T049, T050, T062 |
| REQ-017 | T048, T049, T050 |
| REQ-018 | T042 |
| REQ-019 | T041 |
| REQ-020 | T041 |
| REQ-021 | T041 |
| REQ-022 | T042 |
| REQ-023 | T041 |
| REQ-024 | T042 |
| REQ-025 | T042, T060 |
| REQ-026 | T005, T047, T059 |
| REQ-027 | T005, T047, T059 |
| REQ-028 | T047, T059 |
| REQ-029 | T005, T019, T047, T059 |
| REQ-031 | T030, T034 |
| REQ-032 | T069, T070, T088 |
| REQ-033 | T028, T031, T034 |
| REQ-034 | T010, T028, T032, T035, T068 |
| REQ-035 | T032, T038, T068 |
| REQ-036 | T038, T061, T068 |
| REQ-037 | T030, T034 |
| REQ-038 | T011, T036 |
| REQ-039 | T012, T037, T038, T063, T064 |
| REQ-040 | T005, T014, T015, T051, T052, T055, T067, T068, T069, T070, T088 |
| REQ-041 | T013, T063, T065, T066 |
| REQ-042 | T014, T015, T072, T073, T078, T086, T088 |
| REQ-043 | T014, T054, T070 |
| REQ-044 | T046, T057, T077, T087 |
| REQ-045 | T045, T046, T056, T057, T064, T067, T074, T077 |
| REQ-046 | T014, T062, T063, T064, T071, T088 |
| REQ-047 | T005, T047, T062, T064 |
| REQ-048 | T042, T052, T060, T067 |
| REQ-049 | T039, T058, T065, T083 |
| REQ-050 | T040, T043, T044, T058 |
| REQ-051 | T040, T058 |
| REQ-052 | T060, T071 |
| REQ-053 | T027 |
| REQ-054 | T053, T066, T072 |
| REQ-055 | T066, T068 |
| REQ-056 | T048, T049, T050, T060 |
| REQ-057 | T049, T050 |
| REQ-058 | T041, T049 |
| REQ-059 | T042, T058 |
| REQ-060 | T044, T045, T056, T058, T067, T084, T088 |
| REQ-061 | T006, T017, T024, T056, T073, T075, T077, T078 |
| REQ-062 | T019, T020, T021, T033, T036, T037, T065, T071, T075, T076 |
| REQ-063 | T029, T030, T061, T069, T071 |
| REQ-064 | T005, T029, T061 |
