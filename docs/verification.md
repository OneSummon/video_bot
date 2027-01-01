# Release verification record

Local review on 2026-12-31. No production credentials, public listeners, live delivery, deployment or registry publication were used. This is not a production readiness sign-off.

## T079–T086

- Built the multi-stage image with Docker Engine 29.9.1 and Compose 5.6.0. The Python base resolved to 3.14.11-slim. The process ran as UID/GID 1000. SQLite reached 0005_download_jobs. The guard tests cover empty, current, older and backup-failure startup paths.
- Rendered the production Compose model with dummy environment values. The test override removed every host port, made the bridge internal, used a disposable project directory, dummy values and fresh volumes. The real local Telegram server rejected the dummy token. For the polling lifetime test only, a local HTTP fixture in the bot container answered getMe, getUpdates and sendMessage. The final image processed a synthetic /start update and issued sendMessage. The real local server remained running for file access and health checks. No authorized Telegram account was available for an actual send.
- Observed all five services healthy. Unauthorized indexer and torrent listing returned HTTP 401 and 403 respectively. qBittorrent used port 6881 and PortForwardingEnabled=false. Redis reported appendonly yes, appendfsync everysec, snapshots disabled, maxmemory 67108864 and noeviction. A key survived a Redis restart.
- qBittorrent UID 1000 created a shared file, bot and Telegram read it, and Telegram writes failed with a read-only filesystem error. Bot logging used the local driver, three compressed 10m files. A manual bot stop exited 0 without OOM. A separately restored daily backup returned integrity_check=ok and the expected revision.
- Still requires an authorized end-to-end account test, including real service credentials, a playable send through the local server, authenticated indexer search and selective transfer, and interruption with a real transfer in flight.

## T087

The host had 15.49 GiB RAM and a 147 GiB filesystem. A temporary Compose override applied the following separate quotas. These are measurements, not deployment defaults. CPU quotas total one logical CPU. RAM limits total 1024 MiB. The provider's 10 GB disk and effective CPU speed were not reproduced.

| Service | CPU quota | Memory limit MiB | cgroup memory.peak bytes | OOM kills |
| --- | ---: | ---: | ---: | ---: |
| bot including FFmpeg | 0.55 | 352 | 369098752 | 0 |
| Redis | 0.10 | 160 | 10182656 | 0 |
| qBittorrent | 0.10 | 128 | 18034688 | 0 |
| Prowlarr | 0.15 | 240 | 90562560 | 0 |
| Telegram API | 0.10 | 144 | 12697600 | 0 |

FFmpeg generated a synthetic 720p test pattern with silent AAC, looped it into a 1,703,462,250-byte MKV and stream-copied to a 1,703,663,376-byte faststart MP4. FFprobe confirmed H.264 and AAC. A Redis AOF rewrite and daily backup were requested while processing. A retained copy was added after remux. The shared directory then measured 5,115,296,115 apparent bytes including the fixture. The bot hit its memory ceiling with page-cache pressure. Per-container peaks are not a simultaneous total. No measurement establishes worst-case headroom with a full Redis dataset, live transfers, accumulated logs, backups and actual 10 GB storage. Repeat on the target class before enabling production.

## T088 acceptance evidence

| Specification scenarios | Automated evidence | Remaining boundaries |
| --- | --- | --- |
| 001–010, 053, 061 | test_access, test_access_alerts, test_telegram_access, test_admin_notices | Real recipient and group updates |
| 011, 031, 033–039, 063–064 | test_discovery, test_delivery, test_favorites, test_history | Live localization, poster rendering, timed UI |
| 012–029, 048–052, 056–060 | test_pipeline, test_http, test_discovery | Live provider metadata, real selective transfer and 2000 MB send |
| 032, 040–043, 054–055 | test_delivery, test_jobs, test_pipeline, test_job_states | Restart at every stage, full queue under real update traffic |
| 044–047 | test_pipeline, test_delivery | Real in-flight loss and storage pressure |
| 061–062 | test_admin_notices, test_redis_cache, test_scheduler, test_backup, test_bootstrap, test_delivery | Multi-service failure and recovery under load |

The final local run passed 130 tests with 84.19% branch-aware aggregate coverage and resource warnings promoted to errors. Ruff, strict mypy and applicable pre-commit hooks passed. The isolated test project and synthetic media were removed after verification.

Run the complete suite with pytest using the configured branch coverage gate. Do not waive missing live scenarios on the basis of aggregate coverage.

## T089–T091

Local equivalents of formatting, lint, strict typing, tests and Docker build are available without publication. GitHub-hosted execution, branch protection, registry privacy and release access are external checks. See [operations.md](operations.md) for private manual release and restore procedures.
