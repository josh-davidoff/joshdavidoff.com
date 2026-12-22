#!/usr/bin/env python3
"""Fill the homepage's Reading and Listening cards with this year's books and records.

Books come from Hardcover (books marked read, with a read finished this year). Records come
from ListenBrainz (user joshd19): an album counts once three or more different songs from it
have been played this year. last.fm put API reads behind Pro on 2026-12-01; the full last.fm
history was imported into ListenBrainz on 2026-12-04, and new plays reach it from the Apple
Music export import in the private media tracking project.

Books show as a gauge toward BOOK_GOAL with a pace marker, records as a mosaic of covers, and
each has a dropdown list of titles.

Usage: build.py SITE_DIR. Rewrites every <!-- media:NAME -->...<!-- /media:NAME --> region in
SITE_DIR/index.html and writes SITE_DIR/data/this-year.json.
The Pages workflow runs it on the staged copy of the site, so the repo itself is untouched.

Environment: HARDCOVER_TOKEN (required); LISTENBRAINZ_USER (default joshd19); BOOK_FILTERS
(optional, a repo secret so the names stay out of this public repo). Reading ListenBrainz
listens needs no token.

BOOK_FILTERS is JSON: {"bury_authors": [...], "hide_titles": [...]}. A book whose author
contains a bury_authors entry still counts and is listed, but after every other book. A book
whose title contains a hide_titles entry counts toward the gauge but is left out of the list
and the published JSON. Both match ignoring case, accents and punctuation.

Early in a year both cards keep showing last year until this year has CARRY_OVER_BOOKS listed,
unburied books, or until CARRY_OVER_END, whichever comes first. Once the live site shows the new
year they stay on it.
A source that fails keeps the numbers from the live site's data/this-year.json, so an API
outage leaves yesterday's figures up instead of blanking the card. When there is no live copy
either, that source's regions keep their committed text; the other source is still filled
in. Any failed source makes the script exit 1, which the workflow shows as a warning.
"""
from __future__ import annotations

import calendar
import datetime as dt
import html
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

LISTENBRAINZ = "https://api.listenbrainz.org/1/user/{user}/listens"
ITUNES_SEARCH = "https://itunes.apple.com/search"
ITUNES_PER_RUN = 25  # searches per build, 3 s apart; a cold start fills in over a few days
HARDCOVER = "https://api.hardcover.app/v1/graphql"
LIVE_DATA = "https://joshdavidoff.com/data/this-year.json"
USER_AGENT = "joshdavidoff.com this-year build"
TZ = ZoneInfo("America/New_York")
MIN_SONGS = 3  # different songs played before an album counts as a record
PAGES = ("index.html",)
BOOK_GOAL = 50
MOSAIC_TILES = 21  # three rows of seven covers, most played first
CARRY_OVER_BOOKS = 15  # this year's listed, unburied books needed before the cards switch years
CARRY_OVER_END = (7, 1)  # (month, day): show this year from then on regardless


def _request(url: str, data: bytes | None = None, headers: dict | None = None, retries: int = 4) -> dict:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})})
    for i in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and i < retries - 1:
                time.sleep(5 * (i + 1))
                continue
            try:  # Hardcover explains a 4xx in a JSON body; hand it back to the caller
                body = json.loads(e.read())
            except ValueError:
                body = None
            if isinstance(body, dict) and "error" in body:
                return body
            raise RuntimeError(f"{urllib.parse.urlsplit(url).netloc}: HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError):
            if i < retries - 1:
                time.sleep(5)
                continue
            raise
    raise RuntimeError("unreachable")


# Whole words only: 'Mixtape', 'Demonic' and 'Liverpool' are titles, not tags.
TAG_WORDS = (r"\b(remaster(ed)?|deluxe|expanded|edition|anniversary|version|bonus|live|mono|stereo"
             r"|mix|edit|demo|acoustic|session|take)\b")
# A bracketed tag may hold its word anywhere: '(2019 Remaster)', '[Live at the BBC]'. After a
# dash the tag word must lead, after at most a year and one more word: 'Remastered 2011',
# '2009 Remaster', 'Radio Edit', 'Live 1972-03-01'; 'Sonata - II. Allegro' and 'Song - How to
# Live' are left alone.
TAG = re.compile(rf"(\s*[\(\[][^\(\)\[\]]*{TAG_WORDS}[^\(\)\[\]]*[\)\]]"
                 rf"|\s+[-\u2013\u2014]\s+(\d{{4}}\s+)?([^\W\d]+\s+)?{TAG_WORDS}[^\(\)\[\]]*)\s*$", re.I)


def strip_tags(name: str) -> str:
    """'Abbey Road (Deluxe Edition) [Remastered]' and 'IV - Remastered' lose their edition
    tags; '(What's the Story) Morning Glory?' and 'Sonata - II. Allegro' keep everything."""
    while True:
        cut = TAG.sub("", name).strip()
        if cut == name or not cut:
            return name
        name = cut


def _fold(s: str) -> str:
    """Drop punctuation, symbols and spaces, and accents on Latin letters only, so 'Don’t
    Stop' -> 'dontstop' and 'Café' -> 'cafe' while 'バ' and 'ハ' stay distinct."""
    out, prev = [], ""
    for c in unicodedata.normalize("NFKD", s.casefold()):
        if unicodedata.combining(c) and prev and ord(prev) < 0x250:
            continue
        if unicodedata.category(c)[0] in "PSZC":
            continue
        out.append(c)
        prev = c
    return unicodedata.normalize("NFC", "".join(out))


def track_key(name: str) -> str:
    """Fold a track title so 'Song (2019 Remaster)' and 'Song - Live' match 'Song'."""
    name = strip_tags(name)
    return _fold(name) or name.casefold()


def listens(user: str, since: dt.datetime, until: dt.datetime | None = None) -> list[dict]:
    """This year's listens with an album name, newest first. Walks back 1,000 at a time; the
    docs ask clients not to page through a whole history, and one year is a few calls."""
    out, seen, floor = [], set(), int(since.timestamp())
    max_ts = int(until.timestamp()) if until else None  # exclusive, so a later year's listens are skipped
    while True:
        q = {"count": 1000, **({"max_ts": max_ts} if max_ts else {})}
        page = _request(LISTENBRAINZ.format(user=urllib.parse.quote(user)) + "?" + urllib.parse.urlencode(q))
        if "payload" not in page:
            raise RuntimeError(f"ListenBrainz: {str(page)[:200]}")
        batch = page["payload"]["listens"]
        fresh = [ls for ls in batch if (ls["listened_at"], ls.get("recording_msid")) not in seen]
        for ls in fresh:
            if ls["listened_at"] < floor:
                return out
            seen.add((ls["listened_at"], ls.get("recording_msid")))
            t = ls["track_metadata"]
            if t.get("release_name"):
                m = t.get("mbid_mapping") or {}
                out.append({"artist": t["artist_name"], "album": t["release_name"], "track": t["track_name"],
                            "group": m.get("release_group_mbid") or "",
                            "cover": (f"https://coverartarchive.org/release/{m['caa_release_mbid']}/{m['caa_id']}-250.jpg"
                                      if m.get("caa_release_mbid") and m.get("caa_id") else "")})
        if not fresh:
            if len(batch) >= 1000:  # a full page all seen: over 1,000 listens share one second
                raise RuntimeError("ListenBrainz: could not page past a crowded second")
            return out
        # max_ts is exclusive, so step one second past the last listen to catch others sharing
        # its timestamp (the 2026-10-14 backfill put hundreds within a few seconds); seen drops repeats.
        max_ts = batch[-1]["listened_at"] + 1
        time.sleep(1)


def album_title(name: str) -> str:
    """'Rubber Soul (Remastered 2009)' -> 'Rubber Soul'; leaves '(What's the Story)' alone."""
    return strip_tags(name)


def itunes_album(artist: str, album: str) -> tuple[str, str]:
    """(Apple Music album url, 250px cover) for an exact artist and title match, else empty."""
    term = "".join(c for c in unicodedata.normalize("NFKD", f"{artist} {album_title(album)}") if not unicodedata.combining(c))
    q = urllib.parse.urlencode({"term": term, "entity": "album", "limit": 10})  # iTunes misses 'Zürich', finds 'Zurich'
    try:
        d = _request(ITUNES_SEARCH + "?" + q, retries=1)
    finally:
        time.sleep(3)  # iTunes allows about 20 searches a minute
    want, title = _fold(artist), _fold(album_title(album))
    if not (want and title):  # a title of only symbols ('+', '÷') folds to nothing and would match any
        return "", ""
    hits = [r for r in d.get("results", []) if _fold(album_title(r.get("collectionName", ""))) == title]
    # an exact artist first; then containment, so 'Chick Corea' finds 'Chick Corea & Gary Burton'
    for exact in (True, False):
        for r in hits:
            got = _fold(r.get("artistName", ""))
            if got == want if exact else (got and (want in got or got in want)):
                return (r.get("collectionViewUrl", "").split("?")[0],
                        r.get("artworkUrl100", "").replace("100x100bb", "250x250bb"))
    return "", ""


def known_art(live: dict) -> dict[tuple[str, str], tuple[str, str]]:
    """Links and covers the live site already shows, by (artist, album) folded. Reused so a record
    keeps its picture and only new records are looked up."""
    return {(_fold(r["artist"]), _fold(r["album"])): (r.get("url", ""), r.get("image", ""))
            for r in live.get("records", [])
            if r.get("image") and r.get("art_from") != "listenbrainz"}  # a fallback pick is retried


def records(user: str, year: int, known: dict | None = None, lookup=None) -> list[dict]:
    """Albums by (artist, title) ignoring case and edition tags, so a remaster and the
    original, or two capitalizations of one name, count as one record.

    Link and cover, first found wins: what the live site already shows for the record; an exact
    artist-and-title match on iTunes; then the release group most of its listens were matched to
    by ListenBrainz. The last comes after iTunes because ListenBrainz matches single tracks and
    sometimes picks a compilation ('Goodbye Yellow Brick Road' plays matched to 'Diamonds')."""
    known = known or {}
    lookup = lookup or itunes_album
    budget = {"calls": ITUNES_PER_RUN, "errors": 0}
    since, until = dt.datetime(year, 1, 1, tzinfo=TZ), dt.datetime(year + 1, 1, 1, tzinfo=TZ)
    groups: dict[tuple[str, str], dict] = {}
    for s in listens(user, since, until):
        g = groups.setdefault((s["artist"].casefold(), album_title(s["album"]).casefold()),
                              {"keys": [], "names": Counter(), "groups": Counter(), "covers": Counter()})
        g["keys"].append(track_key(s["track"]))
        g["names"][(s["artist"], s["album"])] += 1
        if s["group"]:
            g["groups"][s["group"]] += 1
        if s["cover"]:
            g["covers"][s["cover"]] += 1
    out = []
    for g in groups.values():
        if len(set(g["keys"])) < MIN_SONGS:
            continue
        artist, album = g["names"].most_common(1)[0][0]
        url, art = known.get((_fold(artist), _fold(album_title(album))), ("", ""))
        source = "live" if art else ""
        if not art and budget["calls"] > 0 and budget["errors"] < 3:
            budget["calls"] -= 1
            try:
                url, art = lookup(artist, album)
                source = "itunes" if art else ""
            except Exception as e:  # noqa: BLE001 - a cover is nice to have, never worth failing records
                budget["errors"] += 1
                print(f"records: iTunes lookup for {artist} - {album}: {type(e).__name__}: {e}", file=sys.stderr)
        if not art:
            source = "listenbrainz"
            group = g["groups"].most_common(1)[0][0] if g["groups"] else ""
            url = url or (f"https://listenbrainz.org/album/{group}/" if group else "")
            art = g["covers"].most_common(1)[0][0] if g["covers"] else ""
        out.append({"artist": artist, "album": album_title(album), "plays": len(g["keys"]), "url": url, "image": art,
                    "art_from": source})
    out.sort(key=lambda r: (-r["plays"], r["artist"].lower(), r["album"].lower()))
    return out


# Josh's public Hardcover user id (username autofictions). user_books is readable for every
# public library, so the query has to name whose; a token with read:me is not needed.
HARDCOVER_USER_ID = 183109

BOOKS_QUERY = """query($uid: Int!, $since: date!, $until: date!) {
  user_books(where: {user_id: {_eq: $uid}, status_id: {_eq: 3}, user_book_reads: {finished_at: {_gte: $since, _lt: $until}}}) {
    book { title subtitle slug contributions { contribution author { name } } }
    user_book_reads(where: {finished_at: {_gte: $since, _lt: $until}}, order_by: {finished_at: desc}, limit: 1) { finished_at }
  }
}"""


def book_title(title: str, subtitle: str | None) -> str:
    """'Superintelligence: Paths, Dangers, Strategies' -> 'Superintelligence' when Hardcover
    lists 'Paths, Dangers, Strategies' as the subtitle; 'Dune: Messiah' stays whole."""
    head, sep, tail = title.partition(": ")
    if sep and subtitle and head.strip() and _fold(tail)[:24] == _fold(subtitle)[:24]:
        return head.strip()
    return title


def books(token: str, year: int) -> list[dict]:
    token = token.removeprefix("Bearer ").strip()
    body = {"query": BOOKS_QUERY, "variables": {"uid": HARDCOVER_USER_ID, "since": f"{year}-01-01", "until": f"{year + 1}-01-01"}}
    d = _request(HARDCOVER, data=json.dumps(body).encode(),
                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    if d.get("errors") or "error" in d or not d.get("data"):
        raise RuntimeError(f"Hardcover: {str(d.get('errors', d))[:200]}")
    out = []
    for ub in d["data"]["user_books"]:
        reads = ub["user_book_reads"]
        if not reads or not reads[0]["finished_at"].startswith(str(year)):
            continue
        b = ub["book"]
        authors = [" ".join(c["author"]["name"].split()) for c in b["contributions"]
                   if c.get("author") and c.get("contribution") in (None, "Author")]
        out.append({"title": book_title(b["title"], b.get("subtitle")), "authors": authors, "finished": reads[0]["finished_at"][:10],
                    "url": f"https://hardcover.app/books/{b['slug']}" if b.get("slug") else ""})
    out.sort(key=lambda b: (b["finished"], b["title"].lower()), reverse=True)
    return out


def book_filters(raw: str) -> tuple[list[str], list[str]]:
    """(bury_authors, hide_titles), folded, from the BOOK_FILTERS JSON. Raises on bad JSON so
    the books source falls back to the live list, which was already filtered."""
    if not raw.strip():
        return [], []
    d = json.loads(raw)
    fold = lambda xs: [f for f in (_fold(x) for x in xs) if f]  # noqa: E731
    return fold(d.get("bury_authors", [])), fold(d.get("hide_titles", []))


def is_buried(b: dict, bury: list[str]) -> bool:
    return any(r in _fold(a) for a in b["authors"] for r in bury)


def arrange(bk: list[dict], bury: list[str], hide: list[str]) -> list[dict]:
    """Drop hidden titles, then move buried authors' books below the rest, each part newest first."""
    keep = [b for b in bk if not any(r in _fold(b["title"]) for r in hide)]
    return [b for b in keep if not is_buried(b, bury)] + [b for b in keep if is_buried(b, bury)]


def shown_year(today: dt.date, current_books: list[dict] | None, bury: list[str], hide: list[str], live: dict) -> int:
    """Last year until this year has CARRY_OVER_BOOKS listed, unburied books or CARRY_OVER_END
    passes. A live site already on this year stays there, so an unmarked book cannot flip the
    cards back. With no current list (Hardcover down), show last year."""
    year = today.year
    if today >= dt.date(year, *CARRY_OVER_END) or live.get("year") == year:
        return year
    if current_books is None:
        return year - 1
    unburied = [b for b in arrange(current_books, bury, hide) if not is_buried(b, bury)]
    return year if len(unburied) >= CARRY_OVER_BOOKS else year - 1


def live_copy() -> dict:
    try:
        return _request(LIVE_DATA)
    except Exception:  # first deploy, or the site is down: nothing to fall back on
        return {}


def _a(url: str, text: str) -> str:
    return f'<a href="{html.escape(url)}">{text}</a>' if url else text


def gauge(count: int, goal: int, today: dt.date) -> str:
    """A half-circle gauge filled count/goal, with a tick where an even pace would be today."""
    cx, cy, r = 80, 78, 64
    year_frac = (today.timetuple().tm_yday - 0.5) / (366 if calendar.isleap(today.year) else 365)
    angle = math.pi * (1 - min(year_frac, 1))
    (x1, y1), (x2, y2) = ((cx + rr * math.cos(angle), cy - rr * math.sin(angle)) for rr in (r - 11, r + 11))
    pct = min(count / goal, 1) * 100
    arc = f"M {cx - r} {cy} A {r} {r} 0 0 1 {cx + r} {cy}"
    fill_arc = f'<path class="g-fill" d="{arc}" pathLength="100" stroke-dasharray="{pct:.1f} 100"/>' if count else ""
    return (f'<svg class="gauge" viewBox="0 0 160 92" role="img" aria-label="{count} books toward a goal of {goal}">'
            f'<path class="g-track" d="{arc}"/>{fill_arc}<path class="g-pace" d="M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}"/>'
            f'<text class="g-num" x="{cx}" y="{cy - 8}">{count}</text>'
            f'<text class="g-of" x="{cx}" y="{cy + 12}">of {goal}-book goal</text></svg>')


def render(data: dict) -> dict[str, str]:
    """Regions for whichever sources are present in data."""
    # a past year's pace marker sits at the year's end
    built = min(dt.date.fromisoformat(data.get("books_built") or data["built"]), dt.date(data["year"], 12, 31))
    empty = '<li class="empty">None yet this year.</li>'
    out = {"year": str(data["year"])}
    if "books" in data:
        bk = data["books"]
        out["books-viz"] = gauge(data.get("book_count", len(bk)), BOOK_GOAL, built)
        out["books-count"] = "See the list"
        out["books-list"] = "".join(
            f'<li><span class="t">{_a(b["url"], html.escape(b["title"]))}</span>'
            f'<span class="by">{html.escape(", ".join(b["authors"]))}</span></li>' for b in bk) or empty
    if "records" in data:
        rec = data["records"]
        covers = [r for r in rec if r.get("image")][:MOSAIC_TILES]
        tiles = "".join(f'<img src="{html.escape(r["image"])}" alt="" title="{html.escape(r["album"])} · {html.escape(r["artist"])}"'
                        f' width="64" height="64" loading="lazy" decoding="async">' for r in covers)
        mosaic = (f'<div class="mosaic" role="img" aria-label="Covers of my {len(covers)} most-played records">{tiles}</div>'
                  if covers else "")
        out["records-viz"] = f'<p class="viz-num"><span class="n">{len(rec)}</span> record{"" if len(rec) == 1 else "s"}</p>' + mosaic
        out["records-count"] = "See the list"
        out["records-list"] = "".join(
            f'<li><span class="t">{_a(r["url"], html.escape(r["album"]))}</span>'
            f'<span class="by">{html.escape(r["artist"])}</span></li>' for r in rec) or empty
    return out


def fill(text: str, regions: dict[str, str]) -> str:
    for name, value in regions.items():
        text = re.sub(rf"(<!-- media:{name} -->).*?(<!-- /media:{name} -->)",
                      lambda m: m.group(1) + value + m.group(2), text, flags=re.S)
    return text


def main(site: Path) -> int:
    today = dt.datetime.now(TZ).date()
    failed, stale = [], []
    live = None
    try:
        bury, hide = book_filters(os.environ.get("BOOK_FILTERS", ""))
        filters_ok = True
    except (ValueError, AttributeError, TypeError) as e:
        print(f"BOOK_FILTERS: {type(e).__name__}: {e}", file=sys.stderr)
        bury, hide, filters_ok = [], [], False
    current = None
    if today < dt.date(today.year, *CARRY_OVER_END):
        live = live_copy()
        if filters_ok and live.get("year") != today.year:
            try:
                current = books(os.environ["HARDCOVER_TOKEN"], today.year)
            except Exception as e:  # noqa: BLE001 - shown_year falls back to last year
                print(f"books ({today.year}): {type(e).__name__}: {e}", file=sys.stderr)
    year = shown_year(today, current, bury, hide, live or {})
    data = {"year": year, "built": today.isoformat()}
    unsure = year != today.year and today < dt.date(today.year, *CARRY_OVER_END) and not live
    if unsure:
        print(f"live site unreadable; showing {year} though it may already show {today.year}", file=sys.stderr)

    def fetch_books() -> list[dict]:
        if not filters_ok:  # never publish a list the filters were meant to trim
            raise RuntimeError("BOOK_FILTERS is not valid JSON")
        bk = current if current is not None and year == today.year else books(os.environ["HARDCOVER_TOKEN"], year)
        data["book_count"] = len(bk)
        return arrange(bk, bury, hide)

    sources = {
        "books": fetch_books,
        "records": lambda: records(os.environ.get("LISTENBRAINZ_USER", "joshd19"), year, known_art(live_copy())),
    }
    for name, fetch in sources.items():
        try:
            data[name] = fetch()
        except Exception as e:  # noqa: BLE001 - any failure falls back to the live copy
            print(f"{name}: {type(e).__name__}: {e}", file=sys.stderr)
            live = live or live_copy()  # retried if the first read failed
            if live.get("year") == year and name in live:
                data[name] = live[name]
                if name == "books":
                    data["book_count"] = live.get("book_count", len(live[name]))
                    if filters_ok:  # the live list may predate a rule
                        data[name] = arrange(live[name], bury, hide)
                stale.append(name)
                print(f"{name}: kept {len(live[name])} from the live site", file=sys.stderr)
            else:
                failed.append(name)
    if failed:
        print(f"no data for {', '.join(failed)}; leaving those regions as committed", file=sys.stderr)
    # Pace is measured on the day the books were fetched, so stale books keep their old date.
    data["books_built"] = ((live.get("books_built") or live.get("built")) if "books" in stale else "") or data["built"]
    regions = render(data)
    for page in PAGES:
        path = site / page
        path.write_text(fill(path.read_text(encoding="utf-8"), regions), encoding="utf-8")
    (site / "data").mkdir(exist_ok=True)
    (site / "data" / "this-year.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{year}: " + ", ".join(f"{len(data[k])} {k}" for k in sources if k in data))
    return 1 if failed or stale or unsure else 0  # a non-zero exit is the workflow's warning


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1])))
