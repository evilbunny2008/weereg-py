"""Test the station census API. The database layer is mocked, so no MySQL is needed."""
import time
from unittest import mock

import pytest

import weereg

UUID = '680888cc-d15d-4123-9ac1-82272cc032ac'


@pytest.fixture
def client():
    app = weereg.create_app({'TESTING': True, 'WEEREG_MIN_DELAY': 23 * 3600,
                             'WEEREG_LOGGING': {'version': 1}})
    return app.test_client()


@pytest.fixture
def db():
    with mock.patch.object(weereg.db, 'insert_into_census') as insert, \
            mock.patch.object(weereg.db, 'get_census_last_seen', return_value=None) as last:
        yield insert, last


def test_post_all_fields(client, db):
    insert, _ = db
    resp = client.post('/api/v2/census/', json={
        'station_uuid': UUID.upper(),
        'weewx_info': '5.7.0',
        'python_info': '3.13.5',
        'platform_info': 'Linux-6.12.0-amd64-x86_64-with-glibc2.41',
        'config_path': '/etc/weewx//weewx.conf',
        'entry_path': '/usr/share/weewx/weewxd.py',
        'station_url': 'https://example.com',   # unknown here: ignored
    })
    assert resp.status_code == 200 and resp.text == 'OK'
    record = insert.call_args.args[0]
    assert record['station_uuid'] == UUID          # canonical, lower case
    assert record['config_path'] == '/etc/weewx/weewx.conf'
    assert 'station_url' not in record
    assert 'last_addr' not in record
    assert abs(record['last_seen'] - time.time()) < 5


def test_post_minimum(client, db):
    insert, _ = db
    resp = client.post('/api/v2/census', json={'station_uuid': UUID, 'weewx_info': '5.7.0'})
    assert resp.text == 'OK'
    record = insert.call_args.args[0]
    assert set(record) == {'station_uuid', 'weewx_info', 'last_seen', 'source'}


@pytest.mark.parametrize('body, reason', [
    ({'weewx_info': '5.7.0'}, 'Missing parameter station_uuid'),
    ({'station_uuid': 'https://example.com', 'weewx_info': '5.7.0'}, 'Invalid station_uuid'),
    ({'station_uuid': UUID}, 'Missing parameter weewx_info'),
    ({'station_uuid': UUID, 'weewx_info': '5.7.0', 'python_info': 3.13}, 'must be a string'),
])
def test_post_rejected(client, db, body, reason):
    insert, _ = db
    resp = client.post('/api/v2/census', json=body)
    assert resp.status_code == 200
    assert resp.text.startswith('FAIL') and reason in resp.text
    insert.assert_not_called()


def test_post_not_json(client, db):
    resp = client.post('/api/v2/census', data='hello', content_type='text/plain')
    assert resp.text.startswith('FAIL')


def test_post_too_often(client, db):
    insert, last = db
    last.return_value = int(time.time()) - 3600
    resp = client.post('/api/v2/census', json={'station_uuid': UUID, 'weewx_info': '5.7.0'})
    assert resp.status_code == 429
    insert.assert_not_called()


def test_census_stats(client):
    data = {'3.11.2': [[1, 2], [5, 6]], '3.11.4': [[2], [1]], '3.13.5': [[2], [3]]}
    with mock.patch.object(weereg.db, 'get_stats', return_value=data) as get_stats:
        resp = client.get('/api/v2/census/stats/python_info?consolidate=1')
    assert resp.status_code == 200
    assert get_stats.call_args.kwargs['table'] == 'census'
    assert resp.json == {'3.11': [[1, 2], [5, 7]], '3.13': [[2], [3]]}


def test_census_stats_bad_type(client):
    assert client.get('/api/v2/census/stats/station_type').status_code == 400
    assert client.get('/api/v2/census/stats/python_info?since=1&max_age=1d').status_code == 400


@pytest.mark.parametrize('info_type, table', [
    ('python_info', 'census'), ('platform_info', 'census'), ('installer_info', 'census'),
    ('weewx_info', 'stations'), ('station_type', 'stations'), ('station_model', 'stations'),
])
def test_registry_stats_tables(client, info_type, table):
    with mock.patch.object(weereg.db, 'get_stats', return_value={}) as get_stats:
        assert client.get(f'/api/v2/stats/{info_type}').status_code == 200
    assert get_stats.call_args.kwargs['table'] == table


def test_post_records_source(client, db):
    insert, _ = db
    client.post('/api/v2/census', json={'station_uuid': UUID, 'weewx_info': '5.7.0'})
    assert insert.call_args.args[0]['source'] == 'census'


# ---------- Older clients, which send installation details to the registry

OLD_REGISTRATION = {
    'station_url': 'https://acme-weather.net',
    'description': 'Test',
    'latitude': 45.0,
    'longitude': -122.0,
    'station_type': 'Vantage',
    'station_model': 'Vantage Pro2',
    'weewx_info': '5.6.0',
    'python_info': '3.11.2',
    'platform_info': 'Linux-6.1.0-armv7l-with-glibc2.36',
    'config_path': '/etc/weewx/weewx.conf',
    'entry_path': '/usr/share/weewx/weewxd.py',
}


@pytest.fixture
def registry_db():
    with mock.patch.object(weereg.db, 'insert_into_stations') as stations, \
            mock.patch.object(weereg.db, 'insert_into_census') as census, \
            mock.patch.object(weereg.db, 'get_last_seen', return_value=1), \
            mock.patch.object(weereg, 'validators') as validators:
        validators.url.return_value = True
        yield stations, census


@pytest.mark.parametrize('method', ['v2', 'v1'])
def test_old_client_details_go_to_census(client, registry_db, method):
    stations, census = registry_db
    if method == 'v2':
        resp = client.post('/api/v2/stations', json=dict(OLD_REGISTRATION))
    else:
        resp = client.get('/api/v1/stations', query_string=OLD_REGISTRATION)
    assert resp.text == 'OK'

    station_row = stations.call_args.args[0]
    for key in weereg.db.INSTALL_FIELDS:
        assert key not in station_row
    assert station_row['station_url'] == 'https://acme-weather.net'
    assert station_row['weewx_info'] == '5.6.0'

    census_row = census.call_args.args[0]
    assert census_row['source'] == 'registry'
    assert census_row['station_uuid'] == weereg.db.legacy_uuid('https://acme-weather.net')
    assert census_row['weewx_info'] == '5.6.0'
    assert census_row['python_info'] == '3.11.2'
    assert census_row['config_path'] == '/etc/weewx/weewx.conf'
    assert census_row['last_seen'] == station_row['last_seen']
    assert 'last_addr' not in census_row and 'station_url' not in census_row


def test_new_client_registration_adds_no_census(client, registry_db):
    stations, census = registry_db
    reg = {k: v for k, v in OLD_REGISTRATION.items() if k not in weereg.db.INSTALL_FIELDS}
    assert client.post('/api/v2/stations', json=reg).text == 'OK'
    stations.assert_called_once()
    census.assert_not_called()


def test_census_failure_does_not_fail_registration(client, registry_db):
    import pymysql.err
    _, census = registry_db
    census.side_effect = pymysql.err.OperationalError('boom')
    assert client.post('/api/v2/stations', json=dict(OLD_REGISTRATION)).text == 'OK'


def test_legacy_uuid():
    a = weereg.db.legacy_uuid('https://acme-weather.net')
    assert a == weereg.db.legacy_uuid('https://acme-weather.net')
    assert a != weereg.db.legacy_uuid('https://other.net')
    import uuid
    assert str(uuid.UUID(a)) == a


def test_migrate_history():
    """migrate_history() replaces earlier 'history' rows and copies rows with details."""
    app = weereg.create_app({'TESTING': True, 'WEEREG_LOGGING': {'version': 1},
                             'WEEREG_MYSQL_USER': 'u', 'WEEREG_MYSQL_PASSWORD': 'p'})
    rows = [('https://a.net', '5.6.0', '3.11.2', None, '/etc/weewx/weewx.conf', None, 100),
            ('https://b.net', None, None, 'Linux', None, None, 200)]
    reader = mock.MagicMock()
    reader.fetchmany.side_effect = [rows, []]
    read_conn = mock.MagicMock()
    read_conn.cursor.return_value.__enter__.return_value = reader
    writer = mock.MagicMock()
    write_conn = mock.MagicMock()
    write_conn.cursor.return_value.__enter__.return_value = writer
    with app.app_context(), \
            mock.patch.object(weereg.db, 'get_db', return_value=write_conn), \
            mock.patch('pymysql.connect', return_value=read_conn):
        assert weereg.db.migrate_history() == 2
    assert "DELETE FROM weereg.census WHERE source = 'history'" in \
        writer.execute.call_args_list[0].args[0]
    values = writer.executemany.call_args.args[1]
    cols = weereg.db.CENSUS_COLUMNS
    first = dict(zip(cols, values[0]))
    second = dict(zip(cols, values[1]))
    assert first['station_uuid'] == weereg.db.legacy_uuid('https://a.net')
    assert first['python_info'] == '3.11.2' and first['last_seen'] == 100
    assert first['source'] == 'history'
    assert second['weewx_info'] == 'N/A' and second['platform_info'] == 'Linux'
