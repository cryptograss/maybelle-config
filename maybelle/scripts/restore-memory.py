#!/usr/bin/env python3
"""Restore the memory database from either kind of dump backup-postgres.sh makes.

    magenta_memory_<block>.nomedia.dump   every table but the media table's rows, which are in
    magenta_memory_<block>.media.csv      (each row but its bytes) and the media mirror, files named by
                                          their sha256 (media-mirror.py; /mnt/persist/magenta/media)
    magenta_memory_<block>.dump           whole, media and all: made when the mirror wasn't complete

    restore-memory.py --dump <a dump> [--rows <its .media.csv>] [--media DIR]
    restore-memory.py --unfinished            is what a restore that was cut off left still here? exits 3 if so
    restore-memory.py --clear-unfinished      drop it, and nothing else

The database ends as the dump has it: the dump's own schema, indexes and constraints, then its data with
triggers off, then (from a .nomedia.dump) the media rows, each blob checked against its name first. Tables
memory-lane's migrations already made (maybelle chapter 1 migrates, then restores) are dropped first, never
with a message or a picture in them. They can't be filled instead: a dump is older than the code that
restores it, so a column added since has nothing to go in it, and the dump's list of migrations would say
the newer ones never ran. So run memory-lane's migrations after this. Chapter 1 does.

Every blob the rows list names is read and checked before the database is touched, so a missing or damaged
one stops this at the start, not halfway. If anything fails after that, what was put in is dropped again: a
half-restored memory has messages in it, and the next deploy would take it for a whole one.

That drop can't always be done: this can be killed, and Postgres can be the thing that failed (it restarts,
it runs out of disk), and then nothing can be dropped through it. So the restore also leaves a mark in the
database, the table restore_memory_unfinished, made in the same transaction that empties it and removed last
of all. A database with that mark is a restore that never finished, whatever it holds, often every message
and no picture. Nothing takes it for a memory and nothing drops it unasked: chapter 1 asks --unfinished
before its migrations and stops there, a restore into it is refused, and --clear-unfinished, which a person
runs, is the one thing that drops it. Tried against a real Postgres, 2 Jan 2027: the restore killed, its
terminal closed, a Postgres backend killed under it, and Postgres restarted under it each left every message
and no media row.

Last, every foreign key in the database is checked; a row whose media was taken back between the dump and
its rows list (retract.py) goes the way Django sends it when the media goes: a nullable reference becomes
null, a row that can't be without it is removed. Then it says what it restored and exits 0, or says what's
wrong and exits 1.

Reaches Postgres as backup-postgres.sh does, through docker exec; standard library only.
"""

import argparse
import csv
import hashlib
import os
import subprocess
import sys
from pathlib import Path

HEX = set('0123456789abcdef')
UNFINISHED = 'restore_memory_unfinished'    # the mark: a table in public, there from the drop until the restore is whole


class Stop(Exception):
    pass


def say(text):
    print(f'restore-memory: {text}', flush=True)


class Db:
    def __init__(self, container, user, db):
        self.container, self.user, self.db = container, user, db

    def exec(self, *cmd, stdin=None, check=True):
        done = subprocess.run(['docker', 'exec', '-i', self.container, *cmd], stdin=stdin,
                              capture_output=True)
        if check and done.returncode != 0:
            raise Stop(f'{cmd[0]} failed ({done.returncode}): {done.stderr.decode(errors="replace").strip()[-800:]}')
        return done

    def sql(self, sql, *settings):
        args = ['psql', '-X', '-q', '-At', '-v', 'ON_ERROR_STOP=1', '-U', self.user, '-d', self.db]
        for s in settings:
            args += ['-c', s]
        return self.exec(*args, '-c', sql).stdout.decode()

    def restore(self, dump, *flags):
        with open(dump, 'rb') as f:
            self.exec('pg_restore', '-U', self.user, '-d', self.db, '--no-owner', '--no-privileges',
                      '--exit-on-error', *flags, stdin=f)


def blob(media, sha):
    return Path(media) / sha[:2] / sha


def check_blobs(rows, at, media):
    """Read every blob the rows name, against its name, before anything is written."""
    for n, row in enumerate(rows, 1):
        sha = row[at]
        if len(sha) != 64 or not set(sha) <= HEX:
            raise Stop(f'row {n} of the rows list has no sha256: {sha!r}')
        path = blob(media, sha)
        if not path.is_file():
            raise Stop(f'no blob for media {sha} at {path}')
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        if h.hexdigest() != sha:
            raise Stop(f'{path} is damaged: its bytes hash to {h.hexdigest()}')


def media_copy(header, rows, at, media):
    """The rows with their bytes, as CSV for COPY, a row at a time: bytea as \\x<hex>, NULL as \\N."""
    import io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(header + ['data'])
    yield buf.getvalue().encode()
    for row in rows:
        buf.seek(0)
        buf.truncate()
        w.writerow(row + ['\\x' + blob(media, row[at]).read_bytes().hex()])
        yield buf.getvalue().encode()


def load_media(db, header, rows, at, media):
    """COPY the media rows in, with foreign keys unchecked (replica) as pg_restore --disable-triggers loads."""
    cols = ', '.join(f'"{c}"' for c in header + ['data'])
    proc = subprocess.Popen(['docker', 'exec', '-i', db.container, 'psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1',
                             '-U', db.user, '-d', db.db, '-c', 'SET session_replication_role = replica',
                             '-c', f"COPY media ({cols}) FROM STDIN WITH (FORMAT csv, HEADER, NULL '\\N')"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for chunk in media_copy(header, rows, at, media):
            proc.stdin.write(chunk)
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read().decode(errors='replace')
    if proc.wait() != 0:
        raise Stop(f'loading the media rows failed: {err.strip()[-800:]}')


FKS = """
SELECT c.conname, c.conrelid::regclass, c.confrelid::regclass,
       array_to_string(array(SELECT a.attname FROM unnest(c.conkey) WITH ORDINALITY k(n, i)
                             JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.n ORDER BY k.i), ','),
       array_to_string(array(SELECT a.attname FROM unnest(c.confkey) WITH ORDINALITY k(n, i)
                             JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.n ORDER BY k.i), ','),
       bool_and(NOT a2.attnotnull)
FROM pg_constraint c JOIN pg_attribute a2 ON a2.attrelid = c.conrelid AND a2.attnum = ANY (c.conkey)
WHERE c.contype = 'f' GROUP BY c.oid, c.conname, c.conrelid, c.confrelid, c.conkey, c.confkey ORDER BY 1
"""


def foreign_keys(db):
    out = []
    for line in db.sql(FKS).splitlines():
        name, child, parent, cols, refs, nullable = line.split('|')
        out.append((name, child, parent, cols.split(','), refs.split(','), nullable == 't'))
    return out


def orphaned(cols, parent, refs):
    """The condition, on a row c of the child, that its reference points at nothing in parent."""
    present = ' AND '.join(f'c."{k}" IS NOT NULL' for k in cols)
    match = ' AND '.join(f'p."{r}" = c."{k}"' for k, r in zip(cols, refs))
    return f'{present} AND NOT EXISTS (SELECT 1 FROM {parent} p WHERE {match})'


def mend(db, fks):
    """Rows whose media is gone, left as Django leaves them when media goes: on foreign keys that touch media
    only, a nullable reference set to null, a row that can't be without it removed."""
    mended = []
    for name, child, parent, cols, refs, nullable in fks:
        if 'media' not in (child, parent):
            continue
        cond = orphaned(cols, parent, refs)
        n = int(db.sql(f'SELECT count(*) FROM {child} c WHERE {cond}').strip())
        if not n:
            continue
        if nullable:
            sets = ', '.join(f'"{k}" = NULL' for k in cols)
            db.sql(f'UPDATE {child} c SET {sets} WHERE {cond}')
            mended.append(f'{n} of {child}.{",".join(cols)} set to null: what they named was taken back')
        else:
            db.sql(f'DELETE FROM {child} c WHERE {cond}')
            mended.append(f'{n} rows of {child} removed: what they belonged to was taken back')
    return mended


def fresh_schema(db, mark=None):
    """Nothing in it, and owned and described as a new database's is, so the next dump of it is no different.
    With mark (the dump about to go in), the mark of an unfinished restore is made too. One psql -c is one
    transaction, so the database is never emptied without its mark."""
    sql = ('SET client_min_messages = warning; DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public; '
           'ALTER SCHEMA public OWNER TO pg_database_owner; GRANT USAGE ON SCHEMA public TO PUBLIC; '
           "COMMENT ON SCHEMA public IS 'standard public schema'")
    if mark is not None:
        sql += (f'; CREATE TABLE public.{UNFINISHED} AS '
                f"SELECT now() AS started, '{str(mark).replace(chr(39), chr(39) * 2)}'::text AS dump")
    db.sql(sql)


def unfinished(db):
    """Is the mark of a restore that never finished here?"""
    return db.sql(f"SELECT to_regclass('public.{UNFINISHED}') IS NOT NULL").strip() == 't'


def fill(db, dump, listed, media):
    """The dump, and the media its rows list names (listed: header, rows, where sha256 is; None for a whole dump)."""
    say("the dump's schema, its indexes and constraints")
    db.restore(dump, '--section=pre-data')
    db.restore(dump, '--section=post-data')
    say('the data, with triggers off')
    db.restore(dump, '--data-only', '--disable-triggers')
    if listed:
        header, rows, at = listed
        say(f'the {len(rows)} media rows, with their bytes')
        load_media(db, header, rows, at, media)

    fks = foreign_keys(db)
    for line in mend(db, fks):
        say(line)
    broken = []
    for name, child, parent, cols, refs, nullable in fks:
        n = int(db.sql(f'SELECT count(*) FROM {child} c WHERE {orphaned(cols, parent, refs)}').strip())
        if n:
            broken.append(f'{name}: {n} rows of {child} point at nothing in {parent}')
    if broken:
        raise Stop('foreign keys broken after the restore: ' + '; '.join(broken))
    have = int(db.sql('SELECT count(*) FROM media').strip())
    bad = int(db.sql("SELECT count(*) FROM media WHERE encode(sha256(data), 'hex') <> sha256").strip())
    want = len(listed[1]) if listed else have
    if have != want or bad:
        raise Stop(f'media: {have} rows in the database for {want} listed; {bad} whose bytes are not their key')
    db.sql('ANALYZE')
    return have


def left(db):
    """What a cut-off restore left, in a word or two, for the person deciding what to do with it."""
    if db.sql("SELECT to_regclass('public.conversations_message') IS NOT NULL").strip() != 't':
        return 'no table of messages yet'
    return db.sql('SELECT count(*) FROM conversations_message').strip() + ' messages'


CUT_OFF = ('a restore into this database was cut off before it finished, and what it left ({left}) is still '
           'here, under its mark. It is not a memory to use')


def report_unfinished(a):
    """For chapter 1, before its migrations: 0 when no cut-off restore is here, 3 when one is."""
    db = Db(a.container, a.user, a.db)
    if not unfinished(db):
        say('no restore was cut off here')
        return 0
    say(CUT_OFF.format(left=left(db)))
    say('to drop it: restore-memory.py --clear-unfinished')
    return 3


def clear_unfinished(a):
    """Drop what a cut-off restore left, if its mark is here. Anything else is left alone."""
    db = Db(a.container, a.user, a.db)
    if not unfinished(db):
        say('no restore was cut off here: nothing to clear')
        return 0
    held = left(db)
    fresh_schema(db)
    say(f'a restore into this database was cut off before it finished. What it left ({held}) is dropped: '
        'the database has no tables, and no memory until one is restored')
    return 0


def run(a):
    if a.unfinished:
        return report_unfinished(a)
    if a.clear_unfinished:
        return clear_unfinished(a)
    if not a.dump:
        raise Stop('which dump? --dump <file> (or --unfinished, or --clear-unfinished)')
    dump = Path(a.dump)
    if not dump.is_file():
        raise Stop(f'no dump at {dump}')
    listed = None
    if dump.name.endswith('.nomedia.dump'):
        rows_path = Path(a.rows) if a.rows else dump.with_name(dump.name.replace('.nomedia.dump', '.media.csv'))
        if not rows_path.is_file():
            raise Stop(f'no rows list at {rows_path}: a .nomedia.dump needs the .media.csv made with it')
        with open(rows_path, newline='') as f:
            reader = csv.reader(f)
            header = next(reader)
            rows = list(reader)
        if 'sha256' not in header:
            raise Stop(f'{rows_path} has no sha256 column: {header}')
        at = header.index('sha256')
        say(f'checking the {len(rows)} blobs {rows_path.name} names, in {a.media}')
        check_blobs(rows, at, a.media)
        listed = header, rows, at
    elif a.rows:
        raise Stop(f'{dump.name} is a whole dump, its media in it: --rows goes with a .nomedia.dump')

    db = Db(a.container, a.user, a.db)
    with open(dump, 'rb') as f:
        if UNFINISHED in db.exec('pg_restore', '-l', stdin=f).stdout.decode(errors='replace'):
            raise Stop(f'{dump.name} was taken from a database whose restore never finished (it holds the mark, '
                       f'{UNFINISHED}): it is part of a memory at most. Restore an older dump')
    tables = int(db.sql("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'").strip())
    if unfinished(db):
        # Not dropped here either: only --clear-unfinished drops what may be every message we have.
        raise Stop(CUT_OFF.format(left=left(db)) + '. Drop it with --clear-unfinished, then restore again')
    if tables:
        # Never with any of the record in it. A table this can't count is no empty database either: sql() stops.
        held = int(db.sql('SELECT (SELECT count(*) FROM conversations_message) + (SELECT count(*) FROM media)').strip())
        if held:
            raise Stop(f'the database already holds {held} messages and media rows: this restores into an empty one only')
        say(f"{tables} tables already, with no messages or media in them: dropped, for the dump's own")
    try:
        fresh_schema(db, mark=dump.name)
        have = fill(db, dump, listed, a.media)
        db.sql(f'DROP TABLE public.{UNFINISHED}')    # last of all: from here on it is a whole memory
    except BaseException:
        stuck = None
        try:
            fresh_schema(db)
        except BaseException as e:
            stuck = e
        if stuck is None:
            say('it did not finish, so what it put in is dropped: the database is left with no tables')
        else:
            # Postgres itself is what failed, most likely, so nothing can be dropped through it either.
            say(f'it did not finish, and what it put in could NOT be dropped: {str(stuck).strip()[-300:] or type(stuck).__name__}')
            say('the database may hold part of a memory, under the mark of an unfinished restore. It is not a '
                'memory to use, and the next deploy stops on it. To drop it: restore-memory.py --clear-unfinished')
        raise                                        # what stopped the restore, not what stopped the drop
    messages = db.sql('SELECT count(*) FROM conversations_message').strip()
    say(f'done: {messages} messages, {have} media rows, every blob checked, every foreign key whole')
    say("now memory-lane's migrations, for what the code has added since the dump (chapter 1 runs them next)")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--dump')
    p.add_argument('--unfinished', action='store_true',
                   help='say whether what a cut-off restore left is still in the database; exits 3 if it is')
    p.add_argument('--clear-unfinished', action='store_true',
                   help='drop what a restore that was cut off left (its mark is in the database), and nothing else')
    p.add_argument('--rows', help='the .media.csv made with the dump (default: beside it, by name)')
    p.add_argument('--media', default=os.environ.get('MEDIA_MIRROR', '/mnt/persist/magenta/media'))
    p.add_argument('--container', default=os.environ.get('PG_CONTAINER', 'magenta-postgres'))
    p.add_argument('--user', default=os.environ.get('PG_USER', 'magent'))
    p.add_argument('--db', default=os.environ.get('PG_DB', 'magenta_memory'))
    a = p.parse_args(argv)
    try:
        return run(a)
    except (Stop, OSError, StopIteration, ValueError) as e:
        say(f'STOPPED: {e}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
