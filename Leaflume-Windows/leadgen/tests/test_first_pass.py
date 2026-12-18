import sqlite3
from pathlib import Path
from zipfile import ZipFile

import pytest

from leadgen.compliance import suppress
from leadgen.config import Issue, Settings
from leadgen.first_pass import jobs, prepare, read, run, save
from leadgen.first_pass_review import CLEAN, decide, results
from leadgen.models import Obj
from leadgen.site_review import today
from leadgen.sources.listing_cards import conflicts, extract

YT = "https://www.yellowtom.co.uk/london/builders/"
TAT = "https://www.trustatrader.com/builders-in-london"
DAY = today().isoformat()


def card(name: str, tel: str, printed: str = "", link: str = "") -> str:
    return f"""<div class="yt-listing-card">
       <div class="yt-biz-name"><a href="/london/builders/{name}">{name}</a></div>
       <div class="yt-cat-tag">Builders</div><div class="icon-addr">Test Street, London, N1 1AA</div>
       <span class="icon-phone"><a href="tel:{tel}">{printed or tel}</a></span>{link}</div>"""


def manifest(path: Path, html: str) -> Path:
    (path / "cards.html").write_text(html, encoding="utf8")
    file = path / "pages.csv"
    file.write_text(f"file,url,captured\ncards.html,{YT},{DAY}\n", encoding="utf8")
    return file


def test_yellowtom_card_boundary_and_conflicts() -> None:
    html = card("First", "02079460001") + card("Missing", "") + card("Other", "02079460002")
    html += '<a href="tel:02079460003">helpline</a>'
    count, found = extract(html, YT, DAY)
    assert count == 3
    assert [(r.name, r.number, r.source) for r in found] == [
        ("First", "+442079460001", YT),
        ("Other", "+442079460002", YT),
    ]
    assert found[0].profile == YT + "First"
    assert found[0].postcode == "N1 1AA" and found[0].trade == "builders"
    _, more = extract(card("Later", "02079460001", "020 7946 0005"), YT, DAY)
    assert "disagree" in more[0].problem
    flags = conflicts(found + more)
    assert flags[found[0].key] == flags[more[0].key] and flags[more[0].key]
    assert not flags[found[1].key]


def test_trustatrader_multi_card() -> None:
    html = "".join(
        f"""
        <div class="profile-review-card">
        <a class="profile-review-card__heading-link" href="/traders/card-{i}">Firm {i}</a>
        <div class="profile-review-card__desc"><p><b>Plumbers</b> in <b>Harrow</b></p></div>
        <div class="profile-review-card__tel-no"><a href="tel:0207946000{i}">Call</a></div>
        </div>"""
        for i in [1, 2]
    )
    count, found = extract(html, TAT, DAY)
    assert count == 2
    assert [(r.name, r.trade, r.town, r.number) for r in found] == [
        ("Firm 1", "plumbing", "Harrow", "+442079460001"),
        ("Firm 2", "plumbing", "Harrow", "+442079460002"),
    ]
    assert {j["kind"] for j in jobs(found[1], [])} == {"name", "phone", "profile"}


def test_existing_history_and_suppression(
    tmp_path: Path, conf: Settings, db: sqlite3.Connection
) -> None:
    db.execute("INSERT INTO business(id,name) VALUES ('osm:1','First')")
    db.execute("INSERT INTO osm(id,phone) VALUES ('osm:1','02079460001')")
    suppress(db, "phone", "02079460002")
    db.execute("INSERT INTO business(id,name) VALUES ('osm:2','Past')")
    db.execute("INSERT INTO marks(id,stage) VALUES ('osm:2','parked')")
    html = card("First", "02079460001") + card("Second", "02079460002") + card("Other", "02079460001")
    html += card("Past", "02079460003")
    rows, counts = prepare(db, conf, tmp_path, manifest(tmp_path, html))
    assert counts["duplicate"] == 1 and counts["withheld"] == 2
    assert len(rows) == 1 and rows[0]["name"] == "Other" and rows[0]["flags"]
    assert not rows[0]["requests"]


def test_search_cache_and_cross_batch_conflict(
    tmp_path: Path, conf: Settings, db: sqlite3.Connection
) -> None:
    page = manifest(tmp_path, card("First", "02079460001") + card("Second", "02079460001"))
    folder = tmp_path / "private"
    summary = run(conf, page, folder, 100, 1)
    assert summary["statuses"] == {"deferred": 2} and not read(folder / "requests.jsonl")
    page = manifest(tmp_path, card("Fresh", "02079460003"))
    prior = dict(
        profile=YT + "Fresh",
        name="Fresh",
        number="02079460003",
        queries=['"Fresh" London'],
        hits=[dict(title="Fresh", url=YT)],
        checked=DAY,
        outcome="Checked",
        note="",
    )
    save(folder / "saved.jsonl", [prior])
    rows, c = prepare(db, conf, folder, page)
    assert c["name_searches_reused"] == 1
    assert [j["kind"] for j in rows[0]["requests"]] == ["phone"]
    job = rows[0]["requests"][0]
    (folder / "results").mkdir()
    save(
        folder / "results" / "one.jsonl",
        [reply(job) | {"checked": "2000-01-01"}, reply(job) | {"query": "changed"}],
    )
    assert not results(folder, 7)
    save(folder / "saved.jsonl", [prior | {"number": "02079460002"}])
    rows, _ = prepare(db, conf, folder, page)
    assert [j["kind"] for j in rows[0]["requests"]] == ["name", "phone"]


def test_number_on_results_page_vs_other_profile(
    tmp_path: Path, conf: Settings, db: sqlite3.Connection
) -> None:
    rows, _ = prepare(db, conf, tmp_path, manifest(tmp_path, card("Aster", "02079460001")))
    row = rows[0]
    check, line = row["requests"]
    answers = {check["id"]: reply(check), line["id"]: reply(line)}
    answers[line["id"]]["hits"] = [dict(title="Builders in London", url=YT, phone_match=True)]
    decide(row, answers, {})
    assert row["status"] == "provisional"
    answers[line["id"]]["hits"] = [dict(title="Elm Builders", url=YT + "elm", phone_match=True)]
    decide(row, answers, {})
    assert row["status"] == "review"


def reply(job: Obj) -> Obj:
    return dict(**job, status="ok", service="Test", checked=DAY, hits=[], empty_confirmed=True)


@pytest.mark.parametrize(
    "bad",
    [
        {"status": "failed"},
        {"status": "uncertain"},
        {"empty_confirmed": False},
        {"hits": None},
        {"hits": [{"title": "Bad URL", "url": "file:///etc"}]},
        {"service": ""},
    ],
)
def test_failed_search_pending(tmp_path: Path, conf: Settings, db: sqlite3.Connection, bad: Obj) -> None:
    rows, _ = prepare(db, conf, tmp_path, manifest(tmp_path, card("Aster", "02079460001")))
    row = rows[0]
    check, line = row["requests"]
    assert check["query"] == '"Aster" "N1 1AA"' and line["query"] == '"02079460001"'
    outstanding: dict[str, Obj] = {}
    decide(row, {check["id"]: reply(check), line["id"]: reply(line) | bad}, outstanding)
    assert row["status"] == "pending" and list(outstanding) == [line["id"]]


def test_site_link_deferred_without_search(
    tmp_path: Path, conf: Settings, db: sqlite3.Connection
) -> None:
    link = '<div class="icon-web"><a href="https://aster-example.co.uk/">Visit</a></div>'
    rows, counts = prepare(
        db, conf, tmp_path, manifest(tmp_path, card("Aster", "02079460001", link=link))
    )
    assert not rows and counts["businesses_added"] == 1
    assert db.execute("SELECT state FROM website_links").fetchone()[0] == "deferred"


def test_name_first_stops_before_phone(tmp_path: Path, conf: Settings, db: sqlite3.Connection) -> None:
    page = manifest(
        tmp_path,
        card("Aster", "02079460001") + card("Birch", "02079460002") + card("Elm", "02079460003"),
    )
    folder = tmp_path / "pilot"
    run(conf, page, folder, 100, 25, name_first=True)
    checks = read(folder / "requests.jsonl")
    assert len(checks) == 3 and {c["kind"] for c in checks} == {"name"}
    (folder / "results").mkdir()
    failed = reply(checks[2]) | {"status": "failed"}
    possible = reply(checks[1]) | {
        "hits": [dict(title="Birch Builders", url="https://birchbuilders.example")]
    }
    save(folder / "results" / "name.jsonl", [reply(checks[0]), possible, failed])
    summary = run(conf, page, folder, 100, 25, name_first=True)
    assert summary["provisional"] == 0 and summary["phone_searches_skipped_after_name"] == 2
    (line,) = read(folder / "requests.jsonl")
    assert line["kind"] == "phone" and line["query"] == '"02079460001"'
    save(folder / "results" / "phone.jsonl", [reply(line)])
    summary = run(conf, page, folder, 100, 25, name_first=True)
    assert summary["provisional"] == 1 and summary["phone_searches_skipped_after_name"] == 2
    assert not read(folder / "requests.jsonl")
    reused = tmp_path / "next"
    summary = run(conf, page, reused, 100, 25, name_first=True, reuse_results=(folder,))
    assert summary["provisional"] == 1 and summary["jobs_reused"] == 2
    assert not read(reused / "requests.jsonl")


def test_resume_offline_readonly_and_workbook(
    tmp_path: Path, conf: Settings, db: sqlite3.Connection
) -> None:
    folder = tmp_path / "pilot"
    page = manifest(tmp_path, card("Aster", "02079460001") * 2 + card("Elm", "02079460002"))
    first = run(conf, page, folder, 100, 1)
    assert first["repeat"] == 1 and first["batches"] == 2
    assert first["statuses"] == {"pending": 2}
    jobs = read(folder / "requests.jsonl")
    (folder / "results").mkdir()
    answers = [reply(j) for j in jobs]
    answers[-1]["hits"] = [dict(title="Elm Builders", url="https://elm-example.co.uk", phone_match=True)]
    save(folder / "results" / "one.jsonl", answers)
    (folder / "results" / "two.jsonl").write_text('{"interrupted"', encoding="utf8")
    assert len(results(folder, 2)) == 4
    after = run(conf, page, folder, 100, 1, "Review.xlsx")
    assert after["selected"] == 1 and after["statuses"] == {"provisional": 1, "deferred": 1}
    assert read(folder / "batch-0001.jsonl")[0]["decision"] == CLEAN
    assert not read(folder / "requests.jsonl")
    assert db.execute("SELECT count(*) FROM website_links").fetchone()[0] == 1
    assert not db.execute("SELECT * FROM business").fetchall()
    with ZipFile(folder / "Review.xlsx") as z:
        strings = z.read("xl/sharedStrings.xml")
        assert b"DO NOT CALL" in strings and b"My verdict" in strings and b"02079460001" in strings
        assert YT.encode() in z.read("xl/worksheets/_rels/sheet1.xml.rels")
    with pytest.raises(Issue):
        run(conf, page, folder, 100, 1, "Review.xlsx")
    conf.workbook_folder = tmp_path / "live"
    with pytest.raises(Issue):
        run(conf, page, conf.workbook_folder, 100, 1, "Test.xlsx")


def test_greater_london_area_from_postcode(
    tmp_path: Path, conf: Settings, db: sqlite3.Connection
) -> None:
    def at(name: str, tel: str, address: str) -> str:
        return card(name, tel).replace("Test Street, London, N1 1AA", address)

    html = at("SurreyFirm", "02079460011", "Harrow Bottom Road, Virginia Water, GU25 4EB")
    html += at("HarrowFirm", "02079460012", "12 Station Road, Harrow, HA1 2AB")
    html += at("DenhamFirm", "02079460013", "1 Example Way, Denham, UB9 4AA")
    rows, counts = prepare(db, conf, tmp_path, manifest(tmp_path, html))

    assert counts["area_outside"] == 1 and counts["area_boundary"] == 1
    by_name = {r["name"]: r for r in rows}
    assert set(by_name) == {"HarrowFirm", "DenhamFirm"}
    assert by_name["HarrowFirm"]["requests"] and not by_name["HarrowFirm"]["flags"]
    assert any("boundary" in f for f in by_name["DenhamFirm"]["flags"])
    assert not by_name["DenhamFirm"]["requests"]
    # Stored postcode geography resolves the boundary district.
    db.execute("INSERT INTO geo(pc,region) VALUES ('UB94AA','SOUTH EAST')")
    rows, counts = prepare(db, conf, tmp_path, manifest(tmp_path, html))
    assert [r["name"] for r in rows] == ["HarrowFirm"] and counts["area_outside"] == 2
