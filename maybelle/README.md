# Maybelle Deployment

Infrastructure for deploying Jenkins CI/CD and Memory Lane services to maybelle server.

## Architecture

Maybelle uses a Hetzner persistent volume for all stateful data. The volume survives instance rebuilds.

### Storage Layout

```
/mnt/HC_Volume_104062902/    # Hetzner auto-mount path
  └── (symlinked to /mnt/persist)

/mnt/persist/
  ├── .vault-password         # Ansible vault password: present only while a deploy runs
  ├── maybelle-config/        # This repo (cloned once, updated via git pull)
  ├── magenta/
  │   ├── postgres-data/      # PostgreSQL data directory
  │   └── backups/            # Database backups (daily cron + migration imports)
  └── jenkins/
      └── jenkins_home/       # Jenkins home directory
```

This allows maybelle to be wiped and rebuilt quickly - just reattach the volume and run the chapter scripts.

### Services

- **Jenkins**: https://maybelle.pickipedia.xyz - CI/CD for cryptograss projects
- **Memory Lane**: https://memory-lane.maybelle.pickipedia.xyz - Web UI for magent conversation history
- **MCP Server**: http://10.0.0.2:8000 - Memory MCP server (private network, used by hunter containers)
- **PostgreSQL**: magenta-postgres container on memory-lane-net network
- **chain-head**: keeps Ethereum's head as each block lands (`manage.py watch_head`: a public node's newHeads socket, polling every 12 s when that drops); magenta's pages and `/api/block/` read it

### Network

Hetzner private network:
- maybelle: 10.0.0.2
- hunter: 10.0.0.3

Hunter's watcher POSTs to maybelle's ingest endpoint. Hunter containers use maybelle's MCP server.

## Initial Setup (Fresh Instance)

### Prerequisites
1. Hetzner volume created and attached to maybelle (auto-mounted at `/mnt/HC_Volume_<id>`)
2. SSH access configured for `root@maybelle.pickipedia.xyz`
3. This repo checked out on your laptop
4. `ANSIBLE_VAULT_PASSWORD_FILE` env var pointing to your local vault password file

### Chapter 0: Install mosh and tmux
```bash
./maybelle/scripts/maybelle-chapter-0.sh
```
Quick SSH to install mosh and tmux.

### Chapter 1: Bootstrap (idempotent)
```bash
./maybelle/scripts/maybelle-chapter-1.sh
```
Copies vault password to persistent volume, connects via mosh/tmux, creates symlink, installs dependencies, clones repo, runs ansible. Safe to re-run.

## Database Backup & Restore

### Automatic Backups
Every two hours, at odd hours, `backup-postgres.sh` writes `/mnt/persist/magenta/backups/magenta_memory_<block height>.nomedia.dump` (`pg_dump -Fc`, every table but the media table's rows) and its `.media.csv`, kept 12 hours, and adds any new media to the mirror at `/mnt/persist/magenta/media/`; when it can't, a whole `.dump` instead. Whirly's database gets its own whole dump, in `backups/whirly/`. A `.nomedia.dump` restores only with `restore-memory.py` ([RESTORE.md](../RESTORE.md)). The 03:00 dump is copied to `backups/daily/`, kept 7 days, and at 04:00 `backup-to-nfs.sh` mirrors `daily/` to NearlyFreeSpeech (`rsync --delete`, so that copy is those 7 days too), and the media mirror beside it. At 05:00 `offsite-backup.sh` sends everything a cold start needs, this database's newest daily dump and its media included, to a restic repository off maybelle: what it holds is in the top-level README, under "The offsite backup", and how to restore from it in [RESTORE.md](../RESTORE.md).

### Restore on Fresh Deploy
When chapter 1 finds the database empty, it lists the dumps in `/mnt/persist/magenta/backups/` and asks which one to restore; it goes back through `restore-memory.py` (a `.nomedia.dump` with its `.media.csv` and the media mirror), and memory-lane's migrations run on it after. A restore that is cut off leaves a mark in the database; the next chapter 1 stops on it, before its migrations, until a person drops what it left ([RESTORE.md](../RESTORE.md)).

### Migration from Hunter
```bash
./maybelle/scripts/migrate-postgres-from-hunter.sh
```
Dumps hunter's database, filters vault secrets, places in backups directory. Then run chapter 1 to restore.

## Configuration

- `config.yml` - Volume ID, host, vault password file location
- `ansible/maybelle.yml` - Main playbook
- `jenkins-docker/Dockerfile` - Custom Jenkins image
- `configs/jenkins.yml` - Jenkins CasC configuration
- `jobs/*.groovy` - Jenkins job definitions
- `scripts/` - Chapter scripts for deployment

## Secrets

The vault password is not kept on maybelle. `maybelle-chapter-1.sh` copies it from your laptop to `/mnt/persist/.vault-password` for one deploy, and removes it when the deploy ends, whether the deploy succeeded or not (the playbook also removes it near its end). People hold it; the encrypted vault is in this repository.
