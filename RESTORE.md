# Restoring from backup

This file is here, and not only on PickiPedia, because PickiPedia is one of the things being restored. Keep a
clone of this repository on the laptop you deploy from: `maybelle-chapter-1.sh` runs from there anyway, and
GitHub (`cryptograss/maybelle-config`) has it too, outside Hetzner.

What we keep, why, and what is checked: [Cryptograss:Backups](https://pickipedia.xyz/wiki/Cryptograss:Backups),
when the wiki is up. How each copy is made: README.md, under "Backup System". This file is only
the way back.

Checked by re against this repository's `production` at `0eb50d26`, block 26,671,791 (20 Dec 2026). Not yet
rehearsed end to end: that is the cold start drill.

The `.nomedia.dump` and media-mirror sections by magent at `acca4f97`; read by re against `maybelle.yml` there,
block 26,671,885.

The magenta database's way back through chapter 1 (the list, the prompt, the stop on an empty memory) by re,
block 26,765,804 (2 Jan 2027): run by ansible-core 2.16.3 and 2.22.1 with a stand-in Postgres
(`maybelle/scripts/tests/test_restore_step.py`), never in a rebuild.

## First, which copy

| What's gone | The copy to use | Where it is |
|---|---|---|
| One database, a table, a file; maybelle is up | maybelle's own dumps | `/mnt/persist/magenta/backups/` (2-hourly, 12 h; `daily/`, 7 days), `/mnt/persist/pickipedia/backups/` (3 days) |
| maybelle, or its volume | the offsite restic repository | the Hetzner Storage Box, through delivery-kid |
| the PickiPedia server | maybelle's copy, or hunter's | `/mnt/persist/pickipedia/backups/` on maybelle; `/opt/magenta/pickipedia-backups/` on hunter (14 daily, 8 weekly, 12 monthly) |
| all of Hetzner | NearlyFreeSpeech and GitHub | magenta's last 7 daily dumps; every repository, the vault with them |

**If all of Hetzner is gone, PickiPedia's database and uploads are gone with it.** The restic repository is on a
Hetzner Storage Box, so until it has a copy outside Hetzner (Backblaze B2 is the plan), nothing outside Hetzner
holds them. Neither does anything hold GlitchTip, githouse's merge log, or hunter's unpushed work.

## What you need

- **The vault password.** People hold it, nobody's server does. Justin and one other person.
- **This repository**, from GitHub or a laptop. `secrets/vault.yml` is in it, encrypted.
- `ansible` (for `ansible-vault`), `restic`, and `python3` with PyYAML (ansible brings it).

Every key below comes out of the vault. A helper, run from the top of this repository:

```bash
vault() { ansible-vault view secrets/vault.yml | python3 -c 'import sys, yaml; print(yaml.safe_load(sys.stdin)[sys.argv[1]])' "$1"; }
```

| In the vault | What it opens |
|---|---|
| `offsite_restic_password` | the restic repository (it's encrypted; without this it's noise) |
| `hunter_root_ssh_key` (base64) | root on hunter and on delivery-kid |
| `vault_storage_box_password` | the Storage Box itself, over CIFS |
| `nfs_ssh_key` (base64) | NearlyFreeSpeech, user `jmyles_justinholmescom` |

## The offsite restic repository

One snapshot a day, about 05:00 UTC, kept 7 daily, 4 weekly, 12 monthly. Each holds the newest magenta and
Whirly dumps (a magenta `.nomedia.dump` with its `.media.csv` and the media mirror, `/mnt/persist/magenta/media/`), the newest PickiPedia dump, all of PickiPedia's uploads, a GlitchTip dump, githouse's
repositories with their merge log, and hunter's unpushed work. Once a week the backup takes its dumps back
out and reads them to the end, and the media mirror against its rows list; cron-health's "offsite backup" stage prints the last time it did.

```bash
vault offsite_restic_password > ~/.offsite-pw && chmod 600 ~/.offsite-pw
vault hunter_root_ssh_key | base64 -d > ~/.ssh/cryptograss-root && chmod 600 ~/.ssh/cryptograss-root

DK=root@delivery-kid.pickipedia.xyz          # 46.62.220.103
REPO=sftp:$DK:/mnt/storage-box/offsite/restic
R() { restic -r "$REPO" --password-file ~/.offsite-pw -o sftp.command="ssh -i $HOME/.ssh/cryptograss-root $DK -s sftp" "$@"; }

R snapshots                                   # one a day; the newest is what you want, unless it's the broken one
R restore latest --target /restore            # everything
R restore latest --target /restore --include /mnt/persist/pickipedia   # or one part
```

Everything comes back under `/restore` at the path it had on maybelle, for example
`/restore/mnt/persist/magenta/backups/daily/magenta_memory_<block height>.dump`. A single file can go straight
to stdout: `R dump latest <path> > file`.

**If delivery-kid is gone but the Storage Box isn't:** mount the box anywhere and point restic at the mount.

```bash
mount -t cifs //u554727.your-storagebox.de/backup /mnt/box -o username=u554727,password="$(vault vault_storage_box_password)"
restic -r /mnt/box/offsite/restic --password-file ~/.offsite-pw snapshots
```

## NearlyFreeSpeech: magenta's dumps, outside Hetzner

The last 7 daily dumps of the magenta database, mirrored at 04:00 UTC, and beside them the media mirror that a
`.nomedia.dump` needs.

```bash
vault nfs_ssh_key | base64 -d > ~/.ssh/cryptograss-nfs && chmod 600 ~/.ssh/cryptograss-nfs
NFS=jmyles_justinholmescom@ssh.nyc1.nearlyfreespeech.net
rsync -av -e "ssh -i $HOME/.ssh/cryptograss-nfs" $NFS:/home/private/backups/ ./magenta-dumps/
rsync -a -e "ssh -i $HOME/.ssh/cryptograss-nfs" $NFS:/home/private/backups-media/ ./magenta-media/
```

## Putting each thing back

**magenta database.** Two kinds of dump:

- `magenta_memory_<block>.nomedia.dump`, the usual kind from 12 Dec 2026: every table but the media table's
  rows. Those are in `magenta_memory_<block>.media.csv` beside it, every column but the bytes, and the bytes
  are in the media mirror, one file each, named by its sha256: `/mnt/persist/magenta/media/<aa>/<sha256>`.
  All three come back together: from the offsite snapshot, `--include /mnt/persist/magenta`.
- `magenta_memory_<block>.dump`, whole, media and all: older dumps, and any run whose mirror wasn't complete.

Put the dump (and with a `.nomedia.dump` its `.media.csv`) in `/mnt/persist/magenta/backups/` on maybelle, or in
its `daily/`, the mirror at `/mnt/persist/magenta/media/`, and run chapter 1. When the playbook finds no messages
in the database it lists the dumps in both folders, newest first by the block height in the name, and asks which
to restore (`maybelle/ansible/maybelle.yml`, "Restore from backup if database is empty"). Type the number and
press Enter; 1 is the newest. The prompt's own words may not show until after the answer (the deploy's output
goes through `tee`), so the line above it says the same. It puts either kind of dump back
through `restore-memory.py`, runs memory-lane's migrations for whatever the code has added since the dump, counts
the messages, and goes on only if there are some.

**If the restore is cut off, drop what it left, then run chapter 1 again.** A restore that is killed, loses its
terminal, or has Postgres restart or fill its disk under it can leave every message in the database and no
picture: on a scratch Postgres, 2 Jan 2027, four ways of cutting it off each did. That is not a memory, and the
count above would take it for one. So `restore-memory.py` puts a mark in the database (a table,
`restore_memory_unfinished`) in the same transaction that empties it, and takes it out only when the restore is
whole. Chapter 1 looks for the mark before its migrations ("Was a restore of the memory cut off?") and stops
there if it finds it, saying how many messages are under it. Nothing drops them unasked. As root on maybelle:

```bash
python3 /usr/local/bin/restore-memory.py --clear-unfinished    # drops the database's tables only if the mark is there
```

Then chapter 1 again: it finds no messages and asks which dump. Not tried on maybelle or in a rebuild.

**An empty memory stops the deploy.** With no messages and no dump in those folders, with any answer that is
not a number on the list, or with a restore that brings back no messages, chapter 1 ends at that step and says
why. Further down, the playbook installs the crons that dump the database and send the dumps offsite; on an empty
memory they would keep, and send, empty ones. (`backup-to-nfs.sh` also refuses to delete at NearlyFreeSpeech when
what's here looks emptied: "NearlyFreeSpeech afterwards", below.) To start with an empty memory on purpose, run
`maybelle-chapter-1.sh --start-empty`. The stop covers a machine the playbook has not finished on. It does not
stop crons that a finished deploy already installed: on a maybelle that has lost only its database, they go on
dumping and syncing what is there.

The count is of messages only. If anything posts to memory-lane between its start and this step (a Mood post,
a task's answer from hunter), the database is no longer empty, the playbook restores nothing and asks nothing,
and `restore-memory.py` refuses a database that holds messages. Nothing here handles that yet.

By hand, into an empty database (a fresh one, or one memory-lane's migrations have just made, with no messages
yet), either kind of dump, as root on maybelle; then memory-lane's migrations, since the dump is older than the code:

```bash
python3 /usr/local/bin/restore-memory.py --dump /mnt/persist/magenta/backups/magenta_memory_<block>.nomedia.dump
#   --rows <file>   if the .media.csv isn't beside the dump;   --media <dir>   if the mirror isn't at its usual place
docker exec memory-lane python manage.py migrate --noinput
```

It reads every blob the list names against its name before it writes anything, so a missing or damaged one
stops it at the start. Then it drops the empty tables migrating made, loads the dump's own schema, the data with
triggers off, and the media rows with their bytes, and checks every foreign key in the database. If any of that
fails it drops what it put in, and says so. When it can't (it was killed, or Postgres is what failed), it says
that instead where it still can, and what had gone in stays under the mark described above. A restore into a
marked database is refused, as one into a database with a message or a picture in it is; `restore-memory.py
--clear-unfinished` is the one thing that drops it, and it drops nothing that has no mark. A dump taken from a
marked database is refused too. It ends `done: <n> messages, <n> media rows,
every blob checked, every foreign key whole`, or `STOPPED:` and why. A picture taken back between the dump and
its list is left out, and what pointed at it goes as memory-lane would have sent it (said in the output).
`restore-memory.py` is also `maybelle/scripts/restore-memory.py` here, for a machine that isn't maybelle: it
needs Python 3, `docker`, and the Postgres container's name (`--container`, default `magenta-postgres`).

**Whirly's database** (`magenta_whirly`, booking). Nothing restores it on its own yet, and nothing stops a deploy
that leaves it empty: chapter 1 makes it, migrates it and goes on. By hand, as root on maybelle, after chapter 1.
Its dumps are in `backups/whirly/` and `backups/whirly/daily/`. Chapter 1 has made its tables, and `pg_restore`
into those brings back nothing (147 errors and none of the rows, on a scratch Postgres), so the database is
dropped and made again first, closed to everyone but magent as chapter 1 makes it; then the dump; then Whirly's
migrations, for what the code has added since:

```bash
docker exec -i magenta-postgres psql -U magent -d magenta_memory -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE magenta_whirly WITH (FORCE)" -c "CREATE DATABASE magenta_whirly OWNER magent" \
  -c "REVOKE ALL ON DATABASE magenta_whirly FROM PUBLIC"
docker exec -i magenta-postgres pg_restore -U magent -d magenta_whirly --no-owner --no-privileges --exit-on-error \
  < /mnt/persist/magenta/backups/whirly/daily/magenta_whirly_<block>.dump
docker exec memory-lane python manage.py migrate --database whirly --noinput
```

Tried on a scratch Postgres 18 on 2 Jan 2027, with made-up rows and a dump from twelve Whirly migrations back:
every row came back and the migrations ran. Not tried on maybelle, whose Postgres is 16, or with Whirly's own data.

**githouse.** Put the restored `mnt/persist/githouse/git/` back at `/mnt/persist/githouse/git/` *before* maybelle's
playbook runs. Without it, a new githouse takes each repository's deploy branches from GitHub
(`shared/githouse/githouse.py`): the code survives, but branches that never reached GitHub, and the merge log,
don't.

**PickiPedia.** `maybelle/scripts/import-pickipedia.sh`, run on maybelle, loads the newest
`/mnt/persist/pickipedia/backups/pickipedia_*.sql.gz` into the wiki's server and copies
`/mnt/persist/pickipedia/backups/images/` to its `images/`. From the offsite snapshot, the dump goes in
`backups/` and the uploads (`mnt/persist/pickipedia/files/`, all of them) go in `backups/images/`. Before it
runs, it needs a pickipedia-build job to have staged a build, and `LocalSettings.local.php` in
`/var/jenkins_home/secrets/pickipedia`. The server's address is written in the script (`PICKIPEDIA_HOST`): a
new server is a new address there. MediaWiki makes thumbnails again on its own.

**GlitchTip.** `offsite-staging/glitchtip.dump`, error history only:
`docker exec -i glitchtip-postgres pg_restore -U glitchtip -d glitchtip --no-owner < glitchtip.dump`. Not yet
tried.

**hunter's unpushed work.** `hunter-vcs/latest/<container>/<home>/<repo path>/` holds `branches.bundle` (the
branches with commits on no remote) and a `<worktree>.patch` of uncommitted edits, for each checkout that had
any (`hunter/ansible/roles/housekeeping/files/vcs-unpushed.py`); `manifest.json` lists them. In a clone of that
repository, `git fetch <path>/branches.bundle 'refs/heads/*:refs/remotes/hunter-vcs/*'` brings the branches back, and `git apply` the patch.

**DNS.** Not in code. New servers mean new addresses, typed in by hand: pickipedia.xyz at Namecheap (maybelle,
magenta, hunter and delivery-kid are all names under it, since cryptograss.live lapsed on 13 Dec 2026), and
justinholmes.com at NearlyFreeSpeech.

**NearlyFreeSpeech afterwards.** Nothing to do. `backup-to-nfs.sh` sends the new maybelle's dumps there from its first
night, and deletes none until five are here and the newest is at least half the size of the biggest there. If it says
`deletion refused` (cron-health goes red), what's here looks emptied: look at magenta before anything else.

## Rehearsing it

A drill builds a second maybelle and a second hunter from nothing, beside the live ones, from the real backups. What
keeps it off the live servers is in `shared/ansible/drill.yml`: a fence on each box that nothing on it can connect
through to a live server, no cron that writes outside, and empty credentials for GitHub, PickiPedia's bots, mail,
texts, pushes and pins. It doesn't rehearse PickiPedia's own server or delivery-kid: `import-pickipedia.sh` names the
live wiki's address, and the fence stops it.

**The servers**, in Hetzner's console:

1. A **new private network**, `10.0.0.0/24`, for the drill alone. Never the live one: the addresses are the same on
   purpose, so that every private address in this repository means the drill's own box.
2. A server for maybelle, Ubuntu 24.04, attached to it as `10.0.0.2`, with your SSH key; and a new volume, ext4,
   attached and mounted automatically. Its number is in its name under `/mnt` (`HC_Volume_<number>`).
3. A server for hunter, Ubuntu 24.04, attached as `10.0.0.3`, with your SSH key and maybelle's (the public half of
   `hunter_root_ssh_key`: `vault hunter_root_ssh_key | base64 -d > k && chmod 600 k && ssh-keygen -y -f k; rm k`).

**maybelle.** From the laptop, where `IP` is its public address and `VOL` the volume's number:

```bash
./maybelle/scripts/maybelle-chapter-0.sh --drill $IP
# ~/.offsite-pw and ~/.ssh/cryptograss-root: see "The offsite restic repository"
scp ~/.offsite-pw ~/.ssh/cryptograss-root root@$IP:/root/
ssh root@$IP
```

On it, before chapter 1, since the fence then shuts the backups' box away too. `--no-lock`, so reading the live
repository writes nothing there:

```bash
VOL=<number>; V=/mnt/HC_Volume_$VOL; mountpoint $V && ln -s $V /mnt/persist
apt-get update && apt-get install -y restic
DK=root@delivery-kid.pickipedia.xyz
restic -r sftp:$DK:/mnt/storage-box/offsite/restic --password-file ~/.offsite-pw --no-lock \
  -o sftp.command="ssh -i $HOME/cryptograss-root -o StrictHostKeyChecking=accept-new $DK -s sftp" \
  restore latest --host maybelle --target $V/restore
mv $V/restore/mnt/persist/* $V/ && rm ~/.offsite-pw ~/cryptograss-root
```

Then, from the laptop, `./maybelle/scripts/maybelle-chapter-1.sh --drill $IP --volume $VOL`. It restores githouse's
repositories too, so it runs the `production` they held at the last 05:00 UTC.

**hunter**, once that's done: `./maybelle/scripts/deploy-hunter-remote.py --drill $IP` (maybelle's address, not hunter's).

**What tried to get out**, on either box: `nft list table inet drill_fence` counts it, `journalctl -k --grep drill-fence`
says where it was going. Each is something a real cold start would have done to a live server.

**Afterwards**, delete both servers, the volume and the network: they hold the real memory, Whirly's mail with it.
