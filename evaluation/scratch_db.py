"""An empty database for tests and scoring. It wipes, so it refuses any name but the one given."""

from psycopg.conninfo import conninfo_to_dict

from invoice_intake.store import Connection, connect, create_database


def open_empty(url: str, only_name: str) -> Connection:
    name = conninfo_to_dict(url).get("dbname")
    if name != only_name:
        raise ValueError(f"This wipes the database, so it only accepts {only_name}, not {name}.")
    create_database(url)
    conn = connect(url)
    with conn.transaction():
        conn.execute("DROP SCHEMA IF EXISTS assistant CASCADE")
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    return conn
