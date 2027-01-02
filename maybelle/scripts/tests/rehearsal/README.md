# The restore, rehearsed against a real Postgres

`restore-memory.py` and chapter 1's restore step have tests beside this folder, and Jenkins runs them. Those
use a stand-in for `docker`, and a stand-in can't show what Postgres does: on 2 Jan 2027 a real one showed
three faults the stand-ins had passed (magent, #docs-tests-qa), and then four ways a cut-off restore leaves
every message and no picture (re, the same day). This folder is that rehearsal, kept so it can be run again
when the restore changes.

**Jenkins does not run this.** Its agent has no Postgres server. A person or an emergent runs it by hand:

```bash
RR_NEW=<a magenta checkout> RR_OLD=<a magenta checkout from before a memory-lane migration> \
  ANSIBLE_PLAYBOOK=<ansible-playbook, 2.16.3 is maybelle's> ANSIBLE_PYTHON=<its python> \
  maybelle/scripts/tests/rehearsal/run-all.sh
```

It needs a Postgres server's own programs (`initdb`, `postgres`; found under `/usr/lib/postgresql/*/bin`, or
name the folder in `PGBIN`), `python3` with Django and psycopg2 for memory-lane's `manage.py`, and about seven
minutes. Everything it makes is under `/tmp/restore-rehearsal` (`RR`), and is removed when it ends.

What runs:

- `whole.sh`: a memory of made-up messages and media, made by today's memory-lane and by the older one. Both
  kinds of dump of each go back into a database that chapter 1's migrations have made, then the migrations
  run again. The rows are compared with what went in, and the schema with today's own. Then Whirly's database,
  by hand, as RESTORE.md gives it.
- `guard.sh`: what the restore does to a database that isn't empty. One message, one picture, other rows
  only, other tables, Whirly's database.
- `cuts.sh`: the restore cut off nine ways (a truncated dump, Ctrl-C, its terminal closed, killed outright,
  a Postgres backend killed under it, Postgres restarted under it, killed before any data, restored again
  without clearing, a dump taken from what a cut-off restore left), and for each what is left and what
  chapter 1 does next.
- `look.sh`: chapter 1's two tasks that look for a cut-off restore, taken from `maybelle.yml` and run by
  `ansible-playbook`, after a restore that finished and after one killed outright.

`docker-shim` stands in for `docker exec`: `magenta-postgres` is the scratch Postgres, and `memory-lane` is
`manage.py` in the checkout named by `RR_CODE`. To rehearse another commit's scripts, point `RR_MC` at a
checkout of it.

What it is not: maybelle's Postgres is 16 in a container, and this is whatever is installed where it runs
(18.7 on 2 Jan 2027). The data is made up. Nothing here has run on maybelle or in a rebuild.
