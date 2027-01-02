#!/usr/bin/env python3
"""Which town an address is in, near enough to say which scene is nearest, asked of a file on this box.

Justin, #interfaces, 29 Dec 2026, in St. Pete and shown Asheville: "how are we doing geolocation? ... Also,
can we keep stats somewhere about where people are and thus figure out what scenes are most needed?"

Three uses, one file:

  ip_places.py fetch    this month's databases from DB-IP, into HOME (a timer, daily: it asks for nothing
                        when this month's are here)
  ip_places.py serve    http://127.0.0.1:PORT/where, which Caddy hands /where: the town of whoever asks,
                        {"place": "St. Petersburg, Florida", "lat": 27.77, "lon": -82.64}, or {} when there
                        is no telling. The Main Page's script picks the nearest scene with it.
  import                the traffic rollup (roles/goaccess) counts visits by town with Places

No address leaves this box: the databases are DB-IP's free City and ASN ones, downloaded whole. The server
writes nothing down. They are CC BY 4.0, which asks for a link to https://db-ip.com on a page that shows what
they say: the scenes box on the Main Page and magenta's stats page carry it.

A data centre's address says where a machine is, not a reader: robots and most VPNs come out of one, so it
has no town here. The names in DATA_CENTRE are of the companies those addresses belong to. Cloudflare, Fastly
and Akamai's own are left off on purpose: Apple's Private Relay leaves through them, near its reader.
"""

import gzip
import http.server
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

HOME = Path(os.environ.get('IP_PLACES_HOME', '/var/lib/ip-places'))
FROM = 'https://download.db-ip.com/free/dbip-{kind}-lite-{month}.mmdb.gz'
KINDS = ('city', 'asn')
DATA_CENTRE = re.compile(
    r'amazon|aws\b|google(?! fiber)|microsoft|hetzner|\bovh|digital ?ocean|linode|oracle|alibaba|tencent|contabo|'
    r'\bm247|datacamp|vultr|choopa|constant company|leaseweb|scaleway|online s\.a\.s|ionos|godaddy|colocrossing|'
    r'quadranet|psychz|zenlayer|packethub|tzulo|31173|performive|clouvider|cdn77|g-?core|\bbytedance|'
    r'\bhost|hosting\b|\bclouds?\b|\bservers?\b|data ?cent(?:er|re)|\bvpn|\bcolo\b|colocation', re.I)


class Places:
    """The two databases, opened, and opened again when the timer has put newer ones in their place."""

    def __init__(self, home=None):
        self.home, self.open, self.stamp = Path(home or HOME), {}, None

    def ready(self):
        """Whether there is a city database to ask."""
        import maxminddb                       # python3-maxminddb; not asked for until there's a use for it
        try:
            stamp = tuple((self.home / f'{kind}.mmdb').stat().st_mtime_ns for kind in KINDS)
        except OSError:
            return False
        if stamp != self.stamp:
            self.open = {kind: maxminddb.open_database(str(self.home / f'{kind}.mmdb')) for kind in KINDS}
            self.stamp = stamp
        return True

    def _ask(self, kind, address):
        try:
            return self.open[kind].get(address) or {}
        except ValueError:                     # not an address
            return {}

    def data_centre(self, address):
        return bool(DATA_CENTRE.search(self._ask('asn', address).get('autonomous_system_organization') or ''))

    def town(self, address):
        """{'place', 'lat', 'lon'}, or None when the database doesn't know."""
        said = self._ask('city', address)
        spot = said.get('location') or {}
        if spot.get('latitude') is None or spot.get('longitude') is None:
            return None
        def name(of):
            return ((of or {}).get('names') or {}).get('en') or ''
        # "Amsterdam (Amsterdam-Centrum)" is Amsterdam
        city = re.sub(r'\s*\(.*\)$', '', name(said.get('city')))
        country = said.get('country') or {}
        within = name((said.get('subdivisions') or [None])[0]) if country.get('iso_code') == 'US' else ''
        place = ', '.join(part for part in (city, within or name(country)) if part)
        return {'place': place, 'lat': round(spot['latitude'], 2), 'lon': round(spot['longitude'], 2)} if place else None


def months(today):
    """This month and the last, as DB-IP names its files: the first of a month can come before its file does."""
    return [today.strftime('%Y-%m'), (today.replace(day=1) - timedelta(days=1)).strftime('%Y-%m')]


def fetch(home=None, today=None, get=urllib.request.urlopen):
    """This month's databases, or last month's, each put in place whole or not at all. True when both are here."""
    import maxminddb
    home = Path(home or HOME)
    wanted = months(today or date.today())
    here = 0
    for kind in KINDS:
        file, says = home / f'{kind}.mmdb', home / f'{kind}.month'
        held = says.read_text().strip() if says.exists() and file.exists() else ''
        for month in wanted:
            if held == month:
                break
            fresh = home / f'{kind}.new'
            try:
                ask = urllib.request.Request(FROM.format(kind=kind, month=month), headers={'User-Agent': 'ip-places'})
                with get(ask, timeout=120) as answer, gzip.open(answer) as body, fresh.open('wb') as out:
                    shutil.copyfileobj(body, out)
                maxminddb.open_database(str(fresh)).close()      # a page saying no, or half a file, is not one
            except (OSError, EOFError, ValueError, maxminddb.InvalidDatabaseError) as why:
                print(f'{kind} {month}: {why}')
                fresh.unlink(missing_ok=True)
                continue
            fresh.chmod(0o644)
            fresh.replace(file)
            says.write_text(month + '\n')
            held = month
            print(f'{kind} {month}: here')
            break
        here += bool(held)
    return here == len(KINDS)


class Where(http.server.BaseHTTPRequestHandler):
    places = None

    def log_message(self, *args):              # nothing about who asked is written down
        pass

    def do_GET(self):
        if self.path.split('?')[0] != '/where':
            return self.answer(404, {})
        # Caddy's own word for who asked. It drops whatever a reader sends under this name, and the last in the
        # list is the one it added.
        address = (self.headers.get('X-Forwarded-For') or '').split(',')[-1].strip()
        said = None
        if address and self.places.ready() and not self.places.data_centre(address):
            said = self.places.town(address)
        self.answer(200, said or {})

    def answer(self, status, body):
        body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(port, home=None):
    handler = type('Handler', (Where,), {'places': Places(home), 'timeout': 10})
    return http.server.ThreadingHTTPServer(('127.0.0.1', port), handler)


def main():
    if sys.argv[1:] == ['fetch']:
        return 0 if fetch() else 1
    if len(sys.argv) == 3 and sys.argv[1] == 'serve':
        serve(int(sys.argv[2])).serve_forever()
        return 0
    print('ip_places.py fetch | serve <port>', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
