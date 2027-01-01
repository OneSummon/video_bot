# Private video bot operations

## Prerequisites

Use Docker Engine 28 or newer, Compose v2 with long-form health checks, and a provider permitting the selected peer traffic. Check RAM, disk, inode availability and service logs before starting. The constrained-host measurements in [verification.md](verification.md) are partial. Do not treat this configuration as a production capacity guarantee.

Use a dedicated private host. Keep TCP 8080 and 9696 on loopback. Permit TCP and UDP 6881 only where allowed. Do not expose ports 6379 or 8081. Disable UPnP and NAT-PMP on the host network. Check Docker's effective firewall rules.

## Provisioning

Prowlarr uses the prowlarr-dns service for DNS over HTTPS via Google and Cloudflare. Compose starts it automatically on a separate bridge without published ports. Check that 172.30.53.0/29 is unused before starting. If it overlaps a host or VPN route, change the subnet, resolver address and Prowlarr DNS address together in compose.yaml. Docker still handles internal service names. Verify resolution with `docker compose exec -T prowlarr nslookup -type=A example.com`. This extra container was added after the five-service resource measurements.

1. Place compose.yaml in /opt/video-bot. Copy .env.example to .env once, set mode 0600 and set the real values locally. Use distinct positive Telegram numeric IDs, a strong Redis password, TMDB API key, Telegram app ID/hash and bot token. The app ID/hash are separate from the token. Never print expanded Compose configuration or put credentials in the repository.
2. Create downloads/ owned by UID/GID 1000 with mode 0755 on a private host. Confirm the local Telegram service can read files created by both writers. Keep the same container path across all three mounts. Do not place other files there.
3. Set BOT_IMAGE to the lowercase private GHCR repository and an approved full commit SHA. Use a read-only registry credential via docker login --password-stdin. Validate with docker compose config --quiet. Check image provenance, digest and support for the host architecture before pulling. The Telegram image packages the telegram-bot-api executable. The other media services use LinuxServer images.
4. Start Redis, Prowlarr, qBittorrent and Telegram first. Use an SSH tunnel from the operator workstation.

```sh
docker compose pull
docker compose up -d redis prowlarr qbittorrent telegram
docker compose ps
ssh -N -L 9696:127.0.0.1:9696 -L 8080:127.0.0.1:8080 operator@server
```

5. In the tunneled UIs enable authentication without LAN bypass. Replace qBittorrent's initial password privately. Set the Web UI port to 8080, peer port to 6881, randomization off, port forwarding off, and disable automatic torrent management and automatic relocation. Check qBittorrent 5 supports MetadataReceived. Confirm unauthenticated API requests are denied. Put the credentials and Prowlarr API key in .env.
6. Only configure sources for which the owner has verified automatic acquisition, delivery, reuse and immediate removal rights for the relevant catalog. Remove incompatible sources. INTEGRATIONS__SOURCES_VERIFIED defaults to false. Enable it only once all enabled sources meet that contract. Reassess whenever scope changes. Disable access before changing permissions. Recreate the bot to apply settings. No source authorization is inferred from a search result.
7. Migrate the bot to the local Bot API according to Telegram's local-server procedure with the previous polling consumer stopped. Run one polling replica. Never run a second instance with the same token.

```sh
docker compose up -d bot
docker compose ps
docker compose logs --tail 50 bot
```

Check the owner's startup notice, private /start, /test_status, unauthorized denial and a short authorized playable fixture. Check file removal, history and reuse. Inspect logs only in a private terminal. Do not share raw third-party logs.

## Release and rollback

Local checks require Python 3.14, uv, redis-server, FFmpeg and FFprobe on PATH. Run uv sync --frozen, uv run ruff check ., uv run ruff format --check ., uv run mypy app tests and uv run pytest. CI runs checks for pull requests and main pushes. Before enabling GHCR_PRIVATE_VERIFIED in repository variables, verify private repository and private package visibility, restrict package access, and grant the workflow package write access. Require the checks job in branch protection. The workflow never connects to the server.

Record the current image digest and schema revision. Verify a recent backup and available space. Select the reviewed SHA manually in .env, pull bot and run docker compose up -d --no-deps bot. On failure stop the bot to prevent restart loops. Startup checks the current Alembic revision, backs up an existing database if needed and upgrades to head before polling. Never downgrade automatically. Roll back by selecting the prior digest only if its code supports the current schema. Otherwise restore a compatible verified snapshot in isolation first.

## Backups and recovery

Daily SQLite backups run at 04:00 Asia/Yekaterinburg. Keep seven days of daily files and three migration files. Store an additional protected off-host copy under the owner's retention policy. Local backups share the host failure domain. Redis uses AOF every second. Never restore its temporary state as authoritative history.

1. Stop bot intake and verify the container has exited. Preserve the current database volume including WAL and SHM. Do not delete the original volume.
2. Copy the selected backup to a fresh isolated database volume as video-bot.sqlite3, owned by UID 1000. Keep old WAL and SHM files out of the new volume. Verify PRAGMA integrity_check returns ok, PRAGMA foreign_key_check returns no rows and SELECT version_num FROM alembic_version matches the selected image or a supported upgrade path.
3. Point a private Compose override at the new volume. Inspect pending jobs, torrent ownership tags and shared paths. A restore can predate a successful remote send. Resolve that evidence manually before allowing polling. Start only one instance and verify controls, favorites and history. Retain the old volume until acceptance.
4. For interrupted sends use the receipt prompt. Never automatically resend an uncertain video. For delayed cleanup verify the torrent hash, tag and save path. Do not remove foreign torrents, retained files or active workspaces. Inspect free space, AOF size, backup volume, service logs and outstanding cleanup flags. A Docker unhealthy state alone does not restart a process. For shutdown use docker compose stop with the configured grace period. Avoid removing named volumes.
