# Personal Video Bot — functional specification

APPROVED · 2026-12-31

## 1. Project overview

A private Telegram bot lets one person find a film or series by title, select a film or episode and receive a playable video from an authorized source. The owner can test the same experience temporarily.

## 2. Goals and non-goals

Keep selection automatic after the user requests a video. Show what is happening, bound the wait and release local storage after delivery. The bot tracks delivery, not playback. It provides neither a public catalog nor a permanent local media library.

## 3. Scope

This document consolidates the interview decisions. Later clarifications supersede earlier proposals. REQ-030 is intentionally absent because question 30 selected the interview format. REQ-032 includes the progress clarification and REQ-064 includes the final cooldown. Section 27 defines acceptance scenarios. Section 29 records unresolved boundaries.

## 4. Actors and permissions

**REQ-001** — Only the primary user has standing access to search and delivery. The owner is a different person. There is no public enrollment or monetization.

**REQ-004** — The owner receives administrative alerts and controls test mode. Normal user functions require test mode for the owner. The primary user retains access throughout.

**REQ-054** — A new primary user download takes precedence over an owner test download. Cancel the latter automatically, notify the owner and clean up before starting the new job. If transmission to Telegram has begun, ask the primary user to wait. The owner cannot interrupt the primary user's job.

## 5. Domain terminology

See the [glossary](../GLOSSARY.md). A search result identifies a title. A release supplies one or more files. A delivery job concerns one film or episode and may try several releases. A confirmed delivery includes explicit recipient confirmation under REQ-046.

## 6. Infrastructure constraints

**REQ-013** — Run the bot, Prowlarr and qBittorrent in separate Docker Compose containers on one server with an internal network and shared download storage. Include the local Telegram server defined in REQ-015.

**REQ-014** — Target one 3–3.3 GHz core, 1 GB RAM, 10 GB NVMe and a 1 Gbit/s link. Actual free storage is lower than total capacity. Feasibility under load remains unverified.

## 7. External integrations

**REQ-011** — TMDB provides metadata only, including title search, posters, seasons and episodes.

**REQ-012** — Prowlarr searches authorized releases. qBittorrent Web API controls selective downloads. Telegram delivers the resulting video. Delete local media after confirmed delivery.

**REQ-015** — Use the official Local Telegram Bot API Server in its own container with access to the shared media path. Send by local path. Exclude target videos over 2000 MB and never split them.

## 8. Authentication and authorization

**REQ-002** — Check the configured Telegram user ID on every interaction, including commands and button presses. Username changes do not affect access. No password or registration is required.

**REQ-003** — Give outsiders no reply or access. Notify the owner under REQ-008–010 subject to the Redis outage exception in REQ-062.

**REQ-005** — Owner-only commands: `/test_on` enables access for 60 minutes, `/test_on 30` illustrates a custom duration in minutes, `/test_off` ends it early and `/test_status` shows state and time remaining. Access expires automatically. Accept only whole minutes from 1 to 1440 inclusive by default. A valid repeat activation resets the duration from the time of the command. Reject invalid input without changing the current state or expiry.

**REQ-006** — Keep test mode in memory. Every application start disables it.

**REQ-007** — Manual deactivation or expiry blocks new owner requests. Let an existing owner job finish, including delivery, subject to primary user priority. Leave primary user jobs untouched. Cancel any queued owner jobs on deactivation.

**REQ-053** — Support private chats only. Ignore group and supergroup messages, leave groups upon addition and notify the owner. Channels are unsupported.

## 9. Telegram user interface

**REQ-031** — Show search, favorites and history on `/start`. Accept a title directly. No downloads tab. The final menu incorporates REQ-037.

```text
🍿 Привет! Что будем смотреть сегодня?
Отправь название фильма или сериала 👇

🔍 Поиск по названию
⭐ Избранное     📜 История
```

**REQ-032** — Edit one status message every five seconds during download. Show search, connection, download, preparation and sending stages in that message. Include title, applicable season and episode, audio version, resolution, progress bar, percentage, transferred and total size, speed, estimated time left and cancellation where available. Keep the message at 100% through preparation and sending. Show the requester their waiting videos in order, with queue count and capacity, in the same message. Offer «📋 Управление очередью» and «🗑 Очистить очередь» alongside active cancellation when available. Delete the status after confirmed delivery, retain the video and create a fresh status for the next job if present.

```text
📥 Загружаю видео…
📺 Во все тяжкие · Сезон 2 · Серия 5
🎙 Официальный дубляж · 1080p
▓▓▓▓▓▓░░░░ 60%
720 МБ / 1,2 ГБ · 5,4 МБ/с
Осталось примерно 1 мин 30 сек
❌ Отменить загрузку
```

## 10. Search and metadata

**REQ-033** — Search movies and series together by Russian or original title. Use TMDB relevance order. Show the total, type, title and release year, five results per page. Edit the same message for previous and next pages with a page indicator. Open the selected card. Suggest changing the query if empty. For expired search controls, show «Повтори поиск, пожалуйста» via a callback notification and remove obsolete controls when possible.

**REQ-037** — Title search is the only discovery route. Remove movie and series browsing tabs, collections, genres, recommendations and random selection. Favorites and history remain available.

## 11. Movie and TV series navigation

**REQ-034** — Cards show poster, localized and original titles, release year or series years, TMDB rating, countries, genres, duration and synopsis. Prefer Russian descriptions, shorten long text and hide missing optional fields. Series include status, season and episode counts and typical episode length. Offer «Получить фильм» or «Выбрать сезон», a favorite toggle, back with position restored and home. Search releases only on a specific video request.

**REQ-035** — List TMDB seasons in ascending order with episode counts and a separate specials entry for season zero. Display episodes three across, 24 per page. Mark delivered episodes ✅ and unreleased episodes 🔒. Block unreleased selections. Selecting an available episode immediately requests it, including previously delivered episodes. Offer return to seasons and home.

**REQ-036** — Caption delivered videos with title, year, audio version, resolution and size. Include season, episode and episode title for series. Films offer favorite toggle, card and home. Episodes offer next episode, episode selection, series card and home. One tap requests the next regular episode across season boundaries. Skip specials and hide the action if the next episode is absent or unreleased. Never start automatically.

## 12. Favorites and delivery history

**REQ-038** — Keep a persistent, separate list per user combining movies and entire series. Toggle membership on cards. No duplicates or artificial cap. Newest additions first, five per page. Open the card on selection.

**REQ-039** — Accept explicit receipt confirmation under REQ-046 for history even without a Telegram response. Persist separate histories of confirmed deliveries only, newest delivery first, five entries per page with no artificial cap. Group each series into one entry while retaining all delivered episode marks. Show the last delivered episode and offer its successor on the card, even when a repeat moves the position backward. Confirm before clearing history. Clearing removes episode marks and preserves favorites.

## 13. Video source selection

**REQ-049** — Search all owner-configured, pre-verified Prowlarr sources automatically. The owner verifies in advance that the relevant content may be obtained and delivered automatically. A source listing alone does not establish permission. Only use content authorized for the requested delivery. No separate allowlist, tag or per-request owner approval. Notify the user if no eligible source exists.

**REQ-050** — Accept single episodes, season packs and full series. Inspect the file list and select only the target episode, allowing technically necessary neighboring pieces. Ignore extras, samples and unrelated files. Apply the size cap to the target, independent of pack size. If a target file remains ambiguous, offer the requester a paginated choice among safe video files under the size cap, limited to the requested season when the folder identifies it. If the identified target exceeds the cap after the requester selected a release, try other eligible releases only when their explicit, unambiguous voice attribution matches the selected release. Respect the existing attempt and deadline limits. If no such release succeeds, state the size and offer other eligible releases for requester selection instead of unrelated files. Recheck the chosen file and account for actual selective download storage needs.

**REQ-051** — Match Russian or original title, release year, movie versus series and applicable season and episode numbers. Reject films with a missing year or a year different from TMDB. For series, also accept the TMDB release year of the requested season if all other required fields match. Match each title in a slash-separated list against the Russian or original title. For series, allow the full title followed by a punctuated season subtitle when the remaining identity criteria match. Do not rely on external catalog IDs for title matching.

**REQ-018** — Prefer 1080p, then 720p, then 480p, then unknown resolution within each audio and seed tier. Verify unknown resolution before delivery.

**REQ-019** — Require Russian audio. Inform the user when unavailable.

**REQ-020** — Require full Russian dubbing for foreign works and original Russian audio for Russian-language works. Exclude voice-over translations.

**REQ-021** — Prefer official dubbing to other full dubbing.

**REQ-022** — Dubbing priority precedes resolution. Official 480p outranks other full dubbing at 1080p when otherwise eligible.

**REQ-023** — Treat confirmed full dubbing of unknown official status as other full dubbing. For unclear foreign audio, allow a requester-selected release and audio track as described in REQ-058. Never present the user's selection as independently verified.

**REQ-024** — Reject missing seed counts. Require at least three seeds except under REQ-025. Prefer more seeds when tier and resolution match.

**REQ-025** — Try eligible releases in this order, moving on after failure within the attempt and time budgets.

| Tier | Audio | Seeds |
| --- | --- | --- |
| 1 | Official full Russian dub | 3 or more |
| 2 | Official full Russian dub | 1–2 |
| 3 | Other full Russian dub | 3 or more |

Exclude zero seeds. Russian originals use the ordinary three-seed threshold and resolution order.

**REQ-059** — Before downloading video, establish identity, episode where applicable, required audio version, target size within the cap, seed eligibility and free space. If search results omit the target file size, obtain it from torrent metadata before downloading video. Reject known incompatibilities. Unknown codecs, exact resolution or track composition may be verified after download. Prefer confirmed technical details when otherwise equal. Failed downloads consume the same budgets. For TMDB Russian originals only, a release without explicit audio evidence may proceed provisionally unless contradicted by metadata. In that case, accept a sole untagged audio track without contradictory markers as a presumed Russian original and label it as presumed in delivery. For foreign works with unverified audio, permit download only after the requester chooses the release. After download, show selectable audio tracks and require the requester to identify a full Russian dub. Exclude tracks with explicit foreign-language or voice-over indicators. Record the choice as requester-selected, not independently verified. Wait at most five minutes and within the existing job deadline.

## 14. Media compatibility requirements

**REQ-016** — Deliver only videos suitable for Telegram's built-in player using `sendVideo`. No document fallback.

**REQ-017** — Accept MP4, MKV or AVI and produce MP4 with H.264 video and AAC audio up to 2000 MB. Copy compatible streams and transcode incompatible streams when necessary. Bound preparation by the job deadline, available disk space and output size. If preparation reaches the size limit, try a different release only when its explicit voice attribution matches the track chosen by the requester. Reject incomplete or unverified output.

**REQ-056** — Inspect the actual container, video and audio streams, codecs, resolution, language and final size before sending. Use source and track evidence for dubbing type and status. On mismatch, discard the attempt's temporary data and try another release within budget.

## 15. Download management

**REQ-040** — Allow one running job across users and a configurable queue of up to five waiting jobs by default. Process requests sequentially in arrival order, subject to REQ-054. Normally start the next job after the previous job finishes and its required cleanup completes. An uncertain delivery releases the slot while awaiting a response under REQ-046. Keep navigation, search, favorites and history available. Reject duplicate requests for the same film or episode already running or waiting for the requester. Notify the user when the queue is full. Allow removal of individual waiting requests and require confirmation to clear the waiting list. Clearing leaves the active job untouched. Continue after a failed job once required cleanup completes. Apply REQ-054 for cross-user conflicts and REQ-055 for reuse.

**REQ-048** — Try at most five distinct releases per request by default. Group listings with the same torrent infohash across sources and count them as a single attempt. Show the attempt number when switching, for example «🔄 Ищу другой источник видео… Попытка 2 из 5». Never retry a failed release within that request. Stop earlier if the deadline expires.

## 16. Media processing

**REQ-057** — Keep one main H.264 video stream and one eligible Russian AAC track selected by the agreed audio priorities. Among equally eligible tracks prefer one flagged as default. If none is flagged, select the first eligible track in file order. Strip all other audio, subtitles, attachments and extras, including from MP4 inputs. When the requester selects an unverified foreign track, use that specific track instead of the automatic default.

**REQ-058** — When the sole audio track has no language tag, accept a source description confirming the required Russian dub or Russian original. For a TMDB Russian original, accept a sole untagged track without contradictory markers as a presumed Russian original and disclose the assumption. For foreign works with unclear audio, require explicit requester selection of the release and then an eligible track, with an instruction to select a full Russian dub. Reject tracks explicitly marked foreign-language, voice-over or commentary. Inform the requester that the choice is not independently verified.

## 17. Telegram video delivery

**REQ-046** — After the initial send, allow up to three retries on confirmed temporary failures after 5, 15 and 30 seconds respectively. Report the retry number. Retain the prepared file without downloading again. Do not retry permanent failures or an uncertain delivery automatically. Start no retry after the main deadline. On final failure clean up and offer retry and home.

If the send outcome is unknown, record `DELIVERY_UNKNOWN`. Once communication is available, identify the requested video and ask «Проверь, пожалуйста, появилось ли видео в чате». Offer «✅ Видео получено» and «🔄 Отправить повторно».

- Explicit confirmation completes the job and updates history. Never cache an unverified file identifier.
- Only an explicit resend request permits another send. Reuse the retained file if available. Otherwise offer a fresh acquisition. Treat a resend requested after the original deadline as a new request.
- Start the configurable ten-minute response window when the confirmation prompt is successfully sent. Neither waiting for connectivity nor waiting for a response blocks the queue or extends the original send deadline. Accept explicit confirmation even after file deletion. A missing file requires a new request for delivery.

## 18. File ID reuse

**REQ-041** — Save the Telegram `file_id`, video characteristics and originating Prowlarr source identifier in `video_cache` after successful delivery without artificial expiry. Reuse only while permission remains valid. On confirmed source disablement or removal, invalidate all associated cache entries, preserving history and favorites. On the next request automatically search other authorized sources. A temporary Prowlarr outage does not invalidate entries. On confirmed invalidity, invalidate the cached identifier, preserve delivery history and automatically request normal acquisition under REQ-055. Save the replacement identifier on successful delivery. A transient network failure does not invalidate the identifier.

**REQ-055** — Permit authorized reuse during an active job without occupying its slot or interrupting it. For a confirmed invalid identifier, start acquisition when idle or append to the FIFO queue without another user action. Apply REQ-040 duplicate and capacity checks and REQ-054 owner priority rules, including the exception for a send already in progress.

## 19. Storage management and cleanup

**REQ-044** — Before download, budget for the target, necessary neighboring data, possible simultaneous remux output and a mandatory 1 GB free reserve. If insufficient, remove unused bot temporary files and recheck. Then seek a smaller eligible video. Notify the user if none fits.

**REQ-045** — Delete temporary job files after confirmed delivery, cancellation or terminal failure. Protect files still in use. For an unanswered uncertain delivery, retain the prepared file for reuse until the earlier of 60 minutes from entering `DELIVERY_UNKNOWN` or 10 minutes from successful dispatch of the confirmation prompt. Both intervals are configurable. The absolute limit applies even if Telegram remains unreachable. Count retained files against available space for subsequent jobs. At expiry remove temporary data without inferring receipt or resending.

**REQ-060** — Mark bot-created torrents, stop them on download completion and retain input through delivery confirmation or terminal failure/cancellation. Remove the bot torrent and temporary files on completion or abandonment. Never manage unrelated torrents or delete outside the dedicated working directory. Exclude sources whose obligations conflict with this lifecycle. For consecutive episodes from one release, use independent jobs. After confirmed delivery, remove the owned torrent and temporary files and verify removal before adding the same infohash for the next episode. Never add a conflicting torrent while cleanup is incomplete.

## 20. Timeouts and retry policies

**REQ-026** — Allow 60 seconds for torrent metadata, 120 seconds after metadata for the target to start downloading and 180 seconds without progress thereafter. Only increased downloaded bytes of the target reset the stall timer. Stop and clean up a timed-out attempt before switching.

**REQ-027** — Bound each download by target size and a 30-minute absolute ceiling. Independent stall, startup and overall limits still apply.

**REQ-028** — From the start of target transfer, use seconds and bytes with the following defaults. The speed is a calculation input, not an instantaneous cutoff.

```text
download_seconds = min(1800, max(300, target_bytes / 1250000))
```

**REQ-029** — The 30-minute job budget starts with execution and includes search, metadata, all attempts, switching, validation, remux and sending. Time spent waiting in the queue does not count. No stage resets it. End unfinished acquisition or preparation when exhausted.

**REQ-047** — Only a send already in flight at the main deadline may finish during a further 10 minutes. No new sends or retries in that interval. Stop by 40 minutes total at default settings. Apply uncertain-delivery handling when confirmation is missing.

## 21. Cancellation and recovery

**REQ-042** — After restart, restore the primary user's queue in order and cancel queued owner jobs when test mode resets. An already running owner job remains eligible for recovery under REQ-007 and REQ-054. Automatically recover running work, counting downtime against its original deadline. Notify the user. Repeat interrupted search, resume download where possible, repeat interrupted validation or remux, check recorded delivery state before sending and finish pending cleanup after confirmed delivery. Never blindly resend an uncertain delivery. Restore controls reflecting the current state of active jobs. Keep permanent navigation buttons under delivered videos usable after restart.

**REQ-043** — Until sending begins, offer «❌ Отменить загрузку». Ask for confirmation with progress and a deletion warning. Continue working while awaiting a response. Restore progress after 30 seconds without an answer or on «Продолжить». On confirmed cancellation stop, clean up, release the slot and offer «Повторить» and «Главное меню». Do not switch releases.

Before acting on a job control, verify ownership, current job state and any applicable confirmation deadline. Never repeat a completed action. On a stale press by the authorized requester, use a brief `answerCallbackQuery` notification and refresh or remove obsolete controls where possible. Do not send a separate chat message.

| Current situation | Notification |
| --- | --- |
| Delivered | Видео уже отправлено |
| Cancelled | Загрузка уже отменена |
| Sending began while awaiting confirmation | Видео уже отправляется. Отмена недоступна |
| Confirmation expired | Время подтверждения истекло |
| Job removed | Эта загрузка больше недоступна |

## 22. Error handling

**REQ-052** — Explain whether search returned no releases or releases failed matching. Offer repeat search, episode selection for series and home. If title matching is ambiguous, offer eligible releases for explicit requester selection. Permit manual selection of an otherwise ambiguous video file, while preserving source authorization, identity, size, audio and media validation. Separate release descriptions and audio-track details into readable paragraphs. Do not schedule background searches.

| Reason | Example |
| --- | --- |
| No matching source | Видео пока недоступно. |
| Missing dub | Не удалось найти видео с полным русским дубляжом. |
| Size | Не удалось найти видео подходящего размера. |
| Format | Не удалось найти видео в поддерживаемом формате. |
| Attempts exhausted | Не удалось загрузить видео. |
| Technical failure | Сервис временно недоступен. Попробуй немного позже. |
| Deadline | Не удалось подготовить видео за отведённое время. |

**REQ-062** — Preserve features independent of the failed service. During TMDB outages keep favorites, history and available authorized reuse. During Prowlarr or qBittorrent outages also retain search and cards. Preserve functions independent of FFmpeg if it fails. Reconnect automatically to the local Telegram server. For an active job wait up to 60 seconds for a required service within the overall budget. Resume if possible on recovery, otherwise fail on expiry.

During a Redis outage, notify the owner of the outage and suspend individual unauthorized access alerts and summaries. Continue denying unauthorized requests without replying. Record only rate-limited, anonymized technical events. Resume alerts on recovery without replaying attempts from the outage. Disable caching, navigation context storage and personalization while preserving authorization, downloads and cancellation with confirmation.

## 23. Administrative notifications

**REQ-008** — Alert immediately on an outsider's first attempt within the REQ-010 global limit. Aggregate repeats separately per user for one hour. Send a summary at interval end only if repeats occurred.

**REQ-009** — Include Telegram ID, available username and names, timestamp and interaction type. Include repeat count in summaries. Omit message content, profile images and language settings.

**REQ-010** — Limit individual access alerts to ten per minute globally. Aggregate excess activity with unique user count, interaction count and period. Send at most one overflow summary every five minutes when there is activity. Count each access event in only one notification. Exclude events assigned to overflow from hourly summaries. Restore normal behavior after the burst.

**REQ-061** — Notify the owner on startup, graceful shutdown, crash recovery, TMDB/Prowlarr/qBittorrent/local Telegram outages and recovery, critical disk shortage, cleanup failure, unhandled errors and exhaustion of download attempts. Report Telegram outages after reconnection. Technical alerts do not consume the access alert quota. Group technical failures by component and error type. Repeat an ongoing failure alert at most once every 30 minutes. On detecting recovery, notify the owner immediately and reset suppression for that failure. Exclude successful deliveries, ordinary searches, cancellations and simple absence of matches. Do not expose private search activity, credentials or full traces.

## 24. Interface personalization

**REQ-063** — Use informal Russian, moderate emoji, consistent labels and plain language. Minimize chat clutter by editing messages where possible. Keep delivered videos in chat. Display times in Yekaterinburg time (UTC+5).

**REQ-064** — For eligible primary user greetings, main menus and viewing wishes, use a 30% personalization probability and 70% ordinary wording. Allow at most one affectionate message per 30 minutes. Never repeat the same personalized phrase consecutively. Keep owner tests, progress, errors, cancellations and technical notices neutral. The cooldown can lower the observed share.

| Context | Example |
| --- | --- |
| Ordinary | 🍿 Привет! Что будем смотреть сегодня? |
| Personalized | 🍿 Что сегодня будет смотреть моя Зая? |
| Personalized | 👑 Что сегодня будет смотреть моя принцесса? |
| Personalized | 🎬 Анечка, что посмотрим сегодня? |
| Viewing wish | ❤️ Анечка, приятного просмотра! |

## 25. Configuration requirements

Supply the authorized account ID through configuration. Manage eligible sources in Prowlarr. Keep credentials outside source code. Timeout values are configurable. The following defaults are consolidated for review.

| Setting | Default |
| --- | --- |
| Test access minimum / default / maximum (all configurable) | 1 / 60 / 1440 min |
| Metadata / first target data / stall | 60 / 120 / 180 s |
| Download minimum / maximum | 300 / 1800 s |
| Calculation speed | 1,250,000 bytes/s |
| Waiting jobs, excluding the running job | 5 |
| Distinct release attempts | 5 |
| Job deadline / send extension | 1800 / 600 s |
| Service recovery wait | 60 s |
| Uncertain delivery maximum file retention | 3600 s |
| Uncertain delivery response window | 600 s |
| Cancel confirmation | 30 s |
| Send retry delays | 5 / 15 / 30 s |
| Personalization probability | 30% |

The 1 GB storage reserve, 2000 MB media cap and single-running-job rule remain mandatory. Configuration mechanisms belong in the technical plan.

## 26. Non-functional requirements

Enforce authorization and resource limits across retries and recovery. Keep long operations from blocking navigation. Avoid loading entire videos into memory. Protect credentials and private activity. Bound retries, preserve active files and avoid duplicate delivery when confirmation is uncertain. Validate resource feasibility on the target server before claiming operational readiness.

## 27. Acceptance criteria

Each row is a scenario under default settings. Use controlled accounts, authorized media fixtures and simulated failures. These are acceptance targets, not executed tests.

| REQ IDs | Given | When | Then |
| --- | --- | --- | --- |
| 001, 002, 003, 004 | A primary account, an owner outside test mode and an outsider | Each requests a title after changing username | Only the primary account gets results. The outsider gets no reply and generates an alert. |
| 006, 007, 042 | The owner has one running job and two waiting jobs | The bot restarts within the active deadline | Test mode is off. Both waiting owner jobs are cancelled. Recover the running job subject to primary user priority. |
| 005 | The owner has active test access | The owner enters `/test_on 1` then `/test_on 1440` | Accept both limits. Set expiry to 24 hours from the second command. |
| 005 | Test mode is active or disabled | The owner supplies 0, -1, 1.5, 1441 or abc as the duration | Show a validation error. Preserve the current state and any existing expiry. |
| 005, 006, 007 | The owner tests default and custom access | Access expires, is disabled manually or the bot restarts | Default duration is 60 min, custom 30 min is reported by status. New requests are blocked after deactivation. Running work survives expiry or manual deactivation. Restart disables access. |
| 008, 009 | One outsider sends one command and 99 messages within an hour | The hour ends | One immediate alert and one summary of 99 repeats contain allowed details only. No repeats means no summary. |
| 008, 010 | A repeat attempt is included in an overflow summary | The hourly summary becomes due | Exclude that attempt and omit the hourly summary if no other repeats remain. |
| 010, 061 | The access alert quota is exhausted and a component fails | The same failure recurs after five minutes, clears and then returns | Send the initial technical alert, suppress the repeat, report recovery immediately and alert again on the new failure. |
| 010 | 500 distinct outsiders contact the bot in one minute | The burst ends | At most ten individual alerts appear. Overflow accounts for the rest without exceeding one summary per five minutes. |
| 011, 012, 049 | A verified source has an eligible title | The user opens its card and requests it | Only metadata is fetched before the request. Search, selection and download then proceed without owner confirmation. |
| 013, 014, 015, 016 | The target host runs the four containers | A compatible 2000 MB shared file is sent | Telegram receives playable video by local path. A larger file is excluded without splitting or document fallback. Verify peak memory and disk usage on this host. |
| 017, 056, 057 | MKV or MP4 has H.264, eligible AAC, extra tracks and subtitles | Preparation completes | MP4 contains only the two selected streams without transcoding. Actual incompatible input instead triggers cleanup and fallback. |
| 018, 019, 020, 021, 022, 023 | Candidates include official 480p, unknown-status full Russian 1080p and a voice-over, all with five seeds | Selection runs | Official wins. Without it the confirmed full dub wins. Voice-over alone fails. Russian originals use original sound and descending resolution. |
| 024, 025 | Official options have three and two seeds and another dub has 150 | Attempts fail in order | Try official three, official two, then other 150. Never try zero. With equal tier and resolution prefer more seeds. |
| 026 | An attempt lacks metadata, initial data or subsequent target progress | 60, 120 or 180 seconds respectively elapse | Abandon that attempt and clean up. Other files' progress cannot reset the target timer. |
| 027, 028 | Target sizes are 100, 750 and 2000 decimal MB | Transfer starts | Allow 300, 600 and 1600 seconds respectively. A lower configured speed cannot raise the default ceiling above 1800 seconds. |
| 029, 047 | A job is preparing or sending at minute 30 | The deadline passes | Preparation stops. Only an in-flight send may continue through minute 40. No new retry starts. |
| 031, 033, 037 | A Russian or original title has 12 results | The user types it from home and pages forward | Show mixed ranked pages of 5, 5 and 2 in one message. No browsing or downloads tab. Empty searches suggest a different query. |
| 032, 040 | Episode 1 is running and episodes 2–6 are waiting | The user requests episode 1, 2 or 7 | Neither duplicate is added. Episode 7 triggers a full-queue notice. The single status still shows five waiting episodes in order. |
| 032, 040 | Episodes 2 and 3 are waiting | The user removes 2, then confirms clearing the queue | Only 3 remains after removal. Clearing removes 3 without cancelling episode 1. |
| 032, 040 | Episode 2 follows episode 1 | Episode 1 succeeds or fails and cleanup completes | Episode 2 starts. On success the delivered video remains, the previous status disappears and a new status shows episode 2. |
| 032 | A download reaches 100% | Preparation and sending follow | Update one message every five seconds during download. Retain status through sending and delete it on confirmation. |
| 034, 035 | A series on results page two has specials and 25 episodes in a regular season | The user opens it, navigates and returns | Specials are separate, pages contain 24 and 1, locked episodes cannot start and back restores page two. |
| 036 | The final regular episode of a season is delivered | The next season has a released first episode | Offer it in one tap without auto-start. Hide the action if unavailable. Film deliveries show film actions instead. |
| 038, 039 | A user favorites a series twice and receives episodes 5 then 2 | The bot restarts and the user opens history | One favorite and one history entry persist. Both episodes are marked. Continue offers 3. Confirmed history clearing removes marks only. Owner lists are independent. |
| 029, 040, 042 | One primary user episode is running and five more are waiting | The bot restarts before delivery | Restore all five in order. Only one job runs. After delivery and cleanup the next episode receives its own full 30-minute budget. |
| 040, 054 | One job occupies the slot | Another download is requested | Only a primary request may preempt owner work before sending. Cleanup precedes replacement. An owner cannot cancel primary work. |
| 041, 049 | Two videos originate from one source and a third from another | The first source is disabled or removed | Invalidate only the first two entries. Preserve history and favorites. On request search other authorized sources without manual approval. |
| 041, 062 | Prowlarr is temporarily unreachable | A cached video is requested | Keep the entry. Permit reuse only while the applicable permission remains valid. |
| 041, 055 | Another download is active | Reuse succeeds or encounters a transient network failure | Neither outcome invalidates the identifier or adds a download. The active job continues. |
| 040, 041, 055 | Episode 5 is running and episode 6 is waiting | Telegram rejects the cached identifier for episode 3 as invalid | Preserve history, invalidate the identifier and append episode 3 after 6 automatically. Prevent duplicates and report a full queue if admission fails for lack of space. |
| 041, 054, 055 | The primary user requests a video with a confirmed invalid identifier | The slot is free or an owner test download is running | Start immediately if idle, otherwise apply REQ-054 including its send exception. Cache the new identifier after successful delivery. |
| 042 | A restart occurs 20 minutes into a job with five minutes of downtime | Recovery runs | Ten minutes of main budget remain. Resume eligible work, clean up confirmed sends and never blindly resend uncertain ones. |
| 043 | A cancellation prompt is open | Sending starts before confirmation is pressed | Continue sending, show the callback notification and remove obsolete cancellation controls if possible. |
| 036, 042, 043 | The bot restarts with a running job and previous deliveries | The requester presses an obsolete job control | Show a brief notification without repeating the action or posting a message. Restore current job controls and keep permanent video navigation usable. |
| 033 | A search context has expired | The requester presses a page button | Prompt a new search via callback notification without posting another message. |
| 043 | The user opens cancellation before sending | They confirm, continue or wait 30 seconds | Confirmation stops and cleans up without fallback. Otherwise work continues and progress returns. No cancellation once sending begins. |
| 044, 045, 060 | Input and output together would breach the reserve | Space is checked | Clean unused data and recheck before seeking a smaller file. Notify if none fits. Stop completed torrents and remove only owned data on terminal outcomes. |
| 039, 040, 046 | A send result is unknown and another episode is waiting | The recipient confirms receipt after connectivity returns | The queue can advance before confirmation. Complete the original job and record history without inventing a file identifier. |
| 045, 046, 047 | A send result is unknown | The recipient requests another send | Use the retained file if available, otherwise offer reacquisition. After the deadline handle this as a new request. |
| 039, 045, 046 | Delivery becomes uncertain at minute 0 | The prompt succeeds at minute 55 and receipt is confirmed at minute 63 | Delete the idle file at minute 60. Accept the confirmation and update history without resending. |
| 045, 046 | Telegram remains unreachable | 60 minutes pass after the outcome becomes uncertain | Clean up the file without waiting for prompt delivery. A later resend requires a new request. |
| 044, 045, 046 | A prepared file is retained pending confirmation | The next job checks space and the response window later expires unanswered | Account for retained data, then remove expired temporary files without resending or recording success. |
| 046 | Telegram reports confirmed transient failures | Time permits all retries | Retry the same file after 5, 15 and 30 seconds. Permanent or uncertain failures trigger no automatic retry. |
| 048, 052 | Five different releases fail before the deadline | A sixth option remains | Stop after five, show a Russian explanation and manual retry. Do not silently relax requirements. |
| 051 | All other required fields match | A film lacks a year or has a different year, or a series lists the requested season’s TMDB year | Reject both film variants and accept the season year. |
| 018, 024, 059 | Two releases in one tier have known seed counts | One is 480p and the other lacks resolution and target size | Rank 480p first. Obtain the other target size from torrent metadata before transfer and verify resolution before delivery. Exclude candidates with unknown seed count. |
| 048 | Two sources list the same infohash | The first attempt fails | Skip the duplicate. Four distinct attempts remain under the default limit. |
| 057 | Two equally eligible tracks are present | Only the second is default, or neither is default | Choose the second in the first case and the first in the second case. |
| 040, 050, 060 | Two queued episodes share one release | The first delivery succeeds but torrent removal is delayed | Do not add the same infohash again until removal is confirmed and required cleanup finishes. Then add it afresh for the second episode only. |
| 050, 051 | A 25 GB season includes a matching 1.7 GB episode and extras | The episode is selected | Download that episode plus necessary boundary pieces only. Skip ambiguous matches, wrong years and wrong series. |
| 053 | The bot is added to a group | Group messages arrive | Leave, notify the owner and provide no group functions. |
| 058, 059 | A source confirms dubbing but codecs are unknown | A sole untagged eligible track is found | Accept if compatible. Reject contradictory or ambiguous tracks. Prefer known compatible candidates when otherwise equal. |
| 003, 008, 009, 010, 043, 061, 062 | Redis is offline during an active download | Outsiders send repeated requests and the primary user confirms cancellation | Deny access silently, report the outage to the owner, suppress access alerts and honor cancellation. After recovery resume alerts without replaying outage events. |
| 061, 062 | qBittorrent fails | It returns after 45 seconds or remains down past 60 seconds | Search remains available. Resume eligible work on recovery or fail at timeout. Limit owner alerts and report recovery without exposing queries. |
| 063, 064 | A personalized greeting just appeared | Eligible messages occur at 29 and 31 minutes | The first stays ordinary. The second may use a different affectionate phrase under the 30% rule. Owner and error messages always stay neutral. |

## 28. Out of scope

Public access, monetization, discovery feeds, parallel downloads, playback tracking, video splitting, document delivery and background availability subscriptions are excluded. This document does not select libraries, persistence technology, deployment procedures or implementation tasks.

## 29. Open questions

The interview resolved the recorded functional questions. See the [technical plan](plan.md) for implementation checks.
