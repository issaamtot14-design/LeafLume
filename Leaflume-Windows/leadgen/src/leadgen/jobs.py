import sqlite3

from .db import now, one


def progress(db: sqlite3.Connection, k: str) -> tuple[int, bool]:
    r = one(db, "SELECT pos,done FROM jobs WHERE k=?", k)
    return int(r.get("pos", 0)), bool(r.get("done", False))


def checkpoint(db: sqlite3.Connection, k: str, pos: int, done: bool = False) -> None:
    db.execute("REPLACE INTO jobs VALUES(?,?,?,?)", (k, pos, int(done), now()))
