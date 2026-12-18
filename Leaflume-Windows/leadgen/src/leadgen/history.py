"""Phone and email queues, appointment dates and contact events. Never store a contact value in history."""

import csv
import json
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

from .cache import digest
from .config import Issue
from .db import meta, now, one, putmeta
from .enrich.contacts import phone, safe_text
from .evidence import BARE
from .models import Obj
from .net import Net
from .output import cell

HISTORY = ("queue", "contact_count", "last_contact_utc", "last_outcome", "follow_up", "contact_history")
REPORTS = ("Contact-History.csv", "Contact-updates.csv", "Shared-contacts.csv")
ACTIONS = ("id", "business", "channel", "outcome", "follow_up", "note", "action_key")
STAGES = {
    "contacted",
    "no_answer",
    "voicemail",
    "sent",
    "replied",
    "interested",
    "callback",
    "won",
    "lost",
    "wrong_number",
    "bounced",
}
CLOSED = {"won", "lost", "wrong_number", "bounced"}


def label(note: str) -> str:
    return BARE.sub("[removed]", safe_text(note))[:300]


def key(channel: str, value: str) -> str:
    if not value:
        return ""
    return digest(phone(value)) if channel == "phone" else digest("email:" + value.strip().casefold())


def migrate_marks(db: sqlite3.Connection) -> None:
    # Older installations retained only the most recent event. Never invent earlier activity.
    for r in db.execute("""SELECT m.*,b.name FROM marks m LEFT JOIN business b ON m.id=b.id
          WHERE NOT EXISTS (SELECT 1 FROM contact_events e WHERE e.id=m.id)"""):
        db.execute(
            "INSERT INTO contact_events VALUES(NULL,?,?,?,?,?,?,?,?,?)",
            (
                r["id"],
                label(r["name"] or ""),
                r["stage"],
                r["channel"],
                label(r["note"] or ""),
                r["stamp"],
                "",
                "",
                "legacy:" + r["id"],
            ),
        )


def upgrade_lines(n: Net) -> None:
    """Recover only previously proven numbers from v1.12, without refreshing review dates."""
    from .compliance import channels
    from .engine import assemble
    from .evidence import links
    from .restrictions import Scope

    db = n.db
    if meta(db, "line_index_v1"):
        return
    scope = Scope()
    for raw in db.execute("""SELECT b.*,o.phone AS op,o.email AS oe,o.website AS ow,o.tags,
                 f.payload,f.expires,s.fetched,NULL AS stage,NULL AS employees,v.decision
                 FROM business b JOIN sources s ON b.origin=s.id
                 JOIN workbook_reviews v ON v.id=b.id
                 LEFT JOIN osm o ON o.id=b.id LEFT JOIN findings f ON f.id=b.id
                 WHERE NOT EXISTS(SELECT 1 FROM call_restrictions c WHERE c.id=b.id)"""):
        item = json.loads(raw["decision"])
        if not item.get("phone_proof") or item.get("review_decision") != "Confirmed":
            continue
        b = assemble(db, raw, True)
        candidates = b["phones"] + b.get("historical", {}).get("phones", [])
        # A code binds the ID, URL, number and check date. Age limits still govern every export.
        associated = links(b | {"phones": candidates}, item, n.s.ttl["negative"], history_only=True)
        if associated:
            current = channels(db, b, n.s, [])
            scope.capture(
                b | {"phones": list(associated)}, {"name": item["name"], "email_ok": current["email_ok"]}
            )
    scope.remember_lines(db)
    # A v1.12 mark only recorded the channel. Conservatively reserve the line when exactly one was proven.
    db.execute("""UPDATE contact_events SET token=(SELECT min(token) FROM review_lines l WHERE l.id=contact_events.id)
                 WHERE channel='phone' AND token='' AND action_key LIKE 'legacy:%'
                 AND (SELECT count(*) FROM review_lines l WHERE l.id=contact_events.id)=1""")
    putmeta(db, "line_index_v1", "yes")


def log_event(
    db: sqlite3.Connection,
    ident: str,
    name: str,
    channel: str,
    outcome: str,
    due: str,
    note: str,
    token: str,
    action: str,
) -> bool:
    if channel not in {"phone", "email", "post"} or outcome not in STAGES:
        raise Issue("invalid contact entry", "use a supported outcome and channel")
    if (outcome in {"voicemail", "no_answer", "wrong_number", "callback"} and channel != "phone") or (
        outcome in {"bounced", "sent"} and channel != "email"
    ):
        raise Issue("outcome does not match channel")
    if due:
        try:
            if date.fromisoformat(due).isoformat() != due:
                raise ValueError
        except ValueError as exc:
            raise Issue("invalid follow-up date", "use YYYY-MM-DD") from exc
        if outcome in CLOSED:
            raise Issue("closed outcome cannot have a follow-up")
    if outcome == "callback" and not due:
        raise Issue("callback needs a follow-up date")
    if len(note) > 300 or label(note) != note or "@" in note or "://" in note:
        raise Issue("invalid note", "use up to 300 characters without contact values or links")
    stamp = now()
    db.execute(
        "INSERT INTO contact_events VALUES(NULL,?,?,?,?,?,?,?,?,?)",
        (ident, label(name), outcome, channel, note, stamp, due, token, action),
    )
    db.execute("REPLACE INTO marks VALUES(?,?,?,?,?)", (ident, outcome, channel, note, stamp))
    return True


def record(
    db: sqlite3.Connection, ident: str, channel: str, outcome: str, due: str, note: str, action: str = ""
) -> bool:
    """A copy of an already processed template must never create a second event."""
    if action:
        prior = one(db, "SELECT * FROM contact_events WHERE action_key=?", action)
        if prior:
            if (ident, channel, outcome, due, note) == tuple(
                prior[k] for k in ("id", "channel", "stage", "due", "note")
            ):
                return False
            raise Issue(
                "previously recorded contact has changed", "use the current template for another attempt"
            )
    active = one(db, "SELECT * FROM current_actions WHERE id=? AND channel=?", ident, channel)
    if action and active.get("action_key") != action:
        raise Issue(
            "unrecognised or stale contact row", "use the latest Contact-updates.csv for this ID"
        )
    if (
        not active
        and not action
        and outcome in {"replied", "won", "lost", "interested", "callback", "wrong_number", "bounced"}
    ):
        active = one(
            db,
            "SELECT * FROM contact_events WHERE id=? AND channel=? ORDER BY seq DESC LIMIT 1",
            ident,
            channel,
        )
        if active:
            active["action_key"] = uuid4().hex
    if not active:
        raise Issue(
            "no matching verified contact",
            "refresh the lists and use the current business ID and channel",
        )
    return log_event(
        db, ident, active["name"], channel, outcome, due, note, active["token"], active["action_key"]
    )


def import_contacts(db: sqlite3.Connection, path: Path) -> int:
    saved = 0
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rd = csv.DictReader(stream, strict=True)
        if rd.fieldnames != list(ACTIONS):
            raise Issue("invalid contact columns", "use a copy of Contact-updates.csv")
        for pos, r in enumerate(rd, 2):
            if None in r or None in r.values():
                raise Issue(f"invalid contact row {pos}")
            ident, _, ch, stage, due, note, action = [r[k].strip() for k in ACTIONS]
            if not (stage or due or note):
                continue
            if not ident or not stage or not action:
                raise Issue(f"missing ID, outcome or action at row {pos}")
            saved += int(
                record(db, ident, ch.lower(), stage.lower().replace(" ", "_"), due, note, action)
            )
    return saved


def stamp_text(t: int) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def previous(db: sqlite3.Connection, r: Obj) -> list[Obj]:
    ids = [r["id"], *r.get("aliases", [])]
    return [
        dict(v)
        for v in db.execute(
            "SELECT * FROM contact_events WHERE id IN (" + ",".join("?" for _ in ids) + ") ORDER BY seq",
            ids,
        )
    ]


def summary(r: Obj, events: list[Obj]) -> None:
    last = events[-1] if events else {}
    timeline = " | ".join(
        stamp_text(e["stamp"]) + " " + e["channel"] + " " + e["stage"] for e in events[-5:]
    )
    r.update(
        queue="Follow-up due" if events else "New",
        contact_count=len(events),
        last_contact_utc=stamp_text(last["stamp"]) if events else "",
        last_outcome=last.get("stage", ""),
        follow_up=last.get("due", ""),
        contact_history=timeline,
    )


def write_log(db: sqlite3.Connection, path: Path) -> None:
    with path.open("x", encoding="utf-8-sig", newline="") as out:
        w = csv.writer(out)
        w.writerow(["id", "business", "recorded_utc", "channel", "outcome", "follow_up", "note"])
        for e in db.execute("SELECT * FROM contact_events ORDER BY seq DESC"):
            w.writerow(
                [
                    cell(e["id"]),
                    cell(e["name"]),
                    stamp_text(e["stamp"]),
                    e["channel"],
                    e["stage"],
                    e["due"],
                    cell(label(e["note"])),
                ]
            )


def prepare(db: sqlite3.Connection, folder: Path | None = None, channel: str = "") -> Obj:
    """Apply contact history and reserve each usable destination once, in score order."""
    import contextlib

    used = {
        v[0]: v[1]
        for v in db.execute("SELECT token,id FROM contact_events WHERE token<>'' ORDER BY seq")
    }
    reserved: set[str] = set()
    shared = parked = followups = 0
    db.execute("CREATE TEMP TABLE IF NOT EXISTS queue_edits(id TEXT PRIMARY KEY, payload TEXT)")
    db.execute("DELETE FROM queue_edits")
    skipped: list[tuple[str]] = []
    today = date.today().isoformat()
    with contextlib.ExitStack() as stack:
        if folder:
            write_log(db, folder / REPORTS[0])
            update = csv.writer(
                stack.enter_context((folder / REPORTS[1]).open("x", encoding="utf-8-sig", newline=""))
            )
            update.writerow(ACTIONS)
            collisions = csv.writer(
                stack.enter_context((folder / REPORTS[2]).open("x", encoding="utf-8-sig", newline=""))
            )
            collisions.writerow(["id", "business", "reason", "route"])
            db.execute("DELETE FROM current_actions")
        for ident, payload in db.execute(
            "SELECT id,payload FROM output_rows ORDER BY score DESC,team_order,id"
        ):
            r = json.loads(payload)
            events = previous(db, r)
            last = events[-1] if events else {}
            if last and (not last["due"] or last["due"] > today or last["stage"] in CLOSED):
                parked += 1
                skipped.append((ident,))
                continue
            if r.get("list") == "Phone research":
                available = [
                    p
                    for p in r["pending_numbers"]
                    if (key("phone", p) not in used and not last)
                    or (last and last["channel"] == "phone" and last["token"] == key("phone", p))
                ]
                if not available:
                    if last:
                        parked += 1
                    else:
                        shared += 1
                        if folder:
                            collisions.writerow(
                                [
                                    cell(ident),
                                    cell(r["name"]),
                                    "Previously contacted destination",
                                    "Held",
                                ]
                            )
                    skipped.append((ident,))
                elif available != r["pending_numbers"]:
                    refs = [r["phone_source"], *r["other_phone_sources"].split(" | ")]
                    mapping = dict(zip(r["pending_numbers"], refs, strict=False))
                    r.update(
                        phone=available[0],
                        other_phones="|".join(available[1:]),
                        pending_numbers=available,
                        phone_source=mapping[available[0]],
                        other_phone_sources=" | ".join(mapping[p] for p in available[1:]),
                    )
                    db.execute(
                        "INSERT INTO queue_edits VALUES(?,?)", (ident, json.dumps(r, ensure_ascii=False))
                    )
                continue

            def allowed(dest: str, history: Obj = last, owner: str = ident) -> bool:
                if not dest or dest in reserved:
                    return False
                if history and history["token"] and dest != history["token"]:
                    return False
                return dest not in used or bool(history and used[dest] in (owner, history["id"]))

            options = r.get("verified_lines", {}) if r["call_ok"] else {}
            if r["call_ok"] and not options:
                options = {r["phone"]: r.get("phone_source", "")}
            line = next((p for p in options if allowed(key("phone", p))), "")
            email = r["email"] if r["email_ok"] and allowed(key("email", r["email"])) else ""
            if last and last["channel"] != "phone":
                line = ""
            if last and last["channel"] != "email":
                email = ""
            if channel == "phone" and not line:
                email = ""
            if channel == "email" and not email:
                line = ""
            if (r["call_ok"] and line != r["phone"] and not last) or (
                r["email_ok"] and not email and not last
            ):
                shared += 1
                if folder:
                    collisions.writerow(
                        [
                            cell(ident),
                            cell(r["name"]),
                            "Shared or previously contacted destination",
                            "Phone" if line else "Email only" if email else "Held",
                        ]
                    )
            if not (line or email):
                skipped.append((ident,))
                if last:
                    parked += 1
                continue
            if last:
                followups += 1
            summary(r, events)
            r.update(
                phone=line,
                email=email,
                call_ok=bool(line),
                email_ok=bool(email),
                phone_source=options.get(line, ""),
                phone_match="Confirmed" if line else "",
                channels="|".join(k for k, v in (("email", email), ("phone", line)) if v),
            )
            if not email:
                r["email_kind"] = ""
            db.execute("INSERT INTO queue_edits VALUES(?,?)", (ident, json.dumps(r, ensure_ascii=False)))
            ticket = digest(
                json.dumps([ident, last.get("seq", 0), key("phone", line), key("email", email)])
            )
            for typ, value in (("phone", line), ("email", email)):
                if not value:
                    continue
                token = key(typ, value)
                reserved.add(token)
                if folder:
                    db.execute(
                        "INSERT INTO current_actions VALUES(?,?,?,?,?)",
                        (ident, typ, r["name"], token, ticket),
                    )
            if folder:
                update.writerow(
                    [cell(ident), cell(r["name"]), "phone" if line else "email", "", "", "", ticket]
                )
    db.executemany("DELETE FROM output_rows WHERE id=?", skipped)
    db.execute("UPDATE output_rows SET payload=e.payload FROM queue_edits e WHERE e.id=output_rows.id")
    db.execute("DROP TABLE queue_edits")
    return dict(shared_contacts=shared, parked=parked, followups_due=followups, removed=len(skipped))
