import hashlib
import json
import sqlite3

from .db import now
from .models import Metrics, Obj


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Cache:
    def __init__(self, db: sqlite3.Connection, m: Metrics):
        self.db, self.m = db, m

    def get(self, ns: str, key: str) -> Obj | None:
        r = self.db.execute(
            "SELECT payload FROM cache WHERE ns=? AND k=? AND expires>?", (ns, digest(key), now())
        ).fetchone()
        if r:
            self.m.hits += 1
            return dict(json.loads(r[0]))
        self.m.misses += 1
        return None

    def put(self, ns: str, key: str, value: Obj, days: int) -> Obj:
        self.db.execute(
            "REPLACE INTO cache VALUES(?,?,?,?)",
            (ns, digest(key), json.dumps(value), now() + days * 86400),
        )
        return value
