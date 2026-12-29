"""ip_places.py, asked as the Main Page asks it, with stand-ins for DB-IP's two databases: what town it says,
whom it says nothing of, and what a download that isn't a database leaves in place."""

import gzip
import importlib.util
import io
import json
import threading
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

import pytest

CODE = Path(__file__).resolve().parent.parent / 'files' / 'ip_places.py'
spec = importlib.util.spec_from_file_location('ip_places', CODE)
ip_places = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ip_places)


def said(city, country='US', state=None, lat=1.0, lon=2.0, country_name='United States'):
    row = {'city': {'names': {'en': city}}, 'country': {'iso_code': country, 'names': {'en': country_name}},
           'location': {'latitude': lat, 'longitude': lon}}
    if state:
        row['subdivisions'] = [{'names': {'en': state}}]
    return row


CITY = {'203.0.113.7': said('St. Petersburg', state='Florida', lat=27.7709, lon=-82.6793),
        '198.51.100.9': said('Ashburn', state='Virginia', lat=39.04, lon=-77.49),
        '192.0.2.3': said('Amsterdam (Amsterdam-Centrum)', 'NL', 'North Holland', 52.37, 4.88, 'The Netherlands')}
ASN = {'203.0.113.7': 'Charter Communications Inc', '198.51.100.9': 'Amazon.com, Inc.', '192.0.2.3': 'KPN B.V.'}


class Base:
    def __init__(self, rows):
        self.rows = rows

    def get(self, address):
        if not address[0].isdigit():
            raise ValueError(address)
        return self.rows.get(address)


@pytest.fixture
def places(monkeypatch):
    held = ip_places.Places()
    held.open = {'city': Base(CITY), 'asn': Base({a: {'autonomous_system_organization': o} for a, o in ASN.items()})}
    monkeypatch.setattr(held, 'ready', lambda: True)
    return held


@pytest.fixture
def ask(places):
    server = ip_places.serve(0)
    server.RequestHandlerClass.places = places
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def asked(forwarded=None, path='/where'):
        request = urllib.request.Request(f'http://127.0.0.1:{server.server_address[1]}{path}',
                                         headers={'X-Forwarded-For': forwarded} if forwarded else {})
        with urllib.request.urlopen(request, timeout=5) as answer:
            assert answer.headers['Cache-Control'] == 'no-store'
            return json.loads(answer.read())
    yield asked
    server.shutdown()
    server.server_close()


def test_a_reader_in_st_pete_is_in_st_pete(ask):
    assert ask('203.0.113.7') == {'place': 'St. Petersburg, Florida', 'lat': 27.77, 'lon': -82.68}


def test_abroad_the_country_is_named_and_a_citys_district_is_not(ask):
    assert ask('192.0.2.3')['place'] == 'Amsterdam, The Netherlands'


@pytest.mark.parametrize('who', ['198.51.100.9', '203.0.113.200', 'nonsense', None])
def test_a_data_centre_an_unknown_address_and_no_address_are_nowhere(ask, who):
    assert ask(who) == {}


def test_caddys_word_for_who_asked_is_the_last_one(ask):
    assert ask('192.0.2.3, 203.0.113.7')['place'] == 'St. Petersburg, Florida'


def test_nothing_else_is_answered(ask):
    with pytest.raises(urllib.error.HTTPError) as no:
        ask('203.0.113.7', '/where/else')
    assert no.value.code == 404


def test_without_the_databases_it_cannot_tell(tmp_path):
    pytest.importorskip('maxminddb')
    assert ip_places.Places(tmp_path).ready() is False


@pytest.mark.parametrize('company, machine', [
    ('Amazon.com, Inc.', True), ('Google LLC', True), ('Google Fiber Inc.', False), ('M247 Europe SRL', True),
    ('Hetzner Online GmbH', True), ('Akamai Connected Cloud', True), ('Akamai Technologies, Inc.', False),
    ('Cloudflare, Inc.', False), ('Charter Communications Inc', False), ('T-Mobile USA, Inc.', False),
    ('Frontier Communications of America, Inc.', False), ('Space Exploration Technologies Corporation', False),
    ('University of South Florida', False), ('Some Hosting Ltd', True)])
def test_which_companies_addresses_are_machines(company, machine):
    assert bool(ip_places.DATA_CENTRE.search(company)) is machine


def test_a_months_name_and_the_one_before():
    assert ip_places.months(date(2027, 1, 1)) == ['2027-01', '2026-12']


class Answer(io.BytesIO):
    pass


def test_what_is_not_a_database_replaces_nothing(tmp_path):
    pytest.importorskip('maxminddb')
    for kind in ip_places.KINDS:
        (tmp_path / f'{kind}.mmdb').write_text('the one held')
        (tmp_path / f'{kind}.month').write_text('2026-12\n')
    asked = []

    def get(request, timeout):
        asked.append(request.full_url)
        return Answer(gzip.compress(b'<html>no</html>'))
    # January's isn't out: December's stays, and is not asked for again.
    assert ip_places.fetch(tmp_path, date(2027, 1, 1), get) is True
    assert [url.split('-')[-2:] for url in asked] == [['2027', '01.mmdb.gz']] * 2
    assert (tmp_path / 'city.mmdb').read_text() == 'the one held'
    assert not list(tmp_path.glob('*.new'))
