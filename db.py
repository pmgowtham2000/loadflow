import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "loadflow.db")
SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "schema.sql")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(reset=False):
    if reset and os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    fresh = not os.path.exists(DB_PATH)
    conn = get_db()
    if fresh:
        with open(SCHEMA_PATH) as f:
            conn.executescript(f.read())
        conn.commit()
    conn.close()
    return fresh
