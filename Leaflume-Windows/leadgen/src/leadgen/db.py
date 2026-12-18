import json
import sqlite3 as sql
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .config import Settings
from .models import Obj

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (id INTEGER PRIMARY KEY, kind TEXT,url TEXT, fetched INTEGER, stamp TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS business (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT, status TEXT, pc TEXT,district TEXT,town TEXT,county TEXT,address TEXT,inc TEXT,accounts TEXT,
 s1 TEXT,s2 TEXT,s3 TEXT,s4 TEXT,origin INTEGER,created INTEGER);
CREATE TABLE IF NOT EXISTS osm(id TEXT PRIMARY KEY,tags TEXT,lat REAL,lon REAL,website TEXT,phone TEXT,email TEXT, matched TEXT,confidence REAL);
-- The existing osm table is the shared map-contact store. IDs keep source namespaces distinct.
CREATE TABLE IF NOT EXISTS overture(id TEXT PRIMARY KEY,release TEXT,trade TEXT,category TEXT,state TEXT,listed INTEGER,credits TEXT,confidence REAL,issues TEXT);
CREATE INDEX IF NOT EXISTS osm_match ON osm(matched);
CREATE TABLE IF NOT EXISTS geo(pc TEXT PRIMARY KEY,lat REAL,lon REAL,county TEXT,region TEXT,district TEXT,stamp INTEGER,src TEXT);
CREATE INDEX IF NOT EXISTS geo_region ON geo(region);
CREATE INDEX IF NOT EXISTS geo_lat ON geo(lat,lon);
CREATE TABLE IF NOT EXISTS findings(id TEXT PRIMARY KEY,payload TEXT,expires INTEGER,stamp INTEGER);
CREATE TABLE IF NOT EXISTS directory(
 id TEXT PRIMARY KEY, listing TEXT UNIQUE NOT NULL, phones TEXT NOT NULL, emails TEXT NOT NULL,
 evidence TEXT NOT NULL, checked_on TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS website_reviews(
 id TEXT PRIMARY KEY, identity_key TEXT NOT NULL,decision TEXT NOT NULL,identity_match TEXT NOT NULL,
 evidence_url TEXT NOT NULL,checked_on TEXT NOT NULL,note TEXT NOT NULL);
-- Isolated from business, directory and all qualification queries until an explicit review.
CREATE TABLE IF NOT EXISTS website_links(
 id TEXT PRIMARY KEY, state TEXT NOT NULL, found_on TEXT NOT NULL, last_seen TEXT NOT NULL,
 sources TEXT NOT NULL, revision INTEGER NOT NULL, reason TEXT NOT NULL, lead_id TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS deferred_order ON website_links(state,found_on);
CREATE TABLE IF NOT EXISTS website_link_reviews(
 queue_id TEXT, revision INTEGER, reviewed TEXT NOT NULL, outcome TEXT NOT NULL,
 evidence TEXT NOT NULL, PRIMARY KEY(queue_id,revision));
CREATE TRIGGER IF NOT EXISTS forget_link_reviews AFTER DELETE ON website_links
BEGIN DELETE FROM website_link_reviews WHERE queue_id=OLD.id; END;
CREATE TABLE IF NOT EXISTS website_link_evidence(
 queue_id TEXT NOT NULL, fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
 PRIMARY KEY(queue_id,fingerprint));
CREATE TRIGGER IF NOT EXISTS forget_link_evidence AFTER DELETE ON website_links
BEGIN DELETE FROM website_link_evidence WHERE queue_id=OLD.id; END;
CREATE TABLE IF NOT EXISTS workforce(id TEXT PRIMARY KEY, employees INTEGER,as_of TEXT,basis TEXT,src TEXT,stamp INTEGER);
CREATE TABLE IF NOT EXISTS scores(id TEXT PRIMARY KEY,trade TEXT,confidence REAL,score INTEGER,stamp INTEGER);
CREATE INDEX IF NOT EXISTS score_ix ON scores(score DESC,id);
CREATE TABLE IF NOT EXISTS cache(ns TEXT,k TEXT,payload TEXT,expires INTEGER, PRIMARY KEY(ns,k));
CREATE TABLE IF NOT EXISTS quota(name TEXT,stamp REAL);
CREATE INDEX IF NOT EXISTS qix ON quota(name,stamp);
CREATE TABLE IF NOT EXISTS paused(name TEXT PRIMARY KEY,until REAL);
CREATE TABLE IF NOT EXISTS jobs(k TEXT PRIMARY KEY,pos INTEGER,done INTEGER,stamp INTEGER);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY,v TEXT);
CREATE TABLE IF NOT EXISTS review_lines(token TEXT, id TEXT, name TEXT, aliases TEXT, mail INTEGER, PRIMARY KEY(token,id));
CREATE INDEX IF NOT EXISTS line_ids ON review_lines(id);
CREATE TABLE IF NOT EXISTS contact_events(
 seq INTEGER PRIMARY KEY, id TEXT NOT NULL,name TEXT NOT NULL,stage TEXT NOT NULL,channel TEXT NOT NULL,
 note TEXT NOT NULL,stamp INTEGER NOT NULL,due TEXT NOT NULL,token TEXT NOT NULL,action_key TEXT UNIQUE);
CREATE INDEX IF NOT EXISTS contact_id ON contact_events(id,seq);
CREATE INDEX IF NOT EXISTS contacted_line ON contact_events(token);
CREATE TABLE IF NOT EXISTS current_actions(
 id TEXT,channel TEXT,name TEXT,token TEXT,action_key TEXT,PRIMARY KEY(id,channel));
CREATE TABLE IF NOT EXISTS marks(id TEXT PRIMARY KEY, stage TEXT, channel TEXT,note TEXT, stamp INTEGER);
CREATE TABLE IF NOT EXISTS suppress(token TEXT PRIMARY KEY,stamp INTEGER);
CREATE TRIGGER IF NOT EXISTS never_delete BEFORE DELETE ON suppress BEGIN SELECT RAISE(ABORT,'permanent');END;
CREATE TRIGGER IF NOT EXISTS never_update BEFORE UPDATE ON suppress BEGIN SELECT RAISE(ABORT,'permanent');END;
-- Operator policy survives expiry, reimport and ordinary retention purges.
CREATE TABLE IF NOT EXISTS listed_numbers(token TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS call_restrictions(id TEXT PRIMARY KEY,owner TEXT NOT NULL,inactive INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS do_not_interact(id TEXT PRIMARY KEY,name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS clean_identity(id TEXT PRIMARY KEY,original TEXT,clean TEXT);
CREATE TABLE IF NOT EXISTS workbook_reviews(id TEXT PRIMARY KEY,decision TEXT);
CREATE TABLE IF NOT EXISTS pending_checks(token TEXT PRIMARY KEY,reason TEXT);
CREATE TABLE IF NOT EXISTS managed_lists(master TEXT PRIMARY KEY,info TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS discard_restricted_map_insert AFTER INSERT ON osm
WHEN NEW.phone<>'' AND EXISTS (SELECT 1 FROM call_restrictions WHERE id IN (NEW.id,NEW.matched))
BEGIN UPDATE osm SET phone='' WHERE id=NEW.id; END;
CREATE TRIGGER IF NOT EXISTS discard_restricted_map_update AFTER UPDATE OF phone,matched ON osm
WHEN NEW.phone<>'' AND EXISTS (SELECT 1 FROM call_restrictions WHERE id IN (NEW.id,NEW.matched))
BEGIN UPDATE osm SET phone='' WHERE id=NEW.id; END;
CREATE TRIGGER IF NOT EXISTS discard_restricted_findings_insert AFTER INSERT ON findings
WHEN EXISTS (SELECT 1 FROM call_restrictions WHERE id=NEW.id)
 AND (json_type(NEW.payload,'$.phones') IS NOT NULL OR json_type(NEW.payload,'$.published.phones') IS NOT NULL)
BEGIN UPDATE findings SET payload=json_remove(payload,'$.phones','$.published.phones') WHERE id=NEW.id; END;
CREATE TRIGGER IF NOT EXISTS discard_restricted_findings_update AFTER UPDATE OF payload ON findings
WHEN EXISTS (SELECT 1 FROM call_restrictions WHERE id=NEW.id)
 AND (json_type(NEW.payload,'$.phones') IS NOT NULL OR json_type(NEW.payload,'$.published.phones') IS NOT NULL)
BEGIN UPDATE findings SET payload=json_remove(payload,'$.phones','$.published.phones') WHERE id=NEW.id; END;
CREATE TABLE IF NOT EXISTS screened(token TEXT PRIMARY KEY,screened TEXT,clear INTEGER,src TEXT,stamp INTEGER);
CREATE TABLE IF NOT EXISTS officers(id TEXT PRIMARY KEY,items TEXT,stamp INTEGER,src TEXT);
CREATE TABLE IF NOT EXISTS purge_log(stamp INTEGER,days INTEGER,count INTEGER);
CREATE TABLE IF NOT EXISTS seen(job TEXT,id TEXT,PRIMARY KEY(job,id)) WITHOUT ROWID;
"""


def connect(s: Settings, readonly: bool = False) -> sql.Connection:
    path = s.database
    if readonly and path.exists():
        db = sql.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30, isolation_level=None)
        db.row_factory = sql.Row
        return db
    if not readonly:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sql.connect(":memory:" if readonly else path, timeout=30, isolation_level=None)
    db.row_factory = sql.Row
    db.executescript(
        "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA cache_size=-131072; PRAGMA temp_store=FILE;"
        + SCHEMA
    )
    if not readonly and not meta(db, "restricted_phones_removed_v1"):
        from .restrictions import erase_contacts

        with tx(db):
            ids = {r[0] for r in db.execute("SELECT id FROM call_restrictions")}
            if ids:
                erase_contacts(db, ids)
            putmeta(db, "restricted_phones_removed_v1", "yes")
    if not readonly and not meta(db, "history_migrated"):
        from .history import migrate_marks

        with tx(db):
            migrate_marks(db)
            putmeta(db, "history_migrated", "1")
    return db


@contextmanager
def tx(db: sql.Connection) -> Iterator[None]:
    if db.in_transaction:
        db.execute("SAVEPOINT lead_batch")
        try:
            yield
        except BaseException:
            db.execute("ROLLBACK TO lead_batch")
            raise
        finally:
            db.execute("RELEASE lead_batch")
        return
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.rollback()
        raise
    else:
        db.commit()


def one(db: sql.Connection, q: str, *a: object) -> Obj:
    r = db.execute(q, a).fetchone()
    return dict(r) if r else {}


def meta(db: sql.Connection, k: str) -> str:
    return str(one(db, "SELECT v FROM meta WHERE k=?", k).get("v", ""))


def putmeta(db: sql.Connection, k: str, v: str) -> None:
    db.execute("REPLACE INTO meta VALUES (?,?)", (k, v))


def now() -> int:
    return int(time.time())


def source(db: sql.Connection, kind: str, url: str, stamp: str) -> int:
    db.execute(
        "INSERT OR IGNORE INTO sources(kind,url,fetched,stamp) VALUES(?,?,?,?)",
        (kind, url, now(), stamp),
    )
    return int(one(db, "SELECT id FROM sources WHERE stamp=?", stamp)["id"])


def log(s: Settings, kind: str, **kw: object) -> None:
    p = s.database.with_suffix(".log")
    with p.open("a", encoding="utf8") as f:
        f.write(json.dumps({"time": now(), "event": kind, **kw}) + "\n")


def indexed(db: sql.Connection) -> bool:
    return bool(meta(db, "indexed"))


def indexes(db: sql.Connection) -> None:
    if indexed(db):
        return
    for name in ("s1", "s2", "s3", "s4", "pc", "district", "town", "county", "status", "inc", "created"):
        extra = " WHERE " + name + "<>''" if name in ("s2", "s3", "s4") else ""
        db.execute(f"CREATE INDEX IF NOT EXISTS ix_{name} ON business({name})" + extra)
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS names USING fts5(name,content='business',content_rowid='rowid')"
    )
    with tx(db):
        db.execute("INSERT INTO names(names) VALUES('rebuild')")
        for action, event, stmt in [
            ("ai", "INSERT", "INSERT INTO names(rowid,name) VALUES(new.rowid,new.name);"),
            ("ad", "DELETE", "INSERT INTO names(names,rowid,name) VALUES('delete',old.rowid,old.name);"),
            (
                "au",
                "UPDATE OF name",
                "INSERT INTO names(names,rowid,name) VALUES('delete',old.rowid,old.name);INSERT INTO names(rowid,name) VALUES(new.rowid,new.name);",
            ),
        ]:
            db.execute(
                f"CREATE TRIGGER IF NOT EXISTS business_{action} AFTER {event} ON business BEGIN {stmt} END"
            )
        putmeta(db, "indexed", "yes")
    db.execute("PRAGMA optimize")


FIELDS = "name kind status pc district town county address inc accounts s1 s2 s3 s4".split()
UPSERT = (
    "INSERT INTO business VALUES("
    + ",".join(["?"] * 17)
    + ") ON CONFLICT(id) DO UPDATE SET "
    + ",".join(k + "=excluded." + k for k in [*FIELDS, "origin"])
    + " WHERE "
    + " OR ".join("business." + k + " IS NOT excluded." + k for k in FIELDS)
)


def fileid(p: Path) -> str:
    import hashlib

    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
