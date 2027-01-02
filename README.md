# maybelle-config

Deployment configuration for cryptograss infrastructure. Maybelle is the control plane for deploying and managing hunter (development VPS) and maybelle itself (CI/CD server).

## Structure

- **secrets/** - Single unified vault for all secrets (gitignored plaintext, encrypted for production)
- **hunter/** - Deployment configuration for hunter VPS (multi-user magenta development environment)
- **maybelle/** - Deployment configuration for maybelle server (Jenkins CI/CD)

## Deployment

All deployments run from maybelle server.

### Deploy to hunter VPS
```bash
cd ~/maybelle-config/hunter
./deploy.sh
```

### Update maybelle itself
```bash
cd ~/maybelle-config/maybelle
ansible-playbook -i localhost, ansible/maybelle.yml --ask-vault-pass
```

## Secrets Management

Secrets are stored in `secrets/vault-plaintext.yml` (gitignored). Required variables:

**Hunter secrets:**
- `memory_lane_postgres_password` - PostgreSQL password
- `justin_vscode_password` - Justin's code-server password
- `rj_vscode_password` - R.J.'s code-server password

**Maybelle secrets:**
- `maybelle_env` - Jenkins environment variables (multiline string)
- `jenkins_admin_password` - Jenkins admin login
- `github_token` - GitHub API token

**Note:** TLS certificates are handled automatically by Caddy via Let's Encrypt.

For production, encrypt with:
```bash
ansible-vault encrypt secrets/vault-plaintext.yml -o secrets/vault.yml
```

To edit encrypted vault:
```bash
ansible-vault edit secrets/vault.yml
```

To decrypt for local development:
```bash
ansible-vault decrypt secrets/vault.yml -o secrets/vault-plaintext.yml
```

## Architecture

**Maybelle** (maybelle.pickipedia.xyz):
- Jenkins CI/CD in Docker
- Caddy reverse proxy with automatic SSL
- Builds arthel (justinholmes.com + cryptograss.live)
- Hosts Memory Lane (PostgreSQL + Django + MCP server)
- Deploys to hunter via SSH

**Hunter** (hunter.pickipedia.xyz):
- Multi-user development containers
- Watcher service (monitors conversations, writes to maybelle's database)
- Per-user isolation with dedicated ports and SSH

## Production Deployment

Production builds go through a two-stage process for security:

1. **Jenkins builds** the site and writes to `/var/jenkins_home/www/builds/production/`
2. **Jenkins creates** a `.deploy-ready` marker file with build metadata
3. **Root cron** (every 2 min) checks for marker, rsyncs to NearlyFreeSpeech, removes marker

This separation means a compromised Jenkins cannot directly push to production - an attacker would also need root access on maybelle.

**Logs:**
- Deploy log: `/var/log/nfs-deploy.log`
- Its freshness is checked by the `cron-health` Jenkins job

## Disks
`check-maybelle-disk.sh`, on maybelle every 5 minutes, writes how full `/` and `/mnt/persist` are to `/var/log/maybelle-disk.log`, and once an hour from 85% on `/`, what is using it. `cron-health` goes red from 90% and green again under 88% ("maybelle disk" is `/`, "maybelle volume" is `/mnt/persist`). Each deploy removes the images it replaced.

## Backup System

Memory Lane database backups run automatically:

### Local Backups
- **Every two hours**, at odd hours (01:00, 03:00 … 23:00), named by Ethereum block height (`pg_dump -Fc`)
- **Location**: `/mnt/persist/magenta/backups/`
- **Retention**: 12 hours
- **Script**: `/mnt/persist/magenta/backup-postgres.sh` (from `maybelle/scripts/backup-postgres.sh`)

Each run makes one of two kinds:
- **`magenta_memory_<height>.nomedia.dump` with `magenta_memory_<height>.media.csv`**: the usual kind, from 12 Dec 2026. The dump holds every table but the media table's rows. Those are in the `.media.csv` (every column but the bytes) and in the **media mirror**, `/mnt/persist/magenta/media/`: each row's bytes once, as a file named by its sha256, `media/<first two>/<sha256>`, written by `media-mirror.py` and checked against its name. The media table is every picture, memo, clip and reading aloud, so this keeps the same bytes from going into every dump (Justin, #ramp, 11 Dec 2026). **Restore it with `restore-memory.py`, never with `pg_restore` alone**: `pg_restore` would leave the media table empty.
- **`magenta_memory_<height>.dump`**: whole, as before. Made instead when the mirror can't be completed (the log says why), and restored the same way, with `restore-memory.py`.

A blob leaves the mirror when no kept `.media.csv` names it any more, so something taken back (deleted from a Mood) lasts in the mirror exactly as long as the oldest dump that held it. `media-mirror.py verify` reads every blob back against its name.

### Daily Backups
- **Schedule**: the 03:00 dump is copied
- **Location**: `/mnt/persist/magenta/backups/daily/`
- **Retention**: 7 days

### The NearlyFreeSpeech mirror (magenta database only)
- **Schedule**: 04:00 daily
- **Destination**: NearlyFreeSpeech `/home/private/backups/`
- **Retention**: a mirror of `daily/`, so the same 7 days, as long as what's here could stand in for what's there: with fewer than five dumps here, or the newest under half the size of the biggest there, or half the media gone, it sends and deletes nothing. The last two turn `cron-health` red
- **Script**: `maybelle/scripts/backup-to-nfs.sh`, installed as `/usr/local/bin/backup-to-nfs.sh`
- **Log**: `/var/log/nfs-backup.log`

The live database and every local copy are on the same volume (`/mnt/persist`), so the offsite copy is the only one that survives losing it.

### The offsite backup: everything a cold start needs

`maybelle/scripts/offsite-backup.sh`, daily at 05:00 UTC from root's cron on maybelle, sends one [restic](https://restic.net) snapshot holding:

- the newest daily dump of the magenta database, and with a `.nomedia.dump` its `.media.csv` and the media mirror (`/mnt/persist/magenta/media`)
- the newest dump of PickiPedia's database
- all of PickiPedia's uploaded files (mirrored first to `/mnt/persist/pickipedia/files/`)
- a dump of GlitchTip's database
- githouse's repositories and its merge log (`/mnt/persist/githouse/git`)
- hunter's unpushed git work (`/mnt/persist/hunter-vcs/latest`)

**Where**: `offsite_repo` in `maybelle/ansible/maybelle.yml`. For now, the Hetzner Storage Box that delivery-kid mounts, at `/mnt/storage-box/offsite/restic`, reached over SSH through delivery-kid. That is off maybelle but still inside Hetzner, so the NearlyFreeSpeech mirror above stays until `offsite_repo` is a store outside Hetzner.

**Kept**: 7 daily, 4 weekly, 12 monthly snapshots. On Sundays restic reads back a tenth of the repository.

**Restore test**: once a week the run takes the snapshot's three database dumps back out of the repository and reads each to the end, streamed (the magenta and Whirly dumps through `pg_restore -f /dev/null`, PickiPedia's through `gzip -t`). With a `.nomedia.dump`, its `.media.csv` comes back byte for byte, and the media mirror comes back as one tar, never written down, each file read against its sha256 name and every row of the list found in it (`media-mirror.py verify-tar`). It logs `restore test OK` with the dumps' names; one that doesn't come back whole makes the run `DEGRADED`, and the next day's run tries again. It's due 160 hours after the last OK, so it keeps to one weekday; `OFFSITE_RESTORE_NOW=1` runs it now.

**Password**: restic encrypts everything before it leaves. The password is `offsite_restic_password` in the vault; a person puts it there (`openssl rand -hex 32`). Without it the backup fails and `cron-health` goes red.

**Log**: `/var/log/offsite-backup.log`. Each run ends with a `RESULT` line: `OK`, `DEGRADED` (sent, but a part was stale or missing; the `problem:` lines above it say which) or `FAILED`.

#### Restoring from it

[RESTORE.md](RESTORE.md): which copy to use, the keys from the vault, and how each part goes back.

### Monitoring
The `cron-health` Jenkins job (every 5 minutes) checks that the newest dump is under 3 hours old, the newest daily copy under 26 hours, that the last NearlyFreeSpeech sync is under 26 hours old and sent something (an empty `daily/` mirrors as "total size is 0"), and that the offsite backup's last run is under 26 hours old and ended `OK` (its stage also prints the last restore test). A check that turns red is said in #ops.

### Manual Backup
```bash
# On maybelle as root:
/mnt/persist/magenta/backup-postgres.sh
```

### Manual Offsite Sync
```bash
# On maybelle as root:
/usr/local/bin/backup-to-nfs.sh
```

### Restore from Backup
See [RESTORE.md](RESTORE.md).

## Secrets Management

Secrets are stored in `secrets/vault.yml` (ansible-vault encrypted).

**Required secrets:**

| Variable | Purpose |
|----------|---------|
| `memory_lane_postgres_password` | PostgreSQL password for Memory Lane |
| `ingest_api_key` | Key for memory-lane's ingest endpoint, which refuses every request without it (the watcher that used it is retired) |
| `jenkins_admin_password` | Jenkins admin login |
| `jenkins_github_ssh_key` | SSH key for GitHub (base64): Jenkins has it, and githouse fetches and forwards every push with it |
| `hunter_root_ssh_key` | SSH key for maybelle→hunter access (base64) |
| `nfs_ssh_key` | SSH key for production deploys and backups (base64) |

To edit:
```bash
ansible-vault edit secrets/vault.yml
```

## Repository Migration

This repo consolidates deployment configuration from:
- `magenta/hunter/` → `hunter/`
- `arthel/deployment/` → `maybelle/`
- Scattered secrets → `secrets/vault.yml`

## License

This repository is under the Rabbithole Bacon License — see [LICENSE.MD](LICENSE.MD).

