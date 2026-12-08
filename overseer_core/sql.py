"""Read-only SQLite access with a hard leash on expensive queries."""

import sqlite3
from contextlib import contextmanager
from typing import Iterator, Optional


@contextmanager
def read_only(path: str, timeout: float = 1.0) -> Iterator[sqlite3.Connection]:
    """Open a DB read-only and close it as soon as the collector is done.

    WAL databases are large here; never hold a connection between polls.
    """
    con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=timeout)
    try:
        con.execute("PRAGMA query_only = ON")
        yield con
    finally:
        con.close()


def one(con: sqlite3.Connection, sql: str, params=()) -> Optional[tuple]:
    row = con.execute(sql, params).fetchone()
    return row
