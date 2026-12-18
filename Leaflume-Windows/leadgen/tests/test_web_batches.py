"""Offline tests of resuming, import atomicity and prevention of stale decisions."""

import asyncio
import csv
import json
import sys
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from test_ranked import prepare, result

from leadgen import cli
from leadgen import site_review as web
from leadgen.admin import block
from leadgen.config import Issue, settings
from leadgen.db import connect
from leadgen.engine import Query, run
from leadgen.models import Metrics
from leadgen.net import Net
from leadgen.web_batches import Row, run_batches


@pytest.fixture
def net(tmp_path: Path) -> Iterator[Net]:
    prepare(tmp_path, 7)
    conf = settings()
    db = connect(conf)
    db.execute("DELETE FROM website_reviews")
    n = Net(db, conf, Metrics())
    yield n
    asyncio.run(n.client.aclose())
    db.close()


def fill(r: Row, decision: str = "no_site_found") -> None:
    r.update(
        decision=decision,
        identity_match="name_postcode",
        evidence_url="https://demo.test/sample",
        checked_on=web.today().isoformat(),
        name_location_checked="yes",
        trading_names_checked="yes",
        clues_resolved="yes",
        review_note=f"Fictional example checked in the sample listing for {r['name']}.",
    )


def write(p: Path, rows: list[Row]) -> None:
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=web.FIELDS)
        w.writeheader()
        w.writerows(rows)


def test_resume(net: Net, tmp_path: Path) -> None:
    folder = tmp_path / "batch"
    s = run_batches(net, folder, trade="roofing", town="Leeds", size=3)
    assert s["candidates"] == s["folder_total"] == s["remaining"] == 7
    assert s["batches"] == 3 and s["next_rows"] == [2, 3, 4]
    first = folder / s["next_file"]
    files = sorted(folder.glob("*.csv"))
    assert [len(result(f)) for f in files] == [3, 3, 1]
    assert all("+44113" not in f.read_text() and "office@" not in f.read_text() for f in files)
    rows = result(first)
    fill(rows[0])
    fill(rows[2], "uncertain")
    write(first, rows[::-1])
    data = first.read_bytes()
    preview = run_batches(net, folder)
    assert preview["ready"] == 2 and preview["saved"] == 0 and preview["next_rows"] == [3]
    assert preview["remaining"] == 7
    saved = run_batches(net, folder, apply=True)
    assert saved["applied"] == saved["saved"] == 2 and saved["remaining"] == 5
    assert saved["decisions"] == {"found": 0, "uncertain": 1, "no_site_found": 1}
    assert first.read_bytes() == data
    assert run_batches(net, folder, apply=True)["applied"] == 0
    assert asyncio.run(run(net, Query(qualified=True, trade="roofing")))[1] == 1
    # Another review route saves a decision under the same stable ID.
    transfer = tmp_path / "review.csv"
    fill(rows[1], "found")
    write(transfer, [rows[1]])
    web.ingest(net, transfer)
    progress = run_batches(net, folder)
    assert progress["saved"] == 3 and progress["next_file"] == files[1].name
    assert progress["next_rows"] == [2, 3, 4]
    for file in files[1:]:
        batch = result(file)
        for r in batch:
            fill(r)
        write(file, batch)
    end = run_batches(net, folder, apply=True)
    assert end["applied"] == 4 and end["saved"] == 7 and end["remaining"] == 0
    assert end["next_file"] == "" and end["next_rows"] == []
    assert run_batches(net, tmp_path / "clean")["batches"] == 0
    assert asyncio.run(run(net, Query(qualified=True, trade="roofing")))[1] == 5
    net.db.execute("DELETE FROM screened")
    email, count = asyncio.run(run(net, Query(qualified=True, trade="roofing")))
    assert count == 3
    assert all(r["email_ok"] and r["email"] and not r["call_ok"] and not r["phone"] for r in email)
    assert asyncio.run(run(net, Query(qualified=True, trade="roofing", channel="phone")))[1] == 0


def test_rollback(net: Net, tmp_path: Path) -> None:
    folder = tmp_path / "batch"
    run_batches(net, folder, size=2)
    for p in sorted(folder.glob("*.csv")):
        rows = result(p)
        fill(rows[0])
        if p.name.endswith("0004.csv"):
            rows[0]["clues_resolved"] = ""
        write(p, rows)
    with pytest.raises(Issue, match=r"batch-0004.csv row 2.*incomplete"):
        run_batches(net, folder, apply=True)
    assert net.db.execute("SELECT count(*) FROM website_reviews").fetchone()[0] == 0


def test_changes(net: Net, tmp_path: Path) -> None:
    folder = tmp_path / "batch"
    db = net.db
    db.execute("UPDATE business SET status='dissolved' WHERE id='ch:ZZ000007'")
    s = run_batches(net, folder)
    assert s["candidates"] == 6
    p = folder / s["next_file"]
    rows = result(p)
    for r in rows[:3]:
        fill(r)
    write(p, rows)
    block(db, "company", "ZZ000001")
    db.execute("UPDATE business SET name='Renamed Roofing' WHERE id='ch:ZZ000002'")
    db.execute("UPDATE business SET status='active' WHERE id='ch:ZZ000007'")
    resumed = run_batches(net, folder, apply=True)
    assert resumed["changed"] == resumed["new_pending"] == resumed["removed"] == 1
    assert resumed["applied"] == 1 and resumed["new_folder_needed"]
    assert resumed["remaining"] == 5 and resumed["attention_rows"] == [2, 3]
    assert db.execute("SELECT id FROM website_reviews").fetchone()[0] == "ch:ZZ000003"
    fresh = run_batches(net, tmp_path / "fresh")
    assert fresh["folder_total"] == 5
    db.execute(
        "UPDATE website_reviews SET checked_on=?", ((web.today() - timedelta(days=7)).isoformat(),)
    )
    assert run_batches(net, folder, apply=True)["changed"] == 2
    assert run_batches(net, tmp_path / "fresh")["new_pending"] == 1
    assert run_batches(net, tmp_path / "expired")["remaining"] == 6


def test_never_overwrite_old_decision(net: Net, tmp_path: Path) -> None:
    folder = tmp_path / "batch"
    p = folder / run_batches(net, folder)["next_file"]
    rows = result(p)
    fill(rows[0], "uncertain")
    write(p, rows)
    assert run_batches(net, folder, apply=True)["applied"] == 1
    fill(rows[0])
    write(p, rows)
    report = run_batches(net, folder, apply=True)
    assert report["applied"] == 0 and report["conflicts"] == 1
    assert report["decisions"]["uncertain"] == 1 and report["attention_rows"] == [2]


@pytest.mark.parametrize(
    "mistake",
    [
        "header",
        "column",
        "duplicate",
        "missing",
        "symlink",
        "rename",
        "manifest",
        "delete",
        "extra",
        "bad",
        "truncate",
    ],
)
def test_bad_files(net: Net, tmp_path: Path, mistake: str) -> None:
    folder = tmp_path / "batch"
    p = folder / run_batches(net, folder, size=4)["next_file"]
    rows = result(p)
    fill(rows[0])
    write(p, rows)
    if mistake == "header":
        p.write_text("id,decision\n")
    if mistake == "column":
        rows[0]["name"] = "Changed"
        write(p, rows)
    if mistake == "duplicate":
        write(p, [rows[0], *rows])
    if mistake == "missing":
        write(p, rows[1:])
    if mistake == "symlink":
        target = tmp_path / "elsewhere"
        p.rename(target)
        try:
            p.symlink_to(target)
        except OSError:
            pytest.skip("symlink creation unavailable")
    if mistake == "rename":
        p.rename(folder / "test.csv")
    if mistake == "manifest":
        (folder / "manifest.json").write_text("{}")
    if mistake == "delete":
        p.unlink()
    if mistake == "extra":
        (folder / "untracked.csv").touch()
    if mistake == "bad":
        p.write_bytes(b"\xff")
    if mistake == "truncate":
        p.write_text(",".join(web.FIELDS) + "\ninvalid\n")
    with pytest.raises(Issue):
        run_batches(net, folder, apply=True)
    assert not net.db.execute("SELECT * FROM website_reviews").fetchall()


def test_scope_and_empty(net: Net, tmp_path: Path) -> None:
    folder = tmp_path / "batch"
    with pytest.raises(Issue):
        run_batches(net, folder, apply=True)
    with pytest.raises(Issue):
        run_batches(net, folder, size=0)
    assert not folder.exists()
    s = run_batches(net, folder, town="Bristol")
    assert s["folder_total"] == 0 and run_batches(net, folder) == s
    assert not list(folder.glob("*.csv"))
    with pytest.raises(Issue):
        run_batches(net, folder, town="Leeds")
    with pytest.raises(Issue):
        run_batches(net, folder, size=10)
    with pytest.raises(Issue):
        run_batches(net, tmp_path)


def test_cli(
    net: Net, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "batch"
    cmd = ["leads", "web-batches", "--folder", str(folder)]
    monkeypatch.setattr(sys, "argv", cmd + ["--dry-run"])
    cli.main()
    assert not folder.exists()
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", cmd + ["--trade", "roofing", "--size", "5"])
    cli.main()
    s = json.loads(capsys.readouterr().out.splitlines()[0])
    assert s["batches"] == 2
    p = folder / s["next_file"]
    rows = result(p)
    fill(rows[0])
    write(p, rows)
    monkeypatch.setattr(sys, "argv", cmd + ["--apply"])
    cli.main()
    s = json.loads(capsys.readouterr().out.splitlines()[0])
    assert s["applied"] == 1 and s["next_rows"] == [3, 4, 5, 6]


def test_uncertain_only(net: Net, tmp_path: Path) -> None:
    folder = tmp_path / "checks"
    p = folder / run_batches(net, folder)["next_file"]
    rows = result(p)
    for r, d in zip(rows[:3], web.DECISIONS, strict=True):
        fill(r, d)
    write(p, rows)
    run_batches(net, folder, apply=True)
    dest = tmp_path / "revisit.csv"
    assert web.queue(net, "roofing", "", "", dest, False, True)["queued"] == 1
    held = result(dest)
    assert held[0]["id"] == rows[2]["id"] and held[0]["prior_result"] == "uncertain"
    fill(held[0])
    write(dest, held)
    assert web.ingest(net, dest)["reviewed"] == 1
    assert web.queue(net, "", "", "", None, False, True)["queued"] == 0
    with pytest.raises(Issue):
        web.queue(net, "", "", "", None, True, True)


def test_many_matches(
    net: Net, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from io import StringIO

    a = dict(id="ch:ZZ000001", url="https://example.test/contact", text="Example Roofing 0001, LS1 1AA")
    b = dict(id="ch:ZZ000002", url="https://elsewhere.test/", text="Unrelated business")
    lines = "\n".join(json.dumps(row) for row in [a, b, a])
    monkeypatch.setattr(sys, "stdin", StringIO(lines))
    monkeypatch.setattr(sys, "argv", ["leads", "match-sites"])
    cli.main()
    out = capsys.readouterr().out
    assert all(v not in out for v in (a["text"], a["url"], b["text"], b["url"]))
    r = json.loads(out.splitlines()[0])
    assert r["compared"] == 3
    assert [v["identity_matches"] for v in r["results"]] == [["name_postcode"], [], ["name_postcode"]]
    assert [v["record"] for v in r["results"]] == [1, 2, 3]
    assert all(v["requires_review"] for v in r["results"])
    assert net.db.execute("SELECT count(*) FROM website_reviews").fetchone()[0] == 0
    for bad in [
        "",
        "[]",
        "oops",
        '{"id":123}',
        json.dumps(dict(a, id="unavailable")),
        json.dumps(dict(a, url="https://facebook.com/")),
        "x" * (web.MAX_INPUT + 1),
    ]:
        with pytest.raises(Issue):
            web.compare_many(net, bad)
