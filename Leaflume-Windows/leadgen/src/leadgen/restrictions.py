"""Business-level decisions from confirmed listings, separate from temporary screening statuses."""

import csv
import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .cache import digest
from .enrich.contacts import phone, safe_text
from .models import Obj
from .output import cell


def no_calls(db: sqlite3.Connection, b: Obj) -> bool:
    """Keep every line off a restricted firm's record, including new and alternate lines."""
    for ident in (b["id"], *b.get("aliases", [])):
        if db.execute("SELECT 1 FROM call_restrictions WHERE id=?", (ident,)).fetchone():
            return True
    return any(
        db.execute("SELECT 1 FROM listed_numbers WHERE token=?", (digest(p),)).fetchone()
        for raw in b.get("phones", [])
        if (p := phone(raw))
    )


@dataclass(frozen=True)
class ReviewedBusiness:
    identifier: str
    aliases: tuple[str, ...]
    name: str
    numbers: frozenset[str]
    email_ok: bool


@dataclass
class Scope:
    """Only companies that pass the current evidence and review checks can be retired."""

    numbers: set[str] = field(default_factory=set)
    reviewed: list[ReviewedBusiness] = field(default_factory=list)
    unlinked: int = 0
    excluded: int = 0
    email_only: int = 0

    def capture(self, b: Obj, row: Obj) -> None:
        numbers = frozenset(p for raw in b["phones"] if (p := phone(raw)))
        if numbers:
            self.numbers.update(numbers)
            self.reviewed.append(
                ReviewedBusiness(b["id"], tuple(b["aliases"]), row["name"], numbers, row["email_ok"])
            )

    def remember_lines(self, db: sqlite3.Connection) -> None:
        # Never rely on a current sales review to accept a screening correction.
        db.executemany(
            """INSERT OR REPLACE INTO review_lines VALUES(?,?,?,?,?)""",
            (
                (digest(p), r.identifier, r.name, json.dumps(r.aliases), int(r.email_ok))
                for r in self.reviewed
                for p in r.numbers
            ),
        )

    def restore(self, db: sqlite3.Connection, p: str) -> bool:
        # Association only. This does not create a fresh review or release a contact.
        rows = db.execute(
            """SELECT l.* FROM review_lines l WHERE l.token=? AND
                NOT EXISTS(SELECT 1 FROM call_restrictions c WHERE c.id=l.id)""",
            (digest(p),),
        ).fetchall()
        for r in rows:
            self.reviewed.append(
                ReviewedBusiness(
                    r["id"], tuple(json.loads(r["aliases"])), r["name"], frozenset([p]), bool(r["mail"])
                )
            )
        return bool(rows)

    def apply(self, db: sqlite3.Connection) -> None:
        """Run inside the screening transaction so a failed CSV cannot leave partial exclusions."""
        from .compliance import remember

        erase: set[str] = set()
        known = {r[0] for r in db.execute("SELECT token FROM listed_numbers")}
        for item in self.reviewed:
            if not any(digest(p) in known for p in item.numbers):
                continue
            if db.execute("SELECT 1 FROM call_restrictions WHERE id=?", (item.identifier,)).fetchone():
                # Temporary loss of email evidence must never promote an email-only decision to a full stop.
                continue
            inactive = not item.email_ok
            ids = (item.identifier, *item.aliases)
            db.executemany(
                "INSERT OR IGNORE INTO call_restrictions(id,owner,inactive) VALUES(?,?,?)",
                [(ident, item.identifier, int(inactive)) for ident in ids],
            )
            erase.update(ids)
            if not inactive:
                self.email_only += 1
                continue
            remember(db, {"id": item.identifier, "aliases": item.aliases})
            # Store the display name only in the list. Identity matching always uses stable IDs.
            name = re.sub(r"(?<![0-9])[0-9]{9,}(?![0-9])", "[withheld]", safe_text(item.name))
            db.execute(
                "INSERT OR IGNORE INTO do_not_interact(id,name) VALUES(?,?)", (item.identifier, name)
            )
            self.excluded += 1
        if erase:
            erase_contacts(db, erase)


def erase_contacts(db: sqlite3.Connection, ids: set[str]) -> None:
    """Erase active phone stores, preserving existing decisions with one-way identity checks."""
    from .engine import assemble
    from .site_review import Clues, signature
    from .website_links import redact

    redact(db)

    # Build the fingerprints before removal. Never move a stale decision onto a changed record.
    clues = Clues(db)
    for ident in ids:
        row = db.execute(
            """SELECT b.*,o.phone AS op,o.email AS oe,o.website AS ow,o.tags,
                 f.payload,f.expires,s.fetched,NULL AS stage,NULL AS employees,v.identity_key,
                 d.evidence AS directory_evidence,d.phones AS directory_phones,d.emails AS directory_emails
                 FROM business b JOIN sources s ON b.origin=s.id
                 JOIN website_reviews v ON v.id=b.id
                 LEFT JOIN directory d ON d.id=b.id
                 LEFT JOIN osm o ON o.id=b.id LEFT JOIN findings f ON f.id=b.id
                 JOIN call_restrictions cr ON cr.id=b.id
                 WHERE b.id=? AND cr.inactive=0 AND cr.owner=b.id""",
            (ident,),
        ).fetchone()
        if row:
            b = assemble(db, row, True)
            clues.inspect(b)
            if b["phones"] and signature(b) == b["identity_key"]:
                b["phones"] = []
                clues.inspect(b)
                db.execute(
                    "INSERT OR REPLACE INTO clean_identity VALUES(?,?,?)",
                    (ident, b["identity_key"], signature(b)),
                )
    for ident in ids:
        db.execute("UPDATE osm SET phone='' WHERE id=? OR matched=?", (ident, ident))
        db.execute("UPDATE directory SET phones='[]' WHERE id=?", (ident,))
        db.execute(
            """UPDATE findings SET payload=json_remove(payload,'$.phones','$.published.phones')
                      WHERE id=?""",
            (ident,),
        )


def write_exclusions(db: sqlite3.Connection, path: Path) -> int:
    count = 0
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["business_name"])
        for (name,) in db.execute("SELECT name FROM do_not_interact ORDER BY name COLLATE NOCASE,id"):
            writer.writerow([cell(name)])
            count += 1
    return count
