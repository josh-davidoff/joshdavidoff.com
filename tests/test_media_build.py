"""Which year the Reading and Listening cards show, with the network and clock stubbed."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import types
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "media" / "build.py"
spec = importlib.util.spec_from_file_location("media_build", SCRIPT)
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("unstubbed network call")

    monkeypatch.setattr(build, "_request", refuse)
    monkeypatch.setattr(build.time, "sleep", lambda s: None)
    monkeypatch.delenv("BOOK_FILTERS", raising=False)
    monkeypatch.setenv("HARDCOVER_TOKEN", "test-token")


def set_today(monkeypatch, day: str):
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime.fromisoformat(f"{day}T12:00:00").replace(tzinfo=tz)

    monkeypatch.setattr(build, "dt", types.SimpleNamespace(date=dt.date, datetime=Clock))


def some_books(year: int, n: int) -> list[dict]:
    return [{"title": f"Book {i}", "authors": ["A. Writer"], "finished": f"{year}-01-01", "url": ""} for i in range(n)]


def run(monkeypatch, tmp_path, day: str, new_books: int | None, live: dict) -> dict:
    """main() on an empty page. new_books is how many books Hardcover reports for the current year; None is an outage."""
    set_today(monkeypatch, day)

    def fake_books(token, year):
        if new_books is None:
            raise RuntimeError("Hardcover down")
        return some_books(year, new_books if year == int(day[:4]) else 50)

    monkeypatch.setattr(build, "books", fake_books)
    monkeypatch.setattr(build, "records", lambda user, year, known=None: [])
    monkeypatch.setattr(build, "live_copy", lambda: live)
    (tmp_path / "index.html").write_text("<!-- media:year --><!-- /media:year -->", encoding="utf-8")
    build.main(tmp_path)
    data = json.loads((tmp_path / "data" / "this-year.json").read_text(encoding="utf-8"))
    assert (tmp_path / "index.html").read_text(encoding="utf-8").count(str(data["year"])) == 1
    return data


LIVE_2026 = {"year": 2026, "built": "2026-12-31", "books": some_books(2026, 50), "book_count": 50, "records": []}
LIVE_2027 = {"year": 2027, "built": "2027-03-01", "books": some_books(2027, 15), "book_count": 15, "records": []}


@pytest.mark.parametrize("day, new_books, live, expected", [
    ("2026-12-31", 0, LIVE_2026, 2026),
    ("2027-01-01", 0, LIVE_2026, 2026),
    ("2027-03-01", 14, LIVE_2026, 2026),
    ("2027-03-01", 15, LIVE_2026, 2027),
    ("2027-03-02", 14, LIVE_2027, 2027),  # a book unmarked after the switch
    ("2027-03-02", None, LIVE_2027, 2027),
    ("2027-01-01", None, LIVE_2026, 2026),
    ("2027-01-01", None, {}, 2026),
    ("2027-07-01", 0, LIVE_2026, 2027),
    ("2028-01-01", 0, LIVE_2027, 2027),  # the rule applies every January
])
def test_year_shown(monkeypatch, tmp_path, day, new_books, live, expected):
    assert run(monkeypatch, tmp_path, day, new_books, live)["year"] == expected


def test_bad_book_filters_do_not_switch_the_year(monkeypatch, tmp_path):
    monkeypatch.setenv("BOOK_FILTERS", "{not json")
    assert run(monkeypatch, tmp_path, "2027-01-01", 0, LIVE_2026)["year"] == 2026


def stamp(day: str) -> int:
    return int(dt.datetime.fromisoformat(f"{day}T12:00:00").replace(tzinfo=build.TZ).timestamp())


def test_next_years_listens_are_not_counted(monkeypatch):
    plays = [{"listened_at": stamp(day), "recording_msid": track,
              "track_metadata": {"artist_name": "Band", "release_name": album, "track_name": track}}
             for day, album, track in [("2027-01-02", "New", "d"), ("2027-01-02", "New", "e"), ("2027-01-02", "New", "f"),
                                       ("2027-01-01", "Old", "x"),
                                       ("2026-06-03", "Old", "a"), ("2026-06-02", "Old", "b"), ("2026-06-01", "Old", "c")]]

    def fake_listenbrainz(url, *args, **kwargs):
        q = build.urllib.parse.parse_qs(build.urllib.parse.urlsplit(url).query)
        before = int(q["max_ts"][0]) if "max_ts" in q else 10**12
        return {"payload": {"listens": [p for p in plays if p["listened_at"] < before]}}

    monkeypatch.setattr(build, "_request", fake_listenbrainz)
    out = build.records("someone", 2026, lookup=lambda artist, album: ("", ""))
    assert [(r["album"], r["plays"]) for r in out] == [("Old", 3)]


def test_reread_next_year_stays_on_the_old_list(monkeypatch):
    reads = ["2027-02-01", "2026-03-01"]  # newest first

    def fake_hardcover(url, data=None, **kwargs):
        body = json.loads(data)
        assert body["query"].count("_lt: $until") == 2  # both the filter and the returned read
        since, until = body["variables"]["since"], body["variables"]["until"]
        hits = [{"finished_at": d} for d in reads if since <= d < until]
        book = {"title": "Twice", "subtitle": None, "slug": "twice", "contributions": []}
        return {"data": {"user_books": [{"book": book, "user_book_reads": hits[:1]}] if hits else []}}

    monkeypatch.setattr(build, "_request", fake_hardcover)
    assert [(b["title"], b["finished"]) for b in build.books("t", 2026)] == [("Twice", "2026-03-01")]


def test_finished_year_puts_the_pace_tick_at_the_end():
    viz = build.render({"year": 2026, "built": "2027-01-02", "books": []})["books-viz"]
    assert viz == build.gauge(0, build.BOOK_GOAL, dt.date(2026, 12, 31))
    assert viz != build.gauge(0, build.BOOK_GOAL, dt.date(2027, 1, 2))


def test_unreadable_live_copy_warns_when_last_year_is_shown(monkeypatch, tmp_path):
    set_today(monkeypatch, "2027-03-02")
    monkeypatch.setattr(build, "books", lambda token, year: some_books(year, 14))
    monkeypatch.setattr(build, "records", lambda user, year, known=None: [])
    monkeypatch.setattr(build, "live_copy", lambda: {})
    (tmp_path / "index.html").write_text("", encoding="utf-8")
    assert build.main(tmp_path) == 1  # the site may already have switched
