"""The traffic rollup, run over logs we write here: what it counts, what it refuses to keep, and how
far back it says it reaches.

It is the thing that decides what the public stats page holds, so the privacy line is tested as
plainly as the arithmetic: an OAuth code, a token and a typed search must not survive into the file
Caddy serves, and an address must not either.
"""

import gzip
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROLLUP = Path(__file__).resolve().parent.parent / 'files' / 'traffic-rollup.py'
BROWSER = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Safari/537.36'
CRAWLER = 'Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)'
OURS = 'memory-lane (magenta)'


PERSON = "a person's browser"
CLAIM = 'calls itself a browser'


def kind_of(uri):
    """What Caddy's log says a response was, by what was asked for."""
    path = uri.split('?')[0]
    if path.endswith('.css') or path == '/load.php':
        return 'text/css; charset=utf-8'
    if path.endswith('.js'):
        return 'text/javascript; charset=utf-8'
    if path.endswith(('.png', '.jpg', '.svg', '.ico')):
        return 'image/png'
    if path == '/api.php' or path.startswith('/api/'):
        return 'application/json; charset=utf-8'
    return 'text/html; charset=UTF-8'


def line(ts, uri='/', agent=BROWSER, ip='203.0.113.7', status=200, referer=None, size=1200,
         host='pickipedia.xyz', method='GET', dest=None, ctype=None):
    row = {'level': 'info', 'ts': ts, 'logger': 'http.log.access', 'msg': 'handled request',
           'request': {'remote_ip': ip, 'proto': 'HTTP/2.0', 'method': method, 'host': host,
                       'uri': uri, 'headers': {'User-Agent': [agent]}},
           'status': status, 'size': size,
           'resp_headers': {'Content-Type': [ctype or kind_of(uri)]}}
    if referer:
        row['request']['headers']['Referer'] = [referer]
    if dest:
        row['request']['headers']['Sec-Fetch-Dest'] = [dest]
    return json.dumps(row) + '\n'


def read(ts, uri, ip='203.0.113.7', agent=BROWSER, referer=None, host='pickipedia.xyz'):
    """A person reading a page, as a browser asks for it: the page, then -- half a second on -- the
    stylesheet it asks for on the page's behalf, which names the page as its Referer. That second ask is
    what makes it a person: a program that fetches the page and goes never makes it."""
    return (line(ts, uri, agent=agent, ip=ip, referer=referer, host=host, dest='document')
            + line(ts + 0.5, '/load.php?lang=en&modules=site.styles&only=styles', agent=agent, ip=ip,
                   referer=f'https://{host}{uri}', host=host, dest='style'))


def run(tmp, log='access.log', places=None):
    """One run of the rollup over tmp/<log>, as the timer runs it. Returns what it serves."""
    out = tmp / 'served' / 'traffic.json'
    out.parent.mkdir(exist_ok=True)
    (tmp / 'state').mkdir(exist_ok=True)
    done = subprocess.run([sys.executable, str(ROLLUP), '--log', str(tmp / log),
                           '--state', str(tmp / 'state'), '--out', str(out),
                           '--site', 'pickipedia', '--host', 'pickipedia.xyz',
                           *(['--places', str(places)] if places else [])],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(out.read_text())


@pytest.fixture
def now():
    """Now; or, in the first two minutes of a day (UTC), the end of the day before. The salt changes at
    midnight, so a visit written across it is two visitors, and most tests here write one over the last
    two minutes."""
    at = time.time()
    return at - at % 86400 - 1 if at % 86400 < 130 else at


def test_people_crawlers_and_ours_are_counted_apart(tmp_path, now):
    (tmp_path / 'access.log').write_text(
        read(now - 60, '/index.php?title=Doc_Watson')
        + line(now - 50, '/index.php?title=Doc_Watson', agent=CRAWLER, ip='66.249.66.1')
        + line(now - 40, '/api.php?action=query', agent=OURS, ip='10.0.0.2'))
    body = run(tmp_path)
    three = body['windows']['3h']
    assert three['requests'] == {'people': 2, 'crawlers': 1, 'ours': 1}   # the page, and its stylesheet
    assert three['visits'] == {'people': 1, 'crawlers': 1, 'ours': 1}
    assert three['views'] == 1


def test_a_page_keeps_its_title_and_loses_everything_else(tmp_path, now):
    """Until 2 Dec this looked for "what+I+typed", which parse_qsl had already decoded to "what I
    typed" -- so it could never fail, and the search box's words were being kept all along. Both
    spellings now, in the served file and in the state beside it."""
    (tmp_path / 'access.log').write_text(
        read(now - 60, '/index.php?title=Doc_Watson&code=0b4c1e2f3a&access_token=sekrit')
        + read(now - 50, '/index.php?search=what+I+typed&title=Special:Search&fulltext=1'))
    served = (tmp_path / 'served' / 'traffic.json')
    body = run(tmp_path)
    pages = [row['what'] for row in body['windows']['3h']['pages']]
    assert '/index.php?title=Doc_Watson' in pages
    assert '/index.php?title=Special:Search' in pages      # that someone searched, and not for what
    for kept in (served.read_text(), (tmp_path / 'state' / 'hours.json').read_text()):
        for secret in ('0b4c1e2f3a', 'sekrit', 'what+I+typed', 'what I typed', '203.0.113.7'):
            assert secret not in kept


def test_where_people_came_from_keeps_the_post_and_drops_the_query(tmp_path, now):
    (tmp_path / 'access.log').write_text(
        read(now - 60, '/wiki/Doc_Watson',
             referer='https://www.reddit.com/r/bluegrass/comments/1abc/doc_watson/?utm_source=share')
        + read(now - 50, '/wiki/Merle_Watson', referer='https://pickipedia.xyz/wiki/Doc_Watson'))
    body = run(tmp_path)
    three = body['windows']['3h']
    assert three['from'] == [{'what': 'www.reddit.com/r/bluegrass/comments/1abc/doc_watson/', 'n': 1}]
    # counted where they landed, as the page says -- until 2 Dec it was the page they left, and on a
    # page whose own script polls, every poll counted as a link followed
    assert three['followed'] == [{'what': '/wiki/Merle_Watson', 'n': 1}]
    assert 'utm_source' not in (tmp_path / 'served' / 'traffic.json').read_text()


def test_each_window_says_how_far_back_it_reaches(tmp_path, now):
    """Justin, #performance, 22 Nov: the three windows showed the same numbers, because the live log
    was an hour old. A window that holds an hour must not read like a quiet week."""
    (tmp_path / 'access.log').write_text(line(now - 600, '/wiki/Doc_Watson'))
    body = run(tmp_path)
    for key in ('3h', '24h', '7d'):
        assert body['windows'][key]['hours'] == 1
        assert body['windows'][key]['full'] is False
        assert body['windows'][key]['since'].endswith('+00:00')
    assert body['since'] == body['windows']['7d']['since']


def test_an_hour_nobody_came_is_still_an_hour_counted(tmp_path, now):
    """Seen live on maybelle mid-catch-up: the three hours said "not full" while the day said
    "full", because the hour exactly three back held nothing yet. How far back the count reaches is
    not the same question as which hours hold something."""
    (tmp_path / 'access.log').write_text(line(now - 5 * 3600, '/wiki/Doc_Watson')
                                         + line(now - 60, '/wiki/Merle_Watson'))
    body = run(tmp_path)
    three = body['windows']['3h']
    assert three['full'] is True                 # the count began five hours ago, before this window
    assert three['hours'] == 1                   # and only this hour holds anything
    assert three['since'] == body['windows']['24h']['since'] == body['since']
    assert body['windows']['24h']['full'] is False


def test_a_window_with_history_behind_it_is_full(tmp_path, now):
    hours = [now - h * 3600 for h in range(0, 5)]
    (tmp_path / 'access.log').write_text(''.join(line(ts, '/wiki/Doc_Watson') for ts in hours))
    body = run(tmp_path)
    assert body['windows']['3h']['full'] is True
    assert body['windows']['24h']['full'] is False
    assert body['windows']['24h']['hours'] == 5


def test_the_first_run_reads_the_rolled_logs_beside_the_live_one(tmp_path, now):
    """The live file is only as old as the last roll. Without the rolled ones, the day and the week
    would take a day and a week to mean anything."""
    (tmp_path / 'access-2026-11-20T06-00-00.000.log').write_text(
        ''.join(read(now - 30 * 3600 + n, f'/wiki/Page_{n}') for n in range(4)))
    (tmp_path / 'access-2026-11-21T06-00-00.000.log').write_text(
        ''.join(read(now - 10 * 3600 + n, f'/wiki/Page_{n}') for n in range(3)))
    (tmp_path / 'access.log').write_text(read(now - 60, '/wiki/Doc_Watson'))

    first = run(tmp_path)
    assert first['catching_up'] == 1          # one rolled log a run, oldest first
    assert first['windows']['7d']['views'] == 5    # the oldest roll, and the live page
    assert first['windows']['24h']['views'] == 1

    second = run(tmp_path)
    assert second['catching_up'] == 0
    assert second['windows']['7d']['views'] == 8
    assert second['windows']['24h']['views'] == 4
    assert second['windows']['3h']['views'] == 1
    assert second['windows']['7d']['visits']['people'] == 3      # one visit in each file

    third = run(tmp_path)                     # nothing is counted twice
    assert third['read'] == 0
    assert third['windows']['7d']['views'] == 8


@pytest.mark.parametrize('name', ['access.log.1.gz',                            # logrotate's
                                  'access-2026-11-21T06-00-00.000-size.log.gz',  # Caddy's own
                                  'access-2026-11-21T06-00-00.000-time.log.gz'])
def test_a_gzipped_rolled_log_is_read_too(tmp_path, now, name):
    """Caddy gzips a rolled log unless roll_uncompressed is set, so on both our boxes every rolled
    file ends .log.gz. A backfill that only looked for .log would find nothing at all."""
    with gzip.open(tmp_path / name, 'wb') as f:
        f.write(''.join(read(now - 5 * 3600 + n, '/wiki/Doc_Watson') for n in range(3)).encode())
    (tmp_path / 'access.log').write_text(read(now - 60, '/wiki/Merle_Watson'))
    body = run(tmp_path)
    assert body['windows']['24h']['views'] == 4


def test_the_tail_of_a_log_that_rolled_and_was_gzipped_is_counted_once(tmp_path, now):
    """The gzipped copy is a different file from the one we were reading, so its inode can't find it.
    What we hadn't counted is found by time instead -- and nothing before it is counted twice."""
    first, second = read(now - 600, '/wiki/Doc_Watson'), read(now - 300, '/wiki/Merle_Watson')
    (tmp_path / 'access.log').write_text(first)
    assert run(tmp_path)['read'] == 2

    # Caddy writes the second line, rolls the file away and gzips it, and starts a new one. The new
    # one is made beside the old and moved over it, so it is a different file and not the same inode
    # handed back (which is what Caddy's rename does: the old inode lives on inside the rolled file).
    with gzip.open(tmp_path / 'access-2026-11-22T02-00-00.000-size.log.gz', 'wb') as f:
        f.write((first + second).encode())
    (tmp_path / 'access.log.new').write_text(read(now - 120, '/wiki/Watson_Family'))
    (tmp_path / 'access.log.new').replace(tmp_path / 'access.log')

    body = run(tmp_path)
    assert body['windows']['3h']['views'] == 3     # not 4: the first page isn't re-counted
    assert [row['what'] for row in body['windows']['3h']['pages']] == [
        '/wiki/Doc_Watson', '/wiki/Merle_Watson', '/wiki/Watson_Family']
    assert run(tmp_path)['windows']['3h']['views'] == 3


def test_a_half_written_gzip_costs_its_own_lines_and_nothing_else(tmp_path, now):
    """re, 22 Nov: gzip.open raises EOFError on a truncated stream, which isn't an OSError. If that
    ends the run, a rolled file that is broken for good stops every run after it, and the served
    file never changes again. It must cost that one file and no more."""
    whole = ''.join(line(now - 4 * 3600, f'/wiki/Page_{n}') for n in range(200))
    cut = gzip.compress(whole.encode())[:-60]
    (tmp_path / 'access-2026-11-21T22-00-00.000-size.log.gz').write_bytes(cut)
    (tmp_path / 'access.log').write_text(read(now - 60, '/wiki/Doc_Watson'))

    body = run(tmp_path)                       # the run finishes, and the live page is counted
    assert body['windows']['3h']['views'] == 1
    assert body['catching_up'] == 0            # the broken file is behind us, not tried forever
    assert run(tmp_path)['windows']['24h']['views'] >= 1


def test_nothing_beside_the_log_is_read_twice_when_the_live_file_rolls(tmp_path, now):
    (tmp_path / 'access.log').write_text(read(now - 600, '/wiki/Doc_Watson'))
    run(tmp_path)
    (tmp_path / 'access.log').write_text(read(now - 600, '/wiki/Doc_Watson')
                                         + read(now - 300, '/wiki/Merle_Watson'))
    body = run(tmp_path)                       # appended: only the new lines are read
    assert body['read'] == 2
    assert body['windows']['3h']['views'] == 2

    (tmp_path / 'access.log').rename(tmp_path / 'access-2026-11-22T02-00-00.000.log')
    (tmp_path / 'access.log').write_text(read(now - 120, '/wiki/Watson_Family'))
    rolled = run(tmp_path)
    assert rolled['windows']['3h']['views'] == 3


def test_a_line_still_being_written_is_counted_next_time(tmp_path, now):
    whole = read(now - 300, '/wiki/Doc_Watson')
    (tmp_path / 'access.log').write_text(whole + whole[:40])
    first = run(tmp_path)
    assert first['read'] == 2
    (tmp_path / 'access.log').write_text(whole + whole)
    second = run(tmp_path)
    assert second['read'] == 2
    assert second['windows']['3h']['views'] == 2


def test_nothing_private_reaches_the_served_file(tmp_path, now):
    (tmp_path / 'access.log').write_text(read(now - 60, '/wiki/Doc_Watson', ip='198.51.100.23')
                                         + line(now - 30, '/wiki/Bill_Monroe', ip='198.51.100.24'))
    run(tmp_path)
    served = (tmp_path / 'served' / 'traffic.json').read_text()
    assert '198.51.100.23' not in served
    held = (tmp_path / 'state' / 'hours.json').read_text()      # each browser's visit, as it's held
    assert '198.51.100.23' not in held and '198.51.100.24' not in held
    salt = json.loads((tmp_path / 'state' / 'salt.json').read_text())
    assert salt and not any(value in served for value in salt.values())
    assert (tmp_path / 'state' / 'salt.json').stat().st_mode & 0o077 == 0
    assert (tmp_path / 'state' / 'hours.json').stat().st_mode & 0o077 == 0


def test_a_program_that_doesnt_say_it_is_a_browser_is_not_a_reader(tmp_path, now):
    """What Justin's million api.php asks turned out to be (#performance, 23 Nov): mwclient, and a
    node process, and neither is a person. Both were counted as people until this, which on
    PickiPedia put two million asks a week -- half of everything the box served -- in the readers'
    column."""
    (tmp_path / 'access.log').write_text(
        line(now - 60, '/api.php?action=query', agent='mwclient/0.11.0', ip='10.0.0.4')
        + line(now - 55, '/api.php?action=query', agent='node', ip='10.0.0.5')
        + line(now - 50, '/api.php?action=query', agent='', ip='10.0.0.6')
        + read(now - 45, '/wiki/Doc_Watson'))
    three = run(tmp_path)['windows']['3h']
    assert three['requests'] == {'people': 2, 'crawlers': 3, 'ours': 0}


def test_the_busiest_clients_are_named_and_the_people_are_not(tmp_path, now):
    """"What are these million asks" is a question the page can answer on its own, so each window
    names the programs behind its busiest rows. A person is never named: a browser's user agent next
    to what it asked for is most of a fingerprint, so a browser is only ever a person's, or one that
    calls itself a browser and never drew a page."""
    (tmp_path / 'access.log').write_text(
        ''.join(line(now - 100 + i, '/api.php?action=query', agent='mwclient/0.11.0', ip='10.0.0.4')
                for i in range(5))
        + line(now - 60, '/wiki/Doc_Watson', agent=CRAWLER, ip='66.249.66.1')
        + read(now - 50, '/wiki/Doc_Watson')
        + line(now - 45, '/index.php?title=Special:CreateAccount', ip='192.0.2.9')
        + line(now - 40, '/api.php?action=query', agent=OURS, ip='10.0.0.2'))
    body = run(tmp_path)
    clients = {row['what']: row['n'] for row in body['windows']['3h']['clients']}
    assert clients == {'mwclient': 5, 'Googlebot': 1, PERSON: 2, CLAIM: 1, 'memory-lane': 1}
    assert BROWSER not in (tmp_path / 'served' / 'traffic.json').read_text()


def test_an_hour_counted_before_the_clients_list_existed_is_still_read(tmp_path, now):
    """The buckets on each box were written by the version before this one, and they hold no clients
    list at all. A run that trips over that is a run that stops counting, quietly, on whichever box
    deployed first."""
    (tmp_path / 'access.log').write_text(read(now - 7200, '/wiki/Doc_Watson'))
    run(tmp_path)
    kept = json.loads((tmp_path / 'state' / 'hours.json').read_text())
    for bucket in kept['hours'].values():
        bucket.pop('clients', None)
    (tmp_path / 'state' / 'hours.json').write_text(json.dumps(kept))

    with (tmp_path / 'access.log').open('a') as log:      # as Caddy writes it: the next lines, appended
        log.write(read(now - 60, '/wiki/Bill_Monroe'))
    body = run(tmp_path)
    assert body['windows']['3h']['views'] == 2
    assert {row['what'] for row in body['windows']['3h']['clients']} == {PERSON}


def test_a_line_landing_in_an_hour_counted_before_the_clients_list_is_still_counted(tmp_path, now):
    """re's reproduction (#performance, 23 Nov 22:58Z), and the path a deploy actually takes: the old
    version wrote the hour we are still in, and the new version's first line lands in that same
    bucket. Counting into a list the bucket doesn't hold killed the run before it saved anything, so
    the state stayed old-format and every run after it died the same way, for good. The served file
    freezes at deploy time, which reads exactly like a site nobody is visiting."""
    hour = (now - 3600) // 3600 * 3600      # an hour wholly past, so both reads share one bucket
    (tmp_path / 'access.log').write_text(read(hour + 10, '/wiki/Doc_Watson'))
    run(tmp_path)
    kept = json.loads((tmp_path / 'state' / 'hours.json').read_text())
    assert len(kept['hours']) == 1
    for bucket in kept['hours'].values():
        bucket.pop('clients', None)
    (tmp_path / 'state' / 'hours.json').write_text(json.dumps(kept))

    with (tmp_path / 'access.log').open('a') as log:
        log.write(read(hour + 20, '/wiki/Bill_Monroe'))
    body = run(tmp_path)
    assert body['windows']['3h']['views'] == 2
    assert {row['what']: row['n'] for row in body['windows']['3h']['clients']} == {PERSON: 2}
    # and the run saved its state, so the next one carries on rather than dying the same way
    assert 'clients' in next(iter(json.loads((tmp_path / 'state' / 'hours.json').read_text())['hours'].values()))


def test_a_browser_that_never_draws_a_page_is_not_a_person(tmp_path, now):
    """Justin, #performance, 2 Dec: "almost 25k visitors in the past 24 hours -- is that accurate?" It
    wasn't. Over 12 Nov-2 Dec, 395,380 visitor-days asked PickiPedia for /index.php over HTTP/2 and only
    19,075 ever asked for load.php, which every page drawn in a browser does: one-ask visitors in a
    browser's clothing, most of them at the sign-in and sign-up forms. A user agent is a claim; drawing a
    page is the evidence."""
    (tmp_path / 'access.log').write_text(
        ''.join(line(now - 120 + n, '/index.php?title=Special:CreateAccount', ip=f'192.0.2.{n}')
                for n in range(5))
        + read(now - 60, '/wiki/Doc_Watson'))
    three = run(tmp_path)['windows']['3h']
    assert three['visits'] == {'people': 1, 'crawlers': 5, 'ours': 0}
    assert three['requests'] == {'people': 2, 'crawlers': 5, 'ours': 0}
    assert three['views'] == 1
    assert [row['what'] for row in three['pages']] == ['/wiki/Doc_Watson']     # most read: by people


def test_a_persons_first_page_is_theirs_too(tmp_path, now):
    """The page always comes before the stylesheet that proves a browser drew it, so the page is counted
    with the robots for half a second -- and moved, with its visit and where it came from, when the
    stylesheet arrives. Here the two fall either side of an hour, so the move crosses buckets too."""
    edge = (now - 3600) // 3600 * 3600                   # the top of the last hour
    if edge % 86400 == 0:                                # midnight UTC, run between 01:00 and 02:00: the salt changes
        edge -= 3600                                     # there, so the two would be two visitors, and are meant to be
    (tmp_path / 'access.log').write_text(
        line(edge - 0.2, '/wiki/Doc_Watson', referer='https://news.ycombinator.com/item?id=1', dest='document')
        + line(edge + 0.3, '/load.php?modules=startup&only=scripts', referer='https://pickipedia.xyz/wiki/Doc_Watson'))
    body = run(tmp_path)
    three = body['windows']['3h']
    assert three['visits'] == {'people': 1, 'crawlers': 0, 'ours': 0}
    assert three['requests'] == {'people': 2, 'crawlers': 0, 'ours': 0}
    assert three['views'] == 1 and three['from'] == [{'what': 'news.ycombinator.com/item', 'n': 1}]
    kept = json.loads((tmp_path / 'state' / 'hours.json').read_text())['hours']
    assert sorted(kept) == sorted({datetime_hour(edge - 0.2), datetime_hour(edge + 0.3)})
    assert all(bucket['req']['crawlers'] == 0 and bucket['visits']['crawlers'] == 0 for bucket in kept.values())


def datetime_hour(ts):
    return time.strftime('%Y-%m-%dT%H', time.gmtime(ts))


def test_a_poll_from_the_page_is_evidence_too(tmp_path, now):
    """On magenta a returning reader's stylesheets and scripts may all come from the browser's cache, but
    the page's own script polls at once, and the poll names the page as its Referer (checked in a browser,
    2 Dec)."""
    (tmp_path / 'access.log').write_text(
        line(now - 60, '/moods/general/', host='magenta.cryptograss.live', dest='document')
        + line(now - 59, '/api/moods/live/', host='magenta.cryptograss.live', dest='empty',
               referer='https://magenta.cryptograss.live/moods/general/'))
    three = run(tmp_path)['windows']['3h']
    assert three['visits']['people'] == 1 and three['views'] == 1
    assert three['pages'] == [{'what': '/moods/general/', 'n': 1}]       # the poll is not a page


def test_a_link_followed_is_not_evidence(tmp_path, now):
    """A crawler sends a Referer as easily as a person clicks a link, so walking from page to page with
    one proves nothing. Only an ask made on a page's behalf does."""
    (tmp_path / 'access.log').write_text(
        line(now - 60, '/wiki/Doc_Watson', dest='document')
        + line(now - 50, '/wiki/Merle_Watson', referer='https://pickipedia.xyz/wiki/Doc_Watson', dest='document')
        + line(now - 40, '/wiki/Bill_Monroe', referer='https://pickipedia.xyz/wiki/Merle_Watson'))
    three = run(tmp_path)['windows']['3h']
    assert three['visits'] == {'people': 0, 'crawlers': 1, 'ours': 0}
    assert three['views'] == 0 and three['pages'] == [] and three['followed'] == []


def test_furniture_asked_for_from_somewhere_else_is_not_evidence(tmp_path, now):
    """An image of ours drawn on someone else's page, a stylesheet fetched with no Referer at all, and a
    Referer that names us on a 404: none of them is a browser drawing a page here."""
    (tmp_path / 'access.log').write_text(
        line(now - 60, '/images/thumb/a/aa/Kyle_Tuttle.jpg/120px-Kyle_Tuttle.jpg', ip='192.0.2.1',
             referer='https://elsewhere.example/blog/')
        + line(now - 55, '/load.php?modules=startup', ip='192.0.2.2')
        + line(now - 50, '/wp-admin/install.php', ip='192.0.2.3', status=404,
               referer='https://pickipedia.xyz/')
        + line(now - 45, '/robots.txt', ip='192.0.2.4', referer='https://pickipedia.xyz/'))
    three = run(tmp_path)['windows']['3h']
    assert three['visits']['people'] == 0 and three['requests']['people'] == 0
    assert three['missing'] == [{'what': '/wp-admin/install.php', 'n': 1}]   # asked for by anyone


def test_the_wiki_answers_to_more_than_one_name(tmp_path, now):
    """PickiPedia is served directly on more than one hostname. A page drawn on any of them is drawn
    here, and a link followed between them is a link inside the site."""
    (tmp_path / 'access.log').write_text(read(now - 60, '/wiki/Doc_Watson', host='pickipedia.cryptograss.live')
                                         + read(now - 50, '/wiki/Merle_Watson', host='pickipedia.cryptograss.live',
                                                referer='https://pickipedia.cryptograss.live/wiki/Doc_Watson'))
    three = run(tmp_path)['windows']['3h']
    assert three['visits']['people'] == 1 and three['views'] == 2
    assert three['followed'] == [{'what': '/wiki/Merle_Watson', 'n': 1}] and three['from'] == []


def test_a_frame_a_redirect_and_raw_text_are_not_pages_opened(tmp_path, now):
    """Magenta draws its sections in frames, the Bacon game asks Special:Redirect/file for its pictures
    (a 301 to the image), and scripts read pages with action=raw: none of those is someone opening a
    page, and until 2 Dec the pictures filled half of PickiPedia's "most read"."""
    (tmp_path / 'access.log').write_text(
        read(now - 60, '/bacon')
        + line(now - 59, '/index.php?title=Special:Redirect/file/Cory_Walker_Ryman.png&width=90',
               status=301, referer='https://pickipedia.xyz/bacon')
        + line(now - 58, '/index.php?title=PickiPedia:Bacon_taunts&action=raw', ctype='text/x-wiki',
               referer='https://pickipedia.xyz/bacon')
        + line(now - 57, '/tidings/?embed=1', dest='iframe', referer='https://pickipedia.xyz/bacon'))
    three = run(tmp_path)['windows']['3h']
    assert three['views'] == 1 and three['pages'] == [{'what': '/bacon', 'n': 1}]
    assert three['requests']['people'] == 5


def test_a_visit_that_asks_too_much_before_drawing_anything_stays_a_robots(tmp_path, now):
    """A browser draws a page at its second ask. One that has asked for twenty-five pages without
    drawing any is not a person who then started reading; it stays where it was counted."""
    pages = ''.join(line(now - 100 + n, f'/wiki/Page_{n}', dest='document') for n in range(25))
    (tmp_path / 'access.log').write_text(
        pages + line(now - 50, '/load.php?modules=startup', referer='https://pickipedia.xyz/wiki/Page_24'))
    three = run(tmp_path)['windows']['3h']
    assert three['visits'] == {'people': 0, 'crawlers': 1, 'ours': 0}
    assert three['views'] == 0 and three['requests']['crawlers'] == 26


def test_a_browser_still_waiting_to_draw_a_page_is_carried_to_the_next_run(tmp_path, now):
    """The timer runs once a minute, so the page can land in one run and its stylesheet in the next.
    What the browser asked for meanwhile is kept with its visit, in the state that nothing serves."""
    (tmp_path / 'access.log').write_text(line(now - 60, '/wiki/Doc_Watson', dest='document'))
    first = run(tmp_path)['windows']['3h']
    assert first['visits']['people'] == 0 and first['requests']['crawlers'] == 1
    with (tmp_path / 'access.log').open('a') as log:
        log.write(line(now - 59, '/load.php?modules=startup', referer='https://pickipedia.xyz/wiki/Doc_Watson'))
    second = run(tmp_path)['windows']['3h']
    assert second['visits'] == {'people': 1, 'crawlers': 0, 'ours': 0}
    assert second['requests'] == {'people': 2, 'crawlers': 0, 'ours': 0}
    assert second['pages'] == [{'what': '/wiki/Doc_Watson', 'n': 1}]


def test_hours_counted_by_other_rules_are_counted_again_from_the_logs(tmp_path, now):
    """The state each box holds today was counted with every browser a person on its word. Hours like
    that can't be added to these, and left alone they'd hold the day wrong for a day and the week for a
    week -- so the count starts again from the logs on disk, a rolled file a minute, as on the first run."""
    (tmp_path / 'access-2026-11-30T06-00-00.000-size.log.gz').write_bytes(gzip.compress(
        (line(now - 20 * 3600, '/index.php?title=Special:UserLogin', ip='192.0.2.7')
         + read(now - 20 * 3600 + 5, '/wiki/Bill_Monroe')).encode()))
    (tmp_path / 'access.log').write_text(read(now - 60, '/wiki/Doc_Watson'))
    (tmp_path / 'state').mkdir()
    old = {'hours': {datetime_hour(now - 3 * 3600): {
               'req': {'people': 26637, 'crawlers': 0, 'ours': 0}, 'visits': {'people': 26637, 'crawlers': 0, 'ours': 0},
               'bytes': 0, 'status': {}, 'pages': {'/api.php?action=query': 517214}, 'from': {}, 'followed': {},
               'missing': {}}},
           'seen': {}, 'old_seen': {}, 'log': {'offset': 0, 'old': []}}
    (tmp_path / 'state' / 'hours.json').write_text(json.dumps(old))

    first = run(tmp_path)
    # the rolled file (read again, 3 lines) and the live one (2), in the first run; the old hour gone,
    # not added to them
    assert first['read'] == 5 and first['catching_up'] == 0
    day = first['windows']['24h']
    assert day['visits'] == {'people': 2, 'crawlers': 1, 'ours': 0} and day['views'] == 2
    assert all(row['what'] != '/api.php?action=query' for row in first['windows']['7d']['pages'])
    assert json.loads((tmp_path / 'state' / 'hours.json').read_text())['rules'] == 2
    again = run(tmp_path)                                       # and the next run counts nothing twice
    assert again['read'] == 0 and again['windows']['24h']['visits'] == day['visits']


@pytest.mark.parametrize('method', ['POST', 'HEAD'])
def test_a_form_sent_from_our_page_is_not_evidence(tmp_path, now, method):
    """re, #ops.performance, 2 Dec: a form sent from one of our pages names it as its Referer as surely as
    a stylesheet does, and a bot forges that for nothing. The sweep makes one POST to api.php a visitor;
    with a Referer, each would have made a person of a login form. A HEAD is no browser's either."""
    login = '/index.php?title=Special:UserLogin'
    (tmp_path / 'access.log').write_text(''.join(
        line(now - 100 + n, login, ip=f'192.0.2.{n}', dest='document')
        + line(now - 99 + n, '/api.php', ip=f'192.0.2.{n}', method=method,
               referer=f'https://pickipedia.xyz{login}')
        + line(now - 98 + n, '/index.php?title=Special:UserLogin&action=submitlogin', ip=f'192.0.2.{n}',
               method=method, referer=f'https://pickipedia.xyz{login}')
        for n in range(3)) + read(now - 30, '/wiki/Doc_Watson'))
    three = run(tmp_path)['windows']['3h']
    assert three['visits'] == {'people': 1, 'crawlers': 3, 'ours': 0}
    assert three['views'] == 1 and three['pages'] == [{'what': '/wiki/Doc_Watson', 'n': 1}]
    assert three['requests'] == {'people': 2, 'crawlers': 9, 'ours': 0}


# ---- where people are (Justin, #interfaces, 29 Dec 2026) ----------------------------------------------------

# A stand-in for roles/ip-places/files/ip_places.py: towns by the address's last number.
PLACES = """
TOWNS = {'7': ('Tampa, Florida', 27.95, -82.46), '8': ('St. Petersburg, Florida', 27.77, -82.64),
         '9': ('Raleigh, North Carolina', 35.78, -78.64), '10': ('Floyd, Virginia', 36.91, -80.32)}
class Places:
    def ready(self):
        return True
    def data_centre(self, address):
        return address.endswith('.99')
    def town(self, address):
        at = TOWNS.get(address.split('.')[-1])
        return at and dict(zip(('place', 'lat', 'lon'), at))
"""


@pytest.fixture
def towns_on(tmp_path):
    code = tmp_path / 'ip_places.py'
    code.write_text(PLACES)
    return lambda: run(tmp_path, places=code)


def visits(now, last, n, net='203.0.113'):
    """n visits, each by a different browser at one address."""
    return ''.join(read(now - 600 + i, '/index.php?title=Doc_Watson', ip=f'{net}.{last}',
                        agent=f'{BROWSER} v{i}') for i in range(n))


def test_visits_are_counted_by_town_and_a_town_near_a_bigger_one_with_it(tmp_path, now, towns_on):
    (tmp_path / 'access.log').write_text(visits(now, 7, 5) + visits(now, 8, 2) + visits(now, 9, 3)
                                         + visits(now, 10, 2) + visits(now, 99, 1) + visits(now, 50, 1))
    body = towns_on()
    rows = body['windows']['24h']['places']
    assert (rows[0]['what'], rows[0]['n']) == ('Tampa, Florida', 7)
    assert abs(rows[0]['lat'] - 27.95) < 0.1 and abs(rows[0]['lon'] + 82.46) < 0.1
    said = {row['what']: row['n'] for row in rows}
    assert said == {'Tampa, Florida': 7, 'Raleigh, North Carolina': 3, 'elsewhere in Virginia': 2,
                    'a data centre or a VPN': 1, 'nobody can say': 1}
    assert {row['what']: row['n'] for row in body['where']['places']} == said
    assert sum(said.values()) == body['windows']['24h']['visits']['people']


def test_robots_are_nowhere_and_neither_is_a_browser_that_draws_nothing(tmp_path, now, towns_on):
    (tmp_path / 'access.log').write_text(line(now - 60, '/', agent=CRAWLER) + line(now - 50, '/', ip='203.0.113.8'))
    assert towns_on()['windows']['24h']['places'] == []


def test_a_town_of_few_visits_and_every_address_stay_out_of_what_is_served(tmp_path, now, towns_on):
    (tmp_path / 'access.log').write_text(visits(now, 10, 2))
    towns_on()
    served = (tmp_path / 'served' / 'traffic.json').read_text()
    assert 'Floyd' not in served and '203.0.113' not in served
    assert '203.0.113' not in ''.join(p.read_text() for p in (tmp_path / 'state').iterdir())


def test_the_days_outlast_the_hours(tmp_path, now, towns_on):
    (tmp_path / 'access.log').write_text(visits(now, 7, 4))
    towns_on()
    kept = json.loads((tmp_path / 'state' / 'days.json').read_text())
    old = time.strftime('%Y-%m-%d', time.gmtime(now - 40 * 86400))
    gone = time.strftime('%Y-%m-%d', time.gmtime(now - 200 * 86400))
    kept['days'][old] = {'Tampa, Florida': 10}
    kept['days'][gone] = {'Tampa, Florida': 1000}
    (tmp_path / 'state' / 'days.json').write_text(json.dumps(kept))
    body = towns_on()
    assert body['where']['since'] == old
    assert body['where']['places'][0]['n'] == 14
    assert body['windows']['7d']['places'][0]['n'] == 4


def test_a_box_that_begins_to_count_towns_counts_its_logs_again_once(tmp_path, now, towns_on):
    (tmp_path / 'access.log').write_text(visits(now, 7, 4))
    assert 'places' not in run(tmp_path)['windows']['24h']       # as magenta's box runs it
    assert 'where' not in run(tmp_path)
    for _ in range(2):
        body = towns_on()
        assert body['windows']['24h']['visits']['people'] == 4   # started again, not added to
        assert body['windows']['24h']['places'][0]['n'] == 4
