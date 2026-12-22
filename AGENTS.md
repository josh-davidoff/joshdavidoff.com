# joshdavidoff.com

Static personal site. Hand-written HTML with no build step.

**This repository is public.** Do not commit host addresses, server paths,
credentials, private notes, or anything else that should not be world-readable.
Infrastructure details live in the private workspace under `infrastructure/`, not
here. Its history was purged before publication, so anything added now is public
permanently.

Deployment inventory key: `joshdavidoff_site` in the workspace deployment
inventory (`infrastructure/deployments.yaml`, private). The nested Sky Window
project uses the `sky_window` entry and has its own repository.

The site itself has no server. The nested Sky Window project still runs on the
shared droplet; its host access notes live in the private workspace under
`infrastructure/`.

## Git

The site is a git repo (initial commit 2026-08-29) with a public GitHub remote:
[github.com/josh-davidoff/joshdavidoff.com](https://github.com/josh-davidoff/joshdavidoff.com)
(`origin`, HTTPS, auth via `gh`), named for its domain.

`.gitignore` excludes `Directions.html`/`directions/` (personal notes),
`uploads/` (scratch), `flight tracker sky window/` (Sky Window has its own
repository), and `building/`/`stack/` (retired pages, kept on disk but out of the
repo).

## Deployment

The site is served by GitHub Pages. DNS for `joshdavidoff.com` carries GitHub's
four Pages A records and `www` is a CNAME to `josh-davidoff.github.io`. The
cutover from the droplet happened on 2026-09-07 and the droplet vhost and
certificate were retired the same day, so Pages is the only route.

`.github/workflows/pages.yml` builds and deploys on every push to `main`. It
stages the repo minus an exclude list, fails if a load-bearing file is missing
(`index.html`, `privacy.html`, the Search Console file, `robots.txt`, `bsh.html`,
the `/sky/` redirect), and fails if `AGENTS.md`, `scripts/`, `building/` or
`stack/` leak into the artifact.

Rules:

- Commit first. A push to `main` publishes whatever is committed, so never push
  work you would not want live.
- A push to `main` **is** a production deploy and needs explicit per-run
  approval from Josh.
- Wait for the workflow to finish, then verify the public endpoint before
  reporting the task complete.

### Deploying

```bash
git push origin main
```

No SSH. The rsync script that once pushed to the droplet is retired. It was
purged from this repository's history, and the copy in the private workspace is
kept only as a record.

### Verifying a deploy

```bash
gh run watch --exit-status
```

```bash
curl -s -o /dev/null -w "%{http_code}" https://joshdavidoff.com/
```

`curl -sI https://joshdavidoff.com/` should report `server: GitHub.com`.

## Tests

`../.venv/bin/python -m pytest -q tests` from the repo root (the workspace's root
`.venv`; from a worktree under `.claude/worktrees/<name>/` use
`../../../../.venv/bin/python`) — Tier 2 smoke test
(boots/serves plus security regressions per the workspace `AGENTS.md`
"Testing" section). Current result: all pass (39 on 2026-12-22; the
`<title>` check is parametrized per page, so the count grows with the site).
`tests/test_media_build.py` covers which year the reading and listening cards
show.
That check skips `google*.html`, the Search Console verification token (plain
text, no markup), which is not a page but must stay tracked.

### Verifying a zero-visual-change CSS refactor

Run this before committing a refactor that must not change rendering. There is no
committed screenshot harness (B71, closed 2026-09-18), so compare `main` by hand:

```bash
REF=$(mktemp -d); TMP=$(mktemp -d); OUT=$(mktemp -d); git archive main | tar -x -C "$REF"
python3 -m http.server 8001 --bind 127.0.0.1 --directory "$REF" & python3 -m http.server 8002 --bind 127.0.0.1 --directory . &
CH=$(ls ~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell | tail -1)
for p in $(git ls-files '*.html' | grep -v -e bot-stops-here -e ai-diligence-review-pattern -e sky/index -e '^google'); do
  for w in 390 560 700 1440; do for s in ref:8001 new:8002; do
    "$CH" --headless --no-first-run --hide-scrollbars --disable-gpu --force-prefers-reduced-motion --virtual-time-budget=5000 --host-resolver-rules="MAP gc.zgo.at ~NOTFOUND" --user-data-dir="$TMP/profile" --window-size=$w,6000 --screenshot="$OUT/${p//\//_}-$w-${s%%:*}.png" "http://127.0.0.1:${s##*:}/$p"
done; done; done
for f in "$OUT"/*-ref.png; do cmp -s "$f" "${f%-ref.png}-new.png" || echo "DIFF ${f##*/}"; done
```

Expect no `DIFF` lines beyond the known noise: on `index.html` at 700 and 1440 the
sticky nav's "Work" link is caught partway through its `.18s` color transition, so a
few hundred pixels in the top 30 rows near x 880-925 differ between any two captures.
Confirm noise by recapturing the same side; any other diff, on any page, is real.

## Link-preview card

`assets/og-card.png` (1200x630, the `og:image` on every page) is rendered from
`scripts/og-card/og-card.html`, which uses the self-hosted Apfel Grotezk files.
`scripts/` is excluded from the Pages artifact. To regenerate, serve the repo
root on port 8002 and run:

```bash
CH=$(ls ~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell | tail -1); "$CH" --headless --no-first-run --hide-scrollbars --disable-gpu --force-device-scale-factor=1 --virtual-time-budget=3000 --user-data-dir="$(mktemp -d)" --window-size=1200,630 --screenshot=assets/og-card.png http://127.0.0.1:8002/scripts/og-card/og-card.html
```

LinkedIn caches previews for about a week; its Post Inspector refreshes one.

## This year (reading and listening)

The homepage's "Beyond the work" section ends with two cards, "2026 Reading"
and "2026 Listening" (the year is filled in at build time). Reading shows this
year's books as a gauge toward a goal of 50 (`BOOK_GOAL` in the script), with a
tick where an even pace would be today. Listening shows a record count over a
mosaic of the 21 most-played covers. Each card has a dropdown listing every
title. The numbers are not in git. `scripts/media/build.py` fills every
`<!-- media:NAME -->...<!-- /media:NAME -->` region in `index.html` at deploy
time, on the staged `_site` copy, and writes `data/this-year.json` beside it.
The Pages workflow runs it on every push and once a day on a schedule (10:23
UTC), so the daily run is itself a deploy. A record keeps the cover and link the
live site already shows (the 2026 ones came from last.fm before 2026-12-12). A new
record takes an exact artist-and-title match from the iTunes Search API (Apple
Music link, mzstatic cover), else the release ListenBrainz matched most of its
listens to (Cover Art Archive cover); ListenBrainz goes last because it matches
single tracks and sometimes picks a compilation. A record with no cover shows in
the list but not the mosaic.

- Books come from Hardcover. A book counts when it is marked read and a read
  of it finished this year.
- Records come from ListenBrainz listens (user `joshd19`, public API, no token).
  An album counts once three or more different songs from it were played this
  year. last.fm put API reads behind Pro on 2026-12-01; its full history was
  imported into ListenBrainz on 2026-12-04. New plays reach ListenBrainz a few
  weeks late through the Apple Music export import in the private
  `media tracking` project, so the count trails real listening.
- The workflow reads the repo secret `HARDCOVER_TOKEN`.
  The Hardcover token needs the `read:library` scope. The script names Josh's
  public user id, since that scope reads every public library. Hardcover can
  reset tokens without notice, and they expire. A dead token shows up as a
  warning on the workflow run while the site keeps the last good list.
- A failing source falls back to the live `data/this-year.json`, so an outage
  leaves the previous numbers up. The step is `continue-on-error`, so it never
  blocks a deploy.
- GitHub pauses scheduled workflows after 60 days with no repository activity.
  If the counts stop moving, re-enable the workflow on the Actions tab.
- `tests/test_smoke.py` fails if a hand edit drops one of the regions.
- A second secret, `BOOK_FILTERS`, holds JSON with `bury_authors` and
  `hide_titles`. Buried authors' books still count and are listed, but after
  every other book. Hidden titles count toward the gauge but are left out of
  the list and the published JSON. The names live only in the secret because
  this repository is public; never write them into code, commits or PRs. A
  malformed value makes the books source fall back to the live list.
- Early in a year both cards keep showing last year until this year has
  `CARRY_OVER_BOOKS` (15) listed, unburied books, or until `CARRY_OVER_END`
  (July 1), whichever comes first. Both are constants in the script. The cards
  switch together, every January. Once the live site shows the new year they
  stay on it, even if a book is later unmarked. If Hardcover fails during the
  count, they stay on last year.

To preview locally, copy the site to a scratch directory, run
`python3 scripts/media/build.py <copy>` with `HARDCOVER_TOKEN` set, and serve the
copy.

## Project tiles

The homepage lists projects as a contact sheet. Each card is a picture with
the project title under it, and the whole card links to the case page through
the title link. Summaries stay in the dossiers and on the case pages. The
dossier's `card_order` sets the sequence, and tile sizes set the rhythm: a wide
tile, then pairs, then rows of three. Keep each run of half tiles even and each
run of third tiles a multiple of three, or the grid leaves gaps. On phones
every tile is full width, in the same order. Four fields in
the project's dossier in the private register set the picture, and
`register/bin/render.py` renders them:

- `tile_image`: a screenshot under `assets/tiles/`, as JPEG, cropped to 4:3
  (16:8 for wide tiles) from the top left. Use 1200 px wide for wide tiles,
  900 for halves, 600 for thirds.
- `tile_color`: used when there is no image. The tile is a block of one of the
  record-sleeve colors (`mustard`, `tomato`, `cream`, `sky`, `sage` or `ink`)
  with a cover line in large type. Neighboring type tiles should not share a
  color. An unknown color stops the render.
- `tile_text`: the cover line, about six to eight words. Name a tool only when
  it is the point. It falls back to the summary, which is too long to fit.
- `tile_size`: `wide` for a full-row tile, `third` for a narrow one, or leave it
  out for a half. Any other value stops the render.

Five projects still use type tiles. A screenshot would replace each one.

- Payment sync and reporting. A Power BI or Monday tracker view.
- Fluxx to Monday operational layer. A Monday board.
- Meeting prep infrastructure. The project management workflow.
- AI workflow governance suite. A morning brief.
- Small Team, Big Impact. A slide from the talk.

Strip personal and grantee details before anything goes in `assets/tiles/`.

## Updated dates

Every project card and case page carries an "Updated" date. It is the date the
public copy last changed, set by hand, not project activity. The source is the
`updated` field in the project's dossier in the private register, which
`register/bin/render.py` renders into the card's `data-updated` attribute. Each
case page shows the same date in a `p.page-updated` line at the bottom of the
page, edited by hand. When you change a case page or its card copy, bump both.
`tests/test_smoke.py` fails if a card's date and its linked page's date differ,
or if a visible label does not match its ISO value.

Two homepage features built on these dates are switched off (2026-09-22) but
kept so they can come back:

- Visible dates on cards. Set `SHOW_CARD_DATES = True` in
  `register/bin/render.py` and re-render.
- The "Sort by" control (Featured / Recently updated). Remove the `hidden`
  attribute from `div.segmented.sort` in `index.html`. It sorts by
  `data-updated`, so it works whether or not the card dates are visible. The
  default "Featured" order is the register's `card_order`.

## URL notes

- Pages serves extensionless URLs, so `bsh.html` answers at `/bsh` and
  `projects/<name>.html` at `/projects/<name>`.
- `/bot-stops-here.html` and `/projects/ai-diligence-review-pattern` are
  client-side redirect pages to `/bsh`. `/sky/` redirects to
  `sky.joshdavidoff.com`.
- There is no server-side Content-Security-Policy any more; the old nginx CSP
  went with the droplet vhost. If user input, auth, or form components are ever
  added, revisit whether inline scripts should go.

## Retired pages

`building/` and `stack/` are retired. Their nav links are removed and they are
excluded from deployment, so both return 404 on the live site. Their source was
removed from this repository before publication and is gitignored; the files stay
on disk so `register/bin/render.py` can regenerate them if `RENDER_TARGETS`
re-enables those outputs.

## Sky Window and the droplet

Sky Window runs at `sky.joshdavidoff.com` on the shared DigitalOcean droplet and
deploys from its own repository per its `DEPLOY.md`. This repository only
carries the `/sky/` redirect to it, and its source stays gitignored here.
Nothing about this site touches the droplet any more. The connection budget,
the deploy lock, and the per-run approval rules for droplet sessions are in the
workspace `AGENTS.md` and `infrastructure/`, and apply only to Sky Window work.
