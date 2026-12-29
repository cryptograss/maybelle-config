#!/usr/bin/env python3
"""Hourly counts from a Caddy access log, and three windows drawn from them.

GoAccess (the /stats/ dashboard beside this) counts everything since it started and cannot be asked
"the last three hours"; its panels also hold only the top fifty of anything, so a wiki's long tail of
pages never shows. And the questions Justin asked in #performance on 22 Nov -- how much of this is
people, which pages they read, which post sent them here, which links they follow -- need the query
string and the referring URL, both of which the dashboard is told to drop.

The log has all of it. This reads the same file, a minute at a time, and keeps its own count:

  - hours.json and salt.json, in a directory of its own that nothing serves: one bucket an hour,
    kept HOURS_KEPT hours, and the day's salt. Neither ever goes near the served directory --
    Caddy hands out any file under it, and the salt with a visitor's number would be an address
    back again.
  - traffic.json, written into the directory Caddy serves at /stats/: the three windows, made from
    those buckets, small enough to hand a browser.

The first run also reads the rolled logs sitting beside the live one, one a run, oldest first. The
live file is only as old as the last roll -- at our volume on 22 Nov that was 72 minutes, which is
why the day and the week showed the same numbers as the three hours (Justin, #performance) -- so
without that the longer windows would take a week to mean anything. Each window says how far back it
actually reaches (`since`, `hours`, `full`), and the page says so where anyone can read it.

Who counts as a person: a browser that draws one of our pages. A user agent is a claim anyone can
make, so a browser is taken at its word only once it asks for something on behalf of one of this
site's pages -- a stylesheet, a script, an image, a poll its script makes, each carrying that page as
its Referer -- and its first page, which always comes before those, is moved across with it. Before
2 Dec the claim was enough, and on PickiPedia a sweep of one-ask visitors in browser clothing made
"visits by people" read 26,637 a day where about a thousand drew a page (Justin, #performance, 2 Dec).
The whole dashboard beside this still counts every address that asked anything, which is why its
visitors run so much higher.

What it will not keep, which is the same line the dashboard holds (and why this is safe to serve in
the open):

  - No addresses. A visitor is a number made from the address, the browser's name and a salt that
    changes every day, so the same person on two days cannot be joined up, and nothing can be turned
    back into an address.
  - A page keeps only the parts of its query string that say which page it is (QUERY_KEPT). An OAuth
    code, a token, a search someone typed: dropped before anything is written.
  - A referring URL keeps its host and path, never its query string: that is where a search engine
    puts what was typed.
  - A program is named (mwclient, Googlebot, curl), because a program's name is the answer to "what
    are these million asks". A browser never is: it is "a person's browser" once it has drawn one of
    our pages and "calls itself a browser" until then, since a browser's user agent, kept with what it
    asked for, is most of a fingerprint.
  - Paths that carry a live secret never reach the log at all (skip_log, in each site's Caddyfile).

Where people are (Justin, #interfaces, 29 Dec 2026: "can we keep stats somewhere about where people are and
thus figure out what scenes are most needed?"), on a box given --places: each visit by a person counts once
for the town its address is in, looked up in a file on the box (roles/ip-places). The town is counted and the
address isn't kept. Towns within METRO miles of a bigger one are counted with it, and a town with fewer than
NAMED visits is served only as "elsewhere in" its state or country, since a village and a day can be one
person. A data centre's address (most robots, most VPNs) says nothing of where anyone is: DATA_CENTRE. Days
are kept for LATELY, in days.json beside hours.json, since which scene is wanted next is a question of
months.

Run as the caddy user, once a minute, by the timer beside this.  Usage:

  traffic-rollup.py --log /var/log/caddy/magenta-access.log --state /var/lib/traffic-rollup/magenta \
                    --out /var/lib/goaccess/magenta/traffic.json --site magenta --host magenta.pickipedia.xyz
"""

import argparse
import gzip
import hashlib
import importlib.util
import json
import math
import os
import re
import secrets
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

HOURS_KEPT = 24 * 9           # buckets kept: a week's window, with a day or two of slack
WINDOWS = (('3h', 3), ('24h', 24), ('7d', 24 * 7))
VISIT_GAP = 30 * 60           # seconds of quiet that make the next request a new visit
# The rules the hours are counted by. Hours counted by other rules are not added to these: the state is
# started again from the logs on disk, which the backfill reads a file a minute (main says why).
RULES = 2
# What a browser asks for before it draws a page of ours, held so it can be counted as a person's if it
# does. A real browser draws one at its second ask -- the stylesheet straight after the page -- so this is
# generous; a visit that asks for more than this without drawing one is a robot's, and stays one.
HELD = 24
PERSON = "a person's browser"     # how a person shows in the clients list: never one browser at a time
CLAIM = 'calls itself a browser'  # a browser's user agent, and no page of ours drawn
MOST = {'pages': 25, 'from': 15, 'followed': 12, 'missing': 6, 'clients': 12}  # rows a window shows
KEEP = {'pages': 300, 'from': 120, 'followed': 120, 'missing': 40, 'clients': 60, 'places': 250}  # rows an hour keeps
BIG = 20 * max(KEEP.values())  # rows an hour holds mid-run before it keeps only its busiest: a crawler
                               # walking a wiki would otherwise fill memory with one-ask paths
DATA_CENTRE = 'a data centre or a VPN'
NO_TELLING = 'nobody can say'
METRO = 40                    # miles within which a town is counted with a bigger one: St. Pete with Tampa
NAMED = 3                     # visits before a town is served by name
TOWNS = 40                    # rows of places a window shows
LATELY = 90                   # days of places kept, and added up into `where`: what scenes are wanted
DAY_TOWNS = 300               # towns a day keeps by name
MAX_LINES = 400_000           # lines read from the live log in one run: a minute's worth is ~400

# What a page's query string may keep: enough to say which page it is, and nothing else -- MediaWiki's
# own (title, curid, oldid, diff, action). Not the search box's: until 2 Dec 'search' was kept here,
# so what someone typed into PickiPedia's search went into the hour's list as
# "title=Special:Search&search=what I typed", against every promise on the page and in this file.
# The test meant to catch it looked for "what+I+typed", the form parse_qsl had already decoded away.
QUERY_KEPT = {'title', 'curid', 'oldid', 'diff', 'action', 'section', 'uselang'}

# Requests that aren't someone reading something: the furniture of a page, and the dashboard itself.
FURNITURE = re.compile(r'\.(?:css|js|mjs|map|png|jpe?g|gif|svg|webp|avif|ico|woff2?|ttf|eot|mp3|m4a|ogg|mp4|webm|ts|m3u8)$'
                       r'|^/(?:load\.php|resources/|skins/|static/|assets/|favicon|apple-touch|robots\.txt|sitemap)'
                       r'|^/stats/')

# Our own machinery, told apart from both people and strangers' crawlers: each emergent's runner, the
# pollers, the walks, anything of ours that speaks for itself in its user agent.
OURS = re.compile(r'magenta|memory-lane|pickipedia-mcp|artificial.?dumb|connectome|rabbithole-check|'
                  r'python-requests|python-urllib|aiohttp|httpx|curl/|wget|node-fetch|got \(|okhttp', re.I)

# Everyone else's robots. The name a crawler gives itself is the only thing a log has to go on: a
# crawler that lies is counted as a person, and nothing here can tell the difference.
CRAWLERS = re.compile(r'bot\b|bot/|spider|crawler|crawling|slurp|facebookexternalhit|feedfetcher|'
                      r'bingpreview|yandex|baidu|duckduck|ahrefs|semrush|mj12|dotbot|petalbot|'
                      r'applebot|gptbot|claudebot|claude-web|ccbot|perplexity|amazonbot|bytespider|'
                      r'headlesschrome|phantomjs|scrapy|python-httpx|archive\.org_bot|ia_archiver|'
                      r'wpbot|zgrab|masscan|censys|internet-?measurement', re.I)

# A browser says it is one. Every browser in use begins its user agent "Mozilla/5.0 " or
# "Mozilla/5.0(" -- Chrome, Safari, Firefox, Edge and Opera all do, for reasons going back to
# Netscape's -- and the few that don't say "Opera/9.80" or "Dalvik/". A program says something else,
# or says nothing at all. Until 23 Nov anything unrecognised fell through to 'people', and that put
# two million mwclient asks in the readers' column on PickiPedia: half of everything that box serves
# (Justin, #performance, 23 Nov, asking what the million api.php asks were). A scraper that sends a
# browser's user agent is still counted as a person, and nothing here can tell the difference -- but
# it shows up by name in the clients list, which is the point of that list.
BROWSER = re.compile(r'^Mozilla/5\.0[ (]|^Opera/9\.80|^Dalvik/')

# Words a user agent carries that do not name the program asking: Netscape's prefix, the engines
# every browser lists, and the platform underneath.
NOT_A_NAME = {'mozilla', 'applewebkit', 'khtml', 'gecko', 'safari', 'version', 'like', 'compatible',
              'windows', 'macintosh', 'linux', 'android', 'iphone', 'ipad', 'x11', 'intel', 'mac',
              'win64', 'wow64', 'cros', 'ubuntu', 'debian', 'fedora', 'mobile', 'build', 'nt', 'os',
              'rv', 'http', 'https', 'www', 'x86_64', 'i686', 'amd64', 'arm64', 'aarch64'}

WHO = ('people', 'crawlers', 'ours')


def hour_of(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%dT%H')


def salt_for(day, state_dir):
    """A salt a day, made once and kept owner-only, in the state directory, which nothing serves: the
    day's visitor numbers can't be joined to another day's, and no number can be turned back into an
    address."""
    path = Path(state_dir) / 'salt.json'
    try:
        salts = json.loads(path.read_text())
    except (OSError, ValueError):
        salts = {}
    if day not in salts:
        salts = {d: s for d, s in salts.items() if d >= day_before(day, 9)}
        salts[day] = secrets.token_hex(16)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(salts))
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    return salts[day]


def day_before(day, days):
    return (datetime.strptime(day, '%Y-%m-%d') - timedelta(days=days)).strftime('%Y-%m-%d')


def who_is_it(agent):
    """Who an ask says it is from: 'ours', 'crawlers', or 'people' -- and for 'people' that is only what
    the user agent claims. The counter takes a browser at its word only once it has drawn one of our
    pages (drew_ours); until then it is counted with the robots."""
    if not agent:
        return 'crawlers'          # a browser always says; something that doesn't is not a reader
    if OURS.search(agent):
        return 'ours'
    if CRAWLERS.search(agent):
        return 'crawlers'
    return 'people' if BROWSER.match(agent) else 'crawlers'   # a program, whoever's it is


def client_of(agent, group):
    """The name a program gives itself, without its version: 'mwclient/0.11.0' is 'mwclient'. People
    are not named one at a time -- a browser's user agent is a fingerprint, and not keeping one is
    the whole care of this file -- so a browser is PERSON or CLAIM, which the counter decides."""
    if group == 'people':
        return PERSON
    if not agent:
        return 'no name given'
    # A crawler that gives its name does it inside a browser's user agent -- "Mozilla/5.0
    # (compatible; Googlebot/2.1; ...)" -- so the word CRAWLERS matched inside is the name, and the
    # rest of that line is Netscape dressing.
    known = CRAWLERS.search(agent) if group == 'crawlers' else None
    for word in re.finditer(r'[A-Za-z][A-Za-z0-9_.+-]*', agent):
        if known is not None:
            if word.start() <= known.start() < word.end():
                return word.group(0)[:40]
            continue
        if len(word.group(0)) > 2 and word.group(0).lower() not in NOT_A_NAME:
            return word.group(0)[:40]
    return agent.split()[0][:40]


def page_of(uri):
    """The page a request asks for: its path, and only those query parts that say which page it is.
    Everything else in the query string is dropped before this returns (QUERY_KEPT)."""
    split = urlsplit(uri)
    path = split.path or '/'
    kept = [(k, v) for k, v in parse_qsl(split.query, keep_blank_values=False) if k in QUERY_KEPT]
    if not kept:
        return path
    # title first, so /index.php?title=Doc_Watson reads as the page it is
    kept.sort(key=lambda kv: (kv[0] != 'title', kv[0]))
    return path + '?' + '&'.join(f'{k}={v}' for k, v in kept[:3])


def first(headers, name):
    """A header's first value. Caddy's log keeps each header as a list of them."""
    value = (headers or {}).get(name)
    if isinstance(value, list):
        return value[0] if value else ''
    return value or ''


def bare_host(netloc):
    """A host to compare: no port, no user, no "www.", in lower case."""
    host = (netloc or '').lower().rsplit('@', 1)[-1]
    host = host.split(']')[0] + ']' if host.startswith('[') else host.split(':')[0]
    return host.removeprefix('www.')


def referrer_of(url, host, here='', landed=None):
    """(kind, what) for a page someone opened: 'from' and the host and path of the place elsewhere they
    followed a link from; 'followed' and the page they landed on, for a link inside the site; (None,
    None) for no referrer. Inside the site means `host`, or the name this ask came in on, since the wiki
    answers to more than one. Never the query string: a search engine puts what was typed in there."""
    if not url:
        return None, None
    split = urlsplit(url)
    if not split.netloc:
        return None, None
    path = split.path or '/'
    if bare_host(split.netloc) in {bare_host(host), bare_host(here)}:
        return 'followed', landed or path
    return 'from', split.netloc + (path if path != '/' else '')


def opened(req, row, headers):
    """Whether this ask is someone opening a page: a GET answered with HTML, and not a frame inside
    another page. Not the stylesheets, scripts, images and polls a page brings with it, not a redirect,
    and not a page's raw text fetched by a script."""
    if (req.get('method') or 'GET') != 'GET':
        return False
    dest = first(headers, 'Sec-Fetch-Dest')
    if dest and dest != 'document':
        return False
    status = int(row.get('status') or 0)
    if status == 304:                    # a page the browser already holds, asked after again
        return dest == 'document'
    if not 200 <= status < 300:
        return False
    return first(row.get('resp_headers'), 'Content-Type').lower().startswith('text/html')


# Never evidence of a page drawn, whatever they say they came from: no browser asks for these on a
# page's behalf.
NOT_DRAWN = re.compile(r'^/(?:robots\.txt|sitemap)')


def drew_ours(req, headers, path, page):
    """Whether this was asked for on behalf of one of this site's own pages: it names a page here as where
    it came from (its Referer), and it isn't itself the next page. A stylesheet, a script, an image, a
    poll the page's own script makes: a browser asks for those only once it has drawn one of our pages,
    and a program that fetches a URL and goes never does. A link followed from one page to the next is
    left out on purpose -- a crawler can send a Referer as easily as a person can click one.

    Checked in a browser on 2 Dec: on PickiPedia every load.php, image and api.php ask a page makes
    carries the page as its Referer, and on magenta so does every poll.

    A GET, and only a GET. A form sent from one of our pages names that page as its Referer too, and a
    bot that forges one does it for free: the sweep at PickiPedia's sign-in forms makes one POST to
    api.php a visitor (1,875 from 1,855, on the live dashboard), and if those carry a Referer, re
    showed 562 readers counted as 4,392 people (#ops.performance, 2 Dec). Every page a browser draws
    makes GETs -- its stylesheet, its pictures, magenta's polls -- so no reader is lost. Not HEAD
    either: no browser draws a page with one, and robots send them."""
    if page or NOT_DRAWN.search(path) or (req.get('method') or 'GET') != 'GET':
        return False
    came = urlsplit(first(headers, 'Referer'))
    return bool(came.netloc) and bare_host(came.netloc) == bare_host(req.get('host'))


def add(rows, key, n=1):
    """n more of `key` in a list of counts; a count that reaches nothing leaves the list."""
    left = rows.get(key, 0) + n
    if left > 0:
        rows[key] = left
    else:
        rows.pop(key, None)


def person_opened(bucket, page, kind, what):
    bucket['views'] = bucket.get('views', 0) + 1
    add(bucket['pages'], page)
    if kind:
        add(bucket[kind], what)


def to_people(counts):
    """One ask, or one visit, moved from the robots' column to the people's."""
    if counts.get('crawlers', 0) > 0:
        counts['crawlers'] -= 1
    counts['people'] = counts.get('people', 0) + 1


def empty_hour():
    return {'req': dict.fromkeys(WHO, 0), 'visits': dict.fromkeys(WHO, 0), 'views': 0, 'bytes': 0,
            'status': {}, 'pages': {}, 'from': {}, 'followed': {}, 'missing': {}, 'clients': {}, 'places': {}}


def trim(bucket):
    """An hour keeps only its busiest rows: a crawler walking a wiki would otherwise write a list as
    long as the wiki. An hour saved before one of these lists existed simply doesn't hold it."""
    for name, keep in KEEP.items():
        rows = bucket.get(name) or {}
        if len(rows) > keep:
            bucket[name] = dict(sorted(rows.items(), key=lambda kv: -kv[1])[:keep])


ROLLED = re.compile(r'\.\d+(\.gz)?$')      # logrotate's name for a rolled log, if the box has it


def rolled_logs(log):
    """The rolled copies of our log, beside it, oldest first by when each was last written: Caddy's
    own (<stem>-<when>.log, and <stem>-<when>.log.gz, since lumberjack gzips a rolled file unless
    roll_uncompressed is set) and logrotate's (<name>.1, .1.gz), since a box may have either.
    Anything older than HOURS_KEPT is left alone -- every line in it would be dropped from the
    buckets anyway."""
    oldest = time.time() - HOURS_KEPT * 3600
    beside = set(log.parent.glob(log.stem + '-*' + log.suffix))
    beside |= set(log.parent.glob(log.stem + '-*' + log.suffix + '.gz'))
    beside |= {p for p in log.parent.glob(log.name + '.*') if ROLLED.search(p.name)}
    found = []
    for path in beside:
        try:
            about = path.stat()
        except OSError:
            continue
        if path != log and path.is_file() and about.st_mtime >= oldest:
            found.append((about.st_mtime, path))
    return [path for _, path in sorted(found)]


def lines_of(path, start=0):
    """Each whole line of a file, from a byte offset, as text. A line still being written is left for
    next time. A gzipped rolled log is read from the top: there is no useful byte offset into one."""
    if path.suffix == '.gz':
        with gzip.open(path, 'rb') as f:
            for raw in f:
                if raw.endswith(b'\n'):
                    yield raw.decode('utf-8', 'replace')
        return
    with path.open('rb') as f:
        f.seek(start)
        for raw in f:
            if not raw.endswith(b'\n'):
                break
            yield raw.decode('utf-8', 'replace')


def catch_up(log, state, take, take_old, take_after):
    """Every line not counted yet, handed over one at a time, oldest first; returns (how many, state).
    Nothing is held in a list: a minute's worth is nothing, but a catch-up is a whole 100 MB log.

    Three sources, in this order: a rolled log never read (`backfill`), what was left in the file our
    path pointed at before it rolled (`tail_of_rolled`, which uses `take_after`), and the live file
    from where we stopped. `take_old` counts the backfill, because it reads hours already past and
    must not be told a visitor was heard a moment ago by a line from today."""
    log = Path(log)
    where = dict(state)
    read = backfill(log, where, take_old)
    try:
        now = log.stat()
    except FileNotFoundError:
        return read, where
    rolled = where.get('inode') not in (None, now.st_ino)
    if rolled or now.st_size < where.get('offset', 0):
        if rolled:
            read += tail_of_rolled(log, where, take, take_after)
        where['offset'] = 0
    at = min(where.get('offset', 0), now.st_size)
    with log.open('rb') as f:
        f.seek(at)
        for n, raw in enumerate(f, 1):
            if not raw.endswith(b'\n'):      # a line still being written: next time
                break
            take(raw.decode('utf-8', 'replace'))
            at += len(raw)
            read += 1
            if n >= MAX_LINES:
                break
    where['offset'] = at
    where['inode'] = now.st_ino
    # The newest line counted from the live file: after a roll, the file we were reading is gzipped
    # into a new one within moments, and this is the only thing that says where we had got to in it.
    where['last_ts'] = max(where.get('last_ts') or 0, take.newest[0])
    return read, where


def backfill(log, where, take):
    """One rolled log a run, oldest first, until none are left unread. The live file is only as old as
    the last roll, so without this the day and the week would hold the same hour or two as the three
    hours and take a week to fill (Justin, #performance, 22 Nov). A file at a time, rather than all of
    them: a whole log is some seconds of this process's own time, and the site comes first (Nice, in
    the unit beside this)."""
    left = where.get('old')
    if left is None:                         # the first run: everything beside the live log
        left = [path.name for path in rolled_logs(log)]
    read = 0
    while left and not read:
        path = log.parent / left.pop(0)
        try:
            for line in lines_of(path):
                take(line)
                read += 1
        except (OSError, EOFError):          # gone, not ours to read, or a gzip still being written
            pass                             # keep what it gave and go on: a file that can never be
    where['old'] = left                      # read must not stop every run from here to forever
    return read


def tail_of_rolled(log, where, take, take_after):
    """What was left unread in the file our path pointed at before it rolled, counted now.

    Two ways to find it, because lumberjack gzips a rolled file moments after renaming it, and the
    gzipped copy is a different file: by the inode we were reading, if it is still there, and in that
    case we know the byte we stopped at; otherwise the newest rolled file, read whole with everything
    we have already counted skipped by its timestamp. Without the second way, every roll would lose
    the minute between our last run and it."""
    inode, read = where.get('inode'), 0
    rolled = rolled_logs(log)
    for other in reversed(rolled):
        try:
            if inode is not None and other.stat().st_ino == inode:
                for line in lines_of(other, where.get('offset', 0)):
                    take(line)
                    read += 1
                return read
        except (OSError, EOFError):
            continue
    if rolled and where.get('last_ts'):
        after = take_after(where['last_ts'])
        try:
            for line in lines_of(rolled[-1]):
                after(line)
                read += 1
        except (OSError, EOFError):   # still being gzipped: keep its first lines and let the rest go,
            pass                      # rather than fail this run and every run after it (re, 22 Nov)
    return read


def counter(hours, seen, tells, state_dir, host, after=0, place_of=None):
    """A function that puts one log line into its hour's bucket, and remembers the newest line's time
    in `take.newest`. `seen` is the last time each visitor was heard, so a request after VISIT_GAP of
    quiet counts as a new visit; the backfill is given a `seen` of its own (catch_up says why).
    `after` skips lines already counted, which is how the tail of a gzipped rolled log is read
    without counting any of it twice.

    `tells` is, for each browser in its current visit, whether it has drawn a page of ours yet ('r'),
    the hour its visit began ('h'), and what it asked for before it drew one ('q'). A browser is taken at
    its word only once it has (drew_ours): until then its visit and its asks are counted with the robots,
    and when it does they are moved to the people, so a person's first page -- which always comes before
    its stylesheet -- is a person's too. Before 2 Dec every browser was a person on its word alone, and
    on PickiPedia that made 26,637 visits by people a day out of a sweep of one-ask visitors in browser
    clothing (Justin, #performance): over 12 Nov-2 Dec, 395,380 visitor-days asked /index.php over
    HTTP/2 and 19,075 ever asked load.php, which every page drawn in a browser does.

    `place_of` names the town an address is in. A visit is asked about once, as it begins, and its town is
    counted with it when it turns out to be a person's ('w', gone from the state an hour after the visit)."""
    newest = [0.0]

    def promote(visit):
        visit['r'] = 1
        if visit.get('c'):                       # its visit was counted with the robots: move it
            begun = hours.get(visit['h'])
            if begun is not None:
                to_people(begun['visits'])
                if visit.get('w'):
                    add(begun['places'], visit['w'])
        for hour, page, kind, what in visit.get('q') or ():
            bucket = hours.get(hour)
            if bucket is None:
                continue
            to_people(bucket['req'])
            add(bucket['clients'], CLAIM, -1)
            add(bucket['clients'], PERSON)
            if page:
                person_opened(bucket, page, kind, what)
        visit['q'] = []

    def take(line):
        try:
            row = json.loads(line)
        except ValueError:
            return
        if row.get('logger') != 'http.log.access' and 'request' not in row:
            return
        req = row.get('request') or {}
        ts = row.get('ts')
        if not isinstance(ts, (int, float)) or ts <= after:
            return
        if ts > newest[0]:
            newest[0] = ts
        headers = req.get('headers') or {}
        agent = first(headers, 'User-Agent')
        group = who_is_it(agent)
        hour = hour_of(ts)
        bucket = hours.setdefault(hour, empty_hour())
        bucket['bytes'] += int(row.get('size') or 0)
        status = int(row.get('status') or 0)
        code = str(status)[0] + 'xx'
        bucket['status'][code] = bucket['status'].get(code, 0) + 1

        uri = req.get('uri') or '/'
        path = uri.split('?')[0]
        furniture = FURNITURE.search(path)
        page = page_of(uri) if not furniture and opened(req, row, headers) else None
        if status == 404 and not furniture:      # asked for and not there, by anyone
            add(bucket['missing'], page_of(uri))
        kind, what = (referrer_of(first(headers, 'Referer'), host, req.get('host') or '', page)
                      if page else (None, None))

        day = datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%d')
        who = hashlib.blake2b(f'{salt_for(day, state_dir)}|{req.get("remote_ip", "")}|{agent}'.encode(),
                              digest_size=8).hexdigest()
        fresh = ts - seen.get(who, 0) > VISIT_GAP
        seen[who] = ts

        if group != 'people':
            bucket['req'][group] += 1
            # Every ask, the furniture of a page included: the question this answers is who is
            # asking, and a program that pulls a thousand images is as much of a load as one that
            # pulls pages.
            add(bucket['clients'], client_of(agent, group))
            if fresh:
                bucket['visits'][group] += 1
        else:
            visit = tells.get(who)
            if fresh or visit is None:
                # 'c': whether this visit was counted here. One already under way when its record
                # went missing was counted by whatever held it then, and isn't counted twice.
                visit = tells[who] = {'h': hour, 'r': 0, 'c': int(fresh), 'q': []}
                if fresh:
                    bucket['visits']['crawlers'] += 1
                    if place_of:
                        visit['w'] = place_of(req.get('remote_ip') or '')
            if (not visit['r'] and visit['q'] is not None and status < 400
                    and drew_ours(req, headers, path, page)):
                promote(visit)
            if visit['r']:
                bucket['req']['people'] += 1
                add(bucket['clients'], PERSON)
                if page:
                    person_opened(bucket, page, kind, what)
            else:
                bucket['req']['crawlers'] += 1
                add(bucket['clients'], CLAIM)
                if visit['q'] is not None:
                    if len(visit['q']) < HELD:
                        visit['q'].append([hour, page, kind, what])
                    else:                        # this many asks and nothing drawn: a robot's visit
                        visit['q'] = None
        if max(len(bucket.get(name) or {}) for name in KEEP) > BIG:
            trim(bucket)

    take.newest = newest
    return take


def places_by(path, spots):
    """A function from an address to the name of its town, noting in `spots` where that town is. None when
    this box has no ip_places.py, or no databases yet: then no towns are counted."""
    if not path or not Path(path).exists():
        return None
    spec = importlib.util.spec_from_file_location('ip_places', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    places = module.Places()
    if not places.ready():
        return None

    def place_of(address):
        if places.data_centre(address):
            return DATA_CENTRE
        town = places.town(address)
        if not town:
            return NO_TELLING
        spots.setdefault(town['place'], [town['lat'], town['lon']])
        return town['place']
    return place_of


def miles(a, b):
    lat, lon, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat) / 2) ** 2 + math.cos(lat) * math.cos(lat2) * math.sin((lon2 - lon) / 2) ** 2
    return 2 * 3958.8 * math.asin(min(1, math.sqrt(h)))


def towns(counts, spots, most=TOWNS):
    """Visits by town, most first: {'what', 'n', 'lat', 'lon'}. A town near a bigger one is counted with it, and
    what is left with fewer than NAMED is served as "elsewhere in" its state or country, with no lat and lon."""
    metros, rest = [], defaultdict(int)
    for place, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        at = spots.get(place)
        if not at:
            rest[place] += n
            continue
        for metro in metros:
            if abs(metro['at'][0] - at[0]) < METRO / 69 + 0.01 and miles(metro['at'], at) <= METRO:
                metro['n'] += n
                break
        else:
            metros.append({'what': place, 'n': n, 'at': at})
    rows = []
    for metro in metros:
        if metro['n'] >= NAMED:
            rows.append({'what': metro['what'], 'n': metro['n'], 'lat': round(metro['at'][0], 1),
                         'lon': round(metro['at'][1], 1)})
        else:
            rest['elsewhere in ' + metro['what'].rsplit(', ', 1)[-1]] += metro['n']
    rows += [{'what': what, 'n': n} for what, n in rest.items()]
    return sorted(rows, key=lambda row: (-row['n'], row['what']))[:most]


def busiest(counts):
    """A day's DAY_TOWNS busiest towns by name, and every visit from the rest under its state or country."""
    rows = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    kept = dict(rows[:DAY_TOWNS])
    for place, n in rows[DAY_TOWNS:]:
        add(kept, place if place.startswith('elsewhere in ') else 'elsewhere in ' + place.rsplit(', ', 1)[-1], n)
    return kept


def keep_days(kept, hours, spots):
    """Each day's visits by town, added up from its hours, beside the days already kept. A day is replaced only
    by a fuller count of itself: its early hours leave the state before the last of it does, and a count started
    again from the logs finds a day a file at a time."""
    days = dict(kept.get('days') or {})
    added = defaultdict(lambda: defaultdict(int))
    for hour, bucket in hours.items():
        for place, n in (bucket.get('places') or {}).items():
            added[hour[:10]][place] += n
    for day, counts in added.items():
        if sum(counts.values()) >= sum((days.get(day) or {}).values()):
            days[day] = busiest(counts)
    oldest = day_before(datetime.now(timezone.utc).strftime('%Y-%m-%d'), LATELY)
    days = {day: counts for day, counts in sorted(days.items()) if day > oldest}
    named = {place for counts in days.values() for place in counts}
    return {'days': days, 'spots': {place: at for place, at in spots.items() if place in named}}


def lately(kept):
    """The days kept, added up by town, and how many of them there are."""
    counts = defaultdict(int)
    for places in kept['days'].values():
        for place, n in places.items():
            counts[place] += n
    return {'since': min(kept['days'], default=None), 'days': len(kept['days']),
            'places': towns(counts, kept['spots'])}


def window(hours, back, oldest=None, spots=None):
    """The last `back` hours, added up, and how far back it actually reaches: `since` is the first
    hour this box has counted at all, `full` whether that is older than the window's own start, and
    `hours` how many hours inside the window hold anything. Without those, a window with an hour of
    history in it reads exactly like a quiet week (Justin, #performance, 22 Nov: "I'm not seeing a
    difference when I click the timeframes").

    `since` and `full` are about the box's reach, not about the oldest hour that happens to hold
    something: an hour with nothing in it is an hour we counted and nobody came. Reading it the other
    way made the three hours say "not full" while the day said "full", during a catch-up that hadn't
    yet reached the hour in between."""
    first = hour_of(time.time() - back * 3600)
    req, visits, status = dict.fromkeys(WHO, 0), dict.fromkeys(WHO, 0), defaultdict(int)
    lists = {name: defaultdict(int) for name in MOST}
    size, views, held, places = 0, 0, [], defaultdict(int)
    for hour, bucket in hours.items():
        if hour < first:
            continue
        if any(bucket['req'].values()):
            held.append(hour)
        size += bucket.get('bytes', 0)
        views += bucket.get('views', 0)
        for group in WHO:
            req[group] += bucket['req'].get(group, 0)
            visits[group] += bucket['visits'].get(group, 0)
        for code, n in bucket.get('status', {}).items():
            status[code] += n
        for name in lists:
            for what, n in bucket.get(name, {}).items():
                lists[name][what] += n
        for what, n in bucket.get('places', {}).items():
            places[what] += n
    reaches = oldest or (min(held) if held else None)
    out = {'requests': req, 'visits': visits, 'views': views, 'bytes': size,
           'status': dict(sorted(status.items())),
           'since': (reaches + ':00:00+00:00') if reaches else None,
           'hours': len(held), 'full': bool(reaches) and reaches <= first}
    for name, rows in lists.items():
        out[name] = [{'what': what, 'n': n} for what, n in sorted(rows.items(), key=lambda kv: -kv[1])[:MOST[name]]]
    if spots is not None:
        out['places'] = towns(places, spots)
    return out


def main():
    ask = argparse.ArgumentParser(description=__doc__)
    ask.add_argument('--log', required=True)
    ask.add_argument('--state', required=True, help='hours.json and salt.json: a directory nothing serves')
    ask.add_argument('--out', required=True, help='traffic.json: written where Caddy serves /stats/ from')
    ask.add_argument('--site', required=True)
    ask.add_argument('--host', default='', help='the site\'s own name, to tell a link followed here from a link in')
    ask.add_argument('--places', default='', help='ip_places.py, to count visits by town; without it, no towns')
    args = ask.parse_args()

    store = Path(args.state) / 'hours.json'
    try:
        kept = json.loads(store.read_text())
    except (OSError, ValueError):
        kept = {}
    days_file = Path(args.state) / 'days.json'
    try:
        days = json.loads(days_file.read_text())
    except (OSError, ValueError):
        days = {}
    spots = days.get('spots') or {}
    place_of = places_by(args.places, spots)
    # Counting towns is a rule too: the first run that can starts again from the logs, so the week has them at
    # once. A run that has lost the databases goes on with the count it has.
    rules = f'{RULES}+places' if place_of or str(kept.get('rules')).endswith('+places') else RULES
    if kept and kept.get('rules') != rules:
        # Counted by other rules -- before 2 Dec, every browser a person on its word. Hours like that
        # can't be added to these, and left alone they would hold the windows wrong for a week, so the
        # count starts again from the logs on disk: the live one now, and the rolled ones a file a
        # minute, oldest first, as on the first run. Each window says how far back that reaches.
        print(f'{args.site}: counted by other rules; counting again from the logs')
        kept = {}
    hours = kept.get('hours') or {}
    for bucket in hours.values():
        # An hour saved by an older version of this script holds none of the lists that version
        # didn't have. Fill them in here, once, rather than guard every place that counts into one:
        # the hour a new version first runs in was written by the old one, so that is the usual path.
        for name, blank in empty_hour().items():
            bucket.setdefault(name, blank)
    seen = kept.get('seen') or {}
    old_seen = kept.get('old_seen') or {}
    tells = kept.get('tells') or {}
    old_tells = kept.get('old_tells') or {}
    state = kept.get('log') or {}
    host = args.host or args.site

    read, state = catch_up(args.log, state,
                           counter(hours, seen, tells, args.state, host, place_of=place_of),
                           counter(hours, old_seen, old_tells, args.state, host, place_of=place_of),
                           lambda after: counter(hours, seen, tells, args.state, host, after=after,
                                                 place_of=place_of))
    for bucket in hours.values():
        trim(bucket)

    oldest = hour_of(time.time() - HOURS_KEPT * 3600)
    hours = {h: b for h, b in sorted(hours.items()) if h >= oldest}
    stale = time.time() - VISIT_GAP * 2
    seen = {who: when for who, when in seen.items() if when > stale}
    tells = {who: visit for who, visit in tells.items() if who in seen}
    left = len(state.get('old') or ())
    if not left:                    # the backfill is done; its visitors are nobody's business now
        old_seen, old_tells = {}, {}
    elif old_seen:                  # only the last hour of it is needed to carry visits across a file
        edge = max(old_seen.values()) - VISIT_GAP * 2
        old_seen = {who: when for who, when in old_seen.items() if when > edge}
        old_tells = {who: visit for who, visit in old_tells.items() if who in old_seen}

    write(store, {'rules': rules, 'hours': hours, 'seen': seen, 'old_seen': old_seen, 'tells': tells,
                  'old_tells': old_tells, 'log': state}, private=True)
    counts_towns = str(rules).endswith('+places')
    if counts_towns:
        days = keep_days(days, hours, spots)
        write(days_file, days, private=True)
    write(Path(args.out), {
        'site': args.site,
        'host': host,
        'updated': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'read': read,
        'since': (min(hours) + ':00:00+00:00') if hours else None,
        'catching_up': left,
        'windows': {name: window(hours, back, min(hours) if hours else None, spots if counts_towns else None)
                    for name, back in WINDOWS},
        **({'where': lately(days)} if counts_towns else {}),
    })
    print(f'{args.site}: {read} lines, {len(hours)} hours kept, {left} rolled logs left to read')


def write(path, body, private=False):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(body, separators=(',', ':')))
    os.chmod(tmp, 0o600 if private else 0o644)
    tmp.replace(path)


if __name__ == '__main__':
    sys.exit(main())
