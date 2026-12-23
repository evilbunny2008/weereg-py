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
    assert set(record) == {'station_uuid', 'weewx_info', 'last_seen'}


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


def test_registry_stats_still_use_stations(client):
    with mock.patch.object(weereg.db, 'get_stats', return_value={}) as get_stats:
        client.get('/api/v2/stats/python_info')
    assert get_stats.call_args.kwargs.get('table', 'stations') == 'stations'
