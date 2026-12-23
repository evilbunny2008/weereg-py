import datetime
import hashlib
import sys
import uuid

import click
import pymysql
import pymysql.cursors
from flask import current_app, g

from . import db

# The set of data columns in the schema. They can be in any order.
# TODO: read them dynamically from the databaase.
DATABASE_COLUMNS = [
    "station_url",
    "description",
    "latitude",
    "longitude",
    "station_type",
    "station_model",
    "weewx_info",
    "python_info",
    "platform_info",
    "last_addr",
    "last_seen",
    "config_path",
    "entry_path"
]
# Columns that are exposed to the public API
PUBLIC_STATION_COLUMNS = [
    "station_url",
    "description",
    "latitude",
    "longitude",
    "station_type",
    "station_model",
    "weewx_info",
    "python_info",
    "platform_info",
    "last_addr",
    "last_seen",
]
# Columns of the SQL table 'stations'
STATION_INFO = frozenset(DATABASE_COLUMNS)

# Columns of the SQL table 'census'. It is keyed by station_uuid. It holds no IP address, so
# that census records cannot be matched to registry records.
CENSUS_COLUMNS = (
    "station_uuid",
    "weewx_info",
    "python_info",
    "platform_info",
    "config_path",
    "entry_path",
    "last_seen",
    "source",
)

# Installation details. Older clients send these to the registry. They are stored in the
# census table instead of in 'stations'.
INSTALL_FIELDS = ("python_info", "platform_info", "config_path", "entry_path")

# Registry statistics that are now served from the census table.
CENSUS_STATS_TYPES = frozenset({"python_info", "platform_info", "installer_info"})


def legacy_uuid(station_url):
    """Return the census key for a station that has no UUID of its own (WeeWX 5.6 and
    earlier). It is derived from station_url, so it is the same every time for a station.

    Unlike a real census UUID, it can be traced back to station_url. That exposes nothing
    new: the registry has always stored these details together with station_url.
    """
    digest = hashlib.md5(f"weereg-legacy:{station_url}".encode('utf-8')).hexdigest()
    return str(uuid.UUID(digest))

# The tables that statistics can be calculated for, and the column that identifies a station
# in each.
STATS_TABLES = {
    'stations': 'station_url',
    'census': 'station_uuid',
}


def get_db():
    if 'db' not in g:
        g.db = pymysql.connect(host=current_app.config['WEEREG_MYSQL_HOST'],
                               port=current_app.config['WEEREG_MYSQL_PORT'],
                               user=current_app.config['WEEREG_MYSQL_USER'],
                               passwd=current_app.config['WEEREG_MYSQL_PASSWORD'],
                               db=current_app.config['WEEREG_MYSQL_DATABASE'],
                               autocommit=True,
                               init_command='SET time_zone = "+00:00"')
    return g.db


def close_db(e=None):
    db_conn = g.pop('db', None)

    if db_conn:
        db_conn.close()


def _run_schema(db_conn, schema_name):
    """Run each SQL statement in a schema file in package resources."""
    with current_app.open_resource(schema_name) as fd:
        contents = fd.read().decode('utf8')

    # The schema can consist of several SQL statements. Split on the semicolon.
    # Get rid of any resultant empty statements. Add the semicolon back in.
    queries = ["%s;" % q.strip() for q in contents.split(';') if q.strip()]

    with db_conn.cursor() as cursor:
        for query in queries:
            cursor.execute(query)


def init_db():
    """Initialize the MySQL database."""
    print("This will drop the 'stations' table, then reinitialize it.")
    print("OLD DATA WILL BE DESTROYED!!")
    while True:
        ans = input("Are you sure you want to do this (y/n)? ")
        if ans.strip() == 'y':
            break
        elif ans.strip() == 'n':
            sys.exit("Nothing done")

    db_conn = get_db()
    _run_schema(db_conn, 'stations_schema.sql')
    # The census table is created only if it does not exist already.
    _run_schema(db_conn, 'census_schema.sql')


def migrate_history(batch_size=5000):
    """Copy the installation details in the 'stations' table into the 'census' table.

    Each row of 'stations' that has any detail becomes a census row with source 'history',
    keyed by legacy_uuid(station_url). Rows copied by an earlier run are replaced, so this
    can be run more than once. The 'stations' table is not changed.

    Returns:
        int: The number of rows copied.
    """
    db_conn = get_db()
    with db_conn.cursor() as cursor:
        cursor.execute("DELETE FROM weereg.census WHERE source = 'history'")

    any_detail = " OR ".join(f"{col} IS NOT NULL" for col in INSTALL_FIELDS)
    select = (f"SELECT station_url, weewx_info, {', '.join(INSTALL_FIELDS)}, last_seen "
              f"FROM weereg.stations WHERE {any_detail}")
    placeholders = ", ".join(["%s"] * len(CENSUS_COLUMNS))
    insert = (f'INSERT INTO weereg.census ({", ".join(CENSUS_COLUMNS)}) '
              f'VALUES ({placeholders})')

    # Read with an unbuffered cursor, so the whole table is not held in memory.
    read_conn = pymysql.connect(host=current_app.config['WEEREG_MYSQL_HOST'],
                                port=current_app.config['WEEREG_MYSQL_PORT'],
                                user=current_app.config['WEEREG_MYSQL_USER'],
                                passwd=current_app.config['WEEREG_MYSQL_PASSWORD'],
                                db=current_app.config['WEEREG_MYSQL_DATABASE'],
                                cursorclass=pymysql.cursors.SSCursor,
                                init_command='SET time_zone = "+00:00"')
    count = 0
    try:
        with read_conn.cursor() as reader, db_conn.cursor() as writer:
            reader.execute(select)
            while True:
                rows = reader.fetchmany(batch_size)
                if not rows:
                    break
                values = []
                for row in rows:
                    station_url, weewx_info = row[0], row[1]
                    details = dict(zip(INSTALL_FIELDS, row[2:2 + len(INSTALL_FIELDS)]))
                    record = dict(details,
                                  station_uuid=legacy_uuid(station_url),
                                  weewx_info=weewx_info or 'N/A',
                                  last_seen=row[-1],
                                  source='history')
                    values.append([record.get(col) for col in CENSUS_COLUMNS])
                writer.executemany(insert, values)
                count += len(values)
    finally:
        read_conn.close()
    return count


def init_census_db():
    """Create the census table if it does not exist. Existing data is not touched."""
    _run_schema(get_db(), 'census_schema.sql')


@click.command('init-db')
def init_db_command():
    """Clear the existing data and create new tables."""
    init_db()
    click.echo('Initialized the database.')


@click.command('init-census-db')
def init_census_db_command():
    """Create the census table, if it does not exist. Does not touch existing data."""
    init_census_db()
    click.echo('Census table is ready.')


@click.command('migrate-census')
def migrate_census_command():
    """Copy installation details from the stations table into the census table."""
    count = migrate_history()
    click.echo(f'Copied {count} rows into the census table.')


def init_app(app):
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
    app.cli.add_command(init_census_db_command)
    app.cli.add_command(migrate_census_command)


def insert_into_stations(station_info):
    """Insert the station information into the database.
    Args:
        station_info(dict): Keys are columns in the database.
    """

    # This is the set of types in station_info that are also in the schema
    to_insert = STATION_INFO.intersection(station_info)

    # Get a list of sql type names and a list of their values.
    # Make sure the values are in quotation marks, because they might contain spaces.
    pairs = [(k, f'"{station_info[k]}"') for k in to_insert]
    columns, values = zip(*pairs)
    sql_stmt = f'INSERT INTO weereg.stations ({", ".join(columns)}) VALUES ({", ".join(values)});'

    db_conn = db.get_db()
    with db_conn.cursor() as cursor:
        cursor.execute(sql_stmt)

    return True


def get_last_seen(station_url):
    """Return the last time a station reported in.

    Args:
        station_url(str): The unique URL for the station.

    Returns:
        int|None: Time it was last seen in unix epoch time, or None if it has never been seen.
    """
    db_conn = db.get_db()
    with db_conn.cursor() as cursor:
        cursor.execute('SELECT last_seen FROM weereg.stations WHERE station_url=%s '
                       'ORDER BY last_seen DESC LIMIT 1',
                       station_url)
        result = cursor.fetchone()
        last_seen = result[0] if result else None
        return last_seen


def insert_into_census(census_info):
    """Insert a census record into the database.

    Args:
        census_info (dict): Keys are columns of the census table. Missing optional columns
            are stored as NULL.
    """
    values = [census_info.get(col) for col in CENSUS_COLUMNS]
    placeholders = ", ".join(["%s"] * len(CENSUS_COLUMNS))
    sql_stmt = (f'INSERT INTO weereg.census ({", ".join(CENSUS_COLUMNS)}) '
                f'VALUES ({placeholders});')
    db_conn = db.get_db()
    with db_conn.cursor() as cursor:
        cursor.execute(sql_stmt, values)
    return True


def get_census_last_seen(station_uuid):
    """Return the last time an installation sent a census, or None if it never has."""
    db_conn = db.get_db()
    with db_conn.cursor() as cursor:
        cursor.execute('SELECT MAX(last_seen) FROM weereg.census WHERE station_uuid=%s',
                       (station_uuid,))
        result = cursor.fetchone()
        return result[0] if result else None


# Prepare for the inner join:
t_list = ["t.%s" % col for col in PUBLIC_STATION_COLUMNS]
# Form it:
STATIONS_SINCE_SQL = f"""SELECT {", ".join(t_list)}
FROM weereg.stations t
INNER JOIN (
    SELECT station_url, MAX(last_seen) as MaxSeen
    FROM weereg.stations
    WHERE last_seen > %s
    GROUP BY station_url
    LIMIT %s
) tm ON t.station_url = tm.station_url AND t.last_seen = tm.MaxSeen
ORDER BY last_seen ASC
"""


def gen_stations_since(since=0, limit=None):
    """Generate a sequence of dictionaries.
    Each dictionary is the station information as of when a station was last seen.
    Args:
        since (float|int): Generate station information since this time.
        limit (int|None): Max number of stations to return. Default is 2000

    Yields:
        dict: Station information
    """
    limit = limit or 2000

    db_conn = db.get_db()
    with db_conn.cursor() as cursor:
        cursor.execute(STATIONS_SINCE_SQL, (since, limit))
        for result in cursor.fetchall():
            d = dict(zip(PUBLIC_STATION_COLUMNS, result))
            yield d


def get_stats(info_type, start_time=None, batch_size=7, table='stations'):
    """Get statistics for a particular type of information
    Args:
        info_type (str): Generall, something like 'python_info', or 'weewx_info'
        start_time (float|None): Earliest time to use. Default is use all time.
        batch_size (int): Chunk size to search for stations. Default is 7.
        table (str): 'stations' for the registry, or 'census' for the census. In the
            census, records that did not share info_type are left out, not counted as N/A.

    Returns:
        dict: Key is the information value (e.g., "3.8.1"). Value is a list
            of two lists. The first list is the timestamps, the second the count of the number
            of stations with the information value at that
            time [ [time1, time2, ...], [count1, count2, ...] ]

    """
    key = STATS_TABLES[table]
    db_conn = db.get_db()
    with db_conn.cursor() as cursor:
        # Get the last date in the dataset
        cursor.execute(f"SELECT MAX(last_seen) FROM weereg.{table}")
        max_timestamp = cursor.fetchone()[0]
        if max_timestamp is None:
            # No data yet
            return dict()
        # Use UTC for calculating the last date
        last_date = datetime.datetime.fromtimestamp(max_timestamp,
                                                    tz=datetime.timezone.utc).date()

        # Map installer_info to a CASE statement
        if info_type == 'installer_info':
            if table == 'census':
                # A census that did not share config_path says nothing about the installer.
                info_type_sql = ("CASE WHEN config_path IS NULL THEN NULL "
                                 "WHEN config_path LIKE '/etc/%%' THEN 'package' "
                                 "ELSE 'other' END")
            else:
                info_type_sql = ("CASE WHEN config_path LIKE '/etc/%%' THEN 'package' "
                                 "ELSE 'other' END")
        else:
            info_type_sql = info_type
        # In the census, a missing value means "not shared". Leave those out.
        where_clause = f"WHERE {info_type_sql} IS NOT NULL" if table == 'census' else ""

        interp_dict = {
            'info_type': info_type_sql,
            'stop_date': last_date,
            'batch_size': batch_size,
            'start_clause': f"WHERE last_seen >= {start_time}" if start_time else "",
            'table': table,
            'key': key,
            'where_clause': where_clause,
        }

        sql = """
        SELECT batch,
               CAST(UNIX_TIMESTAMP(DATE_ADD('%(stop_date)s', INTERVAL - %(batch_size)s * batch + 1 DAY)) AS UNSIGNED),
               %(info_type)s,
               COUNT(*)
        FROM weereg.%(table)s t
        INNER JOIN (
            SELECT %(key)s,
                   TRUNCATE((DATEDIFF('%(stop_date)s',
                                      FROM_UNIXTIME(last_seen)))/ %(batch_size)s, 0) as batch,
                   MAX(last_seen) as MaxSeen
            FROM weereg.%(table)s
            %(start_clause)s
            GROUP BY batch, %(key)s
        ) last_stns
        ON t.%(key)s = last_stns.%(key)s
        AND t.last_seen = last_stns.MaxSeen
        %(where_clause)s
        GROUP BY last_stns.batch, %(info_type)s
        ORDER BY %(info_type)s, last_stns.batch DESC;
        """ % interp_dict

        cursor.execute(sql)
        results = dict()
        for row in cursor.fetchall():
            # Deconstruct the row
            batch, stop, value, count = row
            # Some info_types can be None, which the JSON sorting algorithm doesn't like.
            # Replace with a N/A string
            if value is None:
                value = 'N/A'
            if value not in results:
                results[value] = [[], []]
            results[value][0].append(stop)
            results[value][1].append(count)
        return results


def get_churn(since):
    """Calculate station churn and survival rates.
    Args:
        since (int): Start time in unix epoch time.
    Returns:
        dict: A dictionary where the key is the cohort date (string), and the
            value is a list of two lists. The first list is the timestamps,
            the second the count of surviving stations at that time.
            { "YYYY-MM-01": [ [ts1, ts2, ...], [count1, count2, ...] ] }
    """
    db_conn = get_db()
    with db_conn.cursor() as cursor:
        sql = """
        WITH MonthlyActivity AS (
            SELECT DISTINCT 
                station_url, 
                DATE_FORMAT(FROM_UNIXTIME(last_seen), '%%Y-%%m-01') AS month_start,
                CAST(UNIX_TIMESTAMP(DATE_FORMAT(FROM_UNIXTIME(last_seen), '%%Y-%%m-01')) AS UNSIGNED) AS ts
            FROM stations
            WHERE last_seen >= %s
        )
        SELECT 
            c.month_start AS cohort,
            s.ts AS survival_ts,
            COUNT(*) AS surviving_count
        FROM MonthlyActivity c
        JOIN MonthlyActivity s ON c.station_url = s.station_url
        WHERE s.month_start >= c.month_start
        GROUP BY c.month_start, s.ts
        ORDER BY c.month_start, s.ts;
        """
        cursor.execute(sql, (since,))
        results = dict()
        for row in cursor.fetchall():
            cohort, ts, count = row
            if cohort not in results:
                results[cohort] = [[], []]
            results[cohort][0].append(ts)
            results[cohort][1].append(count)
        return results
