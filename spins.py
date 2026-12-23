"""
triple j roster spin tracker
----------------------------
Pulls play logs from ABC's music play-history feed (the same data behind the
"recently played" lists on the triple j site), matches them against roster.csv,
keeps a running history in data/plays.json, writes docs/data.json for the
dashboard, and optionally emails a weekly summary.

Usage:
  python spins.py                 # fetch the last 2 days, update history + dashboard
  python spins.py --days 90       # backfill 90 days
  python spins.py --email         # also send the weekly email
  python spins.py --dry-run-email # print the email instead of sending it

Roster: read from the Google Sheet named in config.json ("roster_sheet") when set,
otherwise from roster.csv. A good sheet read is also saved to roster.csv as a backup.

Health check: if the feed looks broken (e.g. triple j returns far fewer plays than
normal) the run stops with an error, so GitHub emails you and nothing is overwritten.
"""

import argparse
import csv
import json
import os
import re
import smtplib
import sys
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).parent
API = "https://music.abcradio.net.au/api/v1/plays/search.json"
HISTORY = ROOT / "data" / "plays.json"
DASH_DATA = ROOT / "docs" / "data.json"
UNLISTED = ROOT / "data" / "unlisted.json"
ART_SOURCES = ROOT / "data" / "artwork_sources.json"   # "artist || track" -> cover image link (from the CM platform)
ART_DIR = ROOT / "docs" / "art"                        # small thumbnails served with the dashboard
ART_INDEX = ROOT / "docs" / "artwork.json"             # "artist || track" -> thumbnail path, read by the dashboard
ART_SIZE = 192   # spins by roster artists on tracks not in the roster
UNLISTED_KEEP_DAYS = 120
PAGE_SIZE = 100

CONFIG = json.loads((ROOT / "config.json").read_text())
TZ = ZoneInfo(CONFIG.get("timezone", "Australia/Melbourne"))
LABELS = CONFIG.get("station_labels", {})


# ---------------------------------------------------------------- matching

# Bracketed bits that don't change which song it is
NOISE_BRACKETS = re.compile(
    r"[\(\[][^\)\]]*\b(feat|ft|featuring|with|radio|edit|explicit|clean|single|version|mono|stereo)\b[^\)\]]*[\)\]]",
    re.I,
)
FEAT_TAIL = re.compile(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", re.I)


def norm(text: str) -> str:
    """Lowercase, strip accents/punctuation, unify '&'/'and'."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("&", " and ").replace("+", " and ")
    text = re.sub(r"[’'`]", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def norm_title(title: str) -> str:
    title = NOISE_BRACKETS.sub("", title or "")
    title = FEAT_TAIL.sub("", title)
    return norm(title)


def artist_matches(roster_artist: str, play_artists: list[str]) -> bool:
    target = norm(roster_artist)
    if not target:
        return False
    for name in play_artists:
        n = norm(name)
        if n == target:
            return True
        # handles credits logged as one string, e.g. "Lucky & Someone"
        if re.search(rf"(^| ){re.escape(target)}( |$)", n):
            return True
    return False


ROTATION_ADD_COLUMNS = ("rotation_add", "rotation_add_date", "rotation_added", "added_to_rotation", "add_date")
HAS_ROTATION_COLUMN = False


def parse_add_date(value: str, where: str) -> str:
    """Accepts 14/12/2026, 14/12/26, 2026-12-14 or 14 Dec 2026; returns YYYY-MM-DD or ''."""
    value = (value or "").strip()
    if not value:
        return ""
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    print(f"Warning: couldn't read the date '{value}' for {where}; use DD/MM/YYYY. Ignoring it.")
    return ""


ROSTER_SOURCE = "roster.csv"
WARNINGS: list[str] = []   # shown as a banner on the dashboard


def sheet_csv_url(url: str) -> str:
    """Turn a Google Sheet link into its CSV export address. 'Publish to web' CSV links pass through."""
    url = url.strip()
    if "output=csv" in url or "format=csv" in url or "tqx=out:csv" in url:
        return url
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", url)
    if not m:
        return url
    gid = re.search(r"[#&?]gid=(\d+)", url)
    return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv" + (f"&gid={gid.group(1)}" if gid else "")


def roster_text() -> str:
    """Roster CSV text: from the Google Sheet if configured and readable, else roster.csv."""
    global ROSTER_SOURCE
    url = (CONFIG.get("roster_sheet") or "").strip()
    local = (ROOT / "roster.csv").read_text(encoding="utf-8-sig") if (ROOT / "roster.csv").exists() else ""
    if not url:
        return local
    problem = ""
    try:
        r = requests.get(sheet_csv_url(url), timeout=30, headers={"User-Agent": "CM-spin-tracker/1.0"})
        r.raise_for_status()
        r.encoding = "utf-8"
        text = r.text.lstrip("\ufeff")
        head = text.splitlines()[0].lower() if text.strip() else ""
        if "<html" in text[:500].lower():
            problem = "Google returned a sign-in page. Set the sheet's sharing to 'Anyone with the link: Viewer'."
        elif "artist" not in head or not any(k in head for k in ("track", "song", "title")):
            problem = "the first row needs 'artist' and 'track' column headings."
        else:
            ROSTER_SOURCE = "Google Sheet"
            if text.strip() != local.strip():
                (ROOT / "roster.csv").write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
                print("Roster: saved the Google Sheet's contents to roster.csv")
            return text
    except requests.RequestException as e:
        problem = f"couldn't reach it ({e.__class__.__name__})."
    msg = f"Couldn't read the roster Google Sheet: {problem} Using the last saved roster.csv instead."
    print("Warning: " + msg)
    WARNINGS.append(msg)
    return local


WATCH_ARTISTS: dict[str, str] = {}   # artist-only roster rows: every track by them shows as "other tracks"
EXCLUDED: set[tuple[str, str]] = set()   # (artist, title) marked "exclude": never counted or listed
EXCLUDE_YES = {"yes", "y", "true", "x", "1", "exclude", "excluded"}


def is_excluded(artist: str, track: str) -> bool:
    return (norm(artist), norm_title(track)) in EXCLUDED


def load_roster() -> list[dict]:
    """Roster columns: artist, track, and optionally rotation_add (date the track was added to
    rotation; leave blank for spot plays) and group. Header names are case-insensitive.
    A row with an artist but no track watches that artist: all their spins appear under
    "Other tracks by roster artists" on the dashboard until specific tracks are added.
    An optional "exclude" column (yes/x) marks a track that is never counted or listed anywhere,
    e.g. a collaboration released by another label; spins already saved for it are removed."""
    global HAS_ROTATION_COLUMN
    WATCH_ARTISTS.clear()
    EXCLUDED.clear()
    rows = []
    import io
    with io.StringIO(roster_text(), newline="") as f:
        reader = csv.DictReader(f)
        canon = lambda h: re.sub(r"[^a-z0-9]+", "_", (h or "").strip().lower()).strip("_")
        cols = {canon(h): h for h in (reader.fieldnames or [])}
        col = lambda *names: next((cols[n] for n in names if n in cols), None)
        c_artist, c_track = col("artist"), col("track", "song", "songtitle", "song_title", "title")
        c_group, c_add = col("group"), col(*ROTATION_ADD_COLUMNS)
        c_ex = col("exclude", "excluded", "ignore", "skip")
        c_fp = col("first_play", "firstplay", "first_play_date", "triple_j_first_play")
        c_art = col("artwork", "artwork_url", "cover", "cover_url", "art")
        HAS_ROTATION_COLUMN = c_add is not None
        for r in reader:
            artist = (r.get(c_artist) or "").strip() if c_artist else ""
            track = (r.get(c_track) or "").strip() if c_track else ""
            if artist and track and c_ex and (r.get(c_ex) or "").strip().lower() in EXCLUDE_YES:
                EXCLUDED.add((norm(artist), norm_title(track)))
                continue
            if artist and not track:
                WATCH_ARTISTS[norm(artist)] = artist
            if artist and track:
                row = {"artist": artist, "track": track, "group": (r.get(c_group) or "").strip() if c_group else "",
                       "key": norm_title(track)}
                if c_add:
                    row["rotation_add"] = parse_add_date(r.get(c_add), f"{artist} – {track}")
                art = (r.get(c_art) or "").strip() if c_art else ""
                if art.startswith("http"):
                    row["artwork"] = art
                fp = (r.get(c_fp) or "").strip() if c_fp else ""
                if fp:
                    # official triple j First Play: a date, or yes/x if the date isn't known
                    row["first_play"] = "yes" if fp.lower() in EXCLUDE_YES else parse_add_date(fp, f"{artist} – {track} (first_play)")
                rows.append(row)
    return rows


# ---------------------------------------------------------------- fetching

def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def fetch_window(station: str, start: datetime, end: datetime) -> list[dict]:
    items, offset = [], 0
    while True:
        params = {"station": station, "from": iso(start), "to": iso(end),
                  "limit": PAGE_SIZE, "offset": offset, "page": 0}
        for attempt in range(4):
            try:
                r = requests.get(API, params=params, timeout=30,
                                 headers={"User-Agent": "CM-spin-tracker/1.0"})
                r.raise_for_status()
                data = r.json()
                break
            except (requests.RequestException, ValueError) as e:
                if attempt == 3:
                    raise RuntimeError(f"ABC feed failed for {station} {params['from']}: {e}")
                time.sleep(2 ** attempt * 2)
        batch = data.get("items") or []
        items.extend(batch)
        offset += len(batch)
        total = data.get("total")
        if not batch or (total is not None and offset >= total) or (total is None and len(batch) < PAGE_SIZE):
            return items
        time.sleep(0.25)


WINDOW_HOURS = 3  # ~45 plays per window on triple j, well under one 100-play page


def fetch_plays(station: str, days: int) -> list[dict]:
    """Fetch in short windows so completeness never depends on deep paging."""
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    out, seen = [], set()
    t = start
    while t < end:
        t2 = min(t + timedelta(hours=WINDOW_HOURS), end)
        for it in fetch_window(station, t, t2):
            k = (it.get("played_time"), (it.get("recording") or {}).get("title"))
            if k not in seen:  # windows can share a boundary play
                seen.add(k)
                out.append(it)
        t = t2
    return out


def find_report(items: list[dict], station: str, text: str, roster: list[dict]) -> None:
    """Print every play whose artist or title contains `text`, matched or not."""
    target = norm(text)
    rows = []
    for it in items:
        rec = it.get("recording") or {}
        artists, title = play_artists(it), rec.get("title") or ""
        if target and target in norm(" ".join(artists) + " " + title) and it.get("played_time"):
            when = datetime.fromisoformat(it["played_time"].replace("Z", "+00:00")).astimezone(TZ)
            counted = bool(match_plays([it], station, roster))
            rows.append((when, f"{when:%a %d %b %Y %H:%M}  {', '.join(artists)} – {title}  "
                               f"[{'COUNTED' if counted else 'NOT on roster / not matched'}]"))
    print(f"\n--- {LABELS.get(station, station)}: {len(rows)} plays containing '{text}' ---")
    for _, line in sorted(rows):
        print("  " + line)


def play_artists(item: dict) -> list[str]:
    rec = item.get("recording") or {}
    names = [a.get("name", "") for a in rec.get("artists") or []]
    if not names:  # sometimes artists only live on the release
        rel = item.get("release") or ((rec.get("releases") or [None])[0]) or {}
        names = [a.get("name", "") for a in rel.get("artists") or []]
    return [n for n in names if n]


def match_plays(items: list[dict], station: str, roster: list[dict]) -> list[dict]:
    by_title: dict[str, list[dict]] = {}
    for r in roster:
        by_title.setdefault(r["key"], []).append(r)
    hits = []
    for it in items:
        rec = it.get("recording") or {}
        title = rec.get("title") or ""
        candidates = by_title.get(norm_title(title))
        if not candidates or not it.get("played_time"):
            continue
        artists = play_artists(it)
        for r in candidates:
            if artist_matches(r["artist"], artists):
                hits.append({
                    "station": it.get("service_id") or station,
                    "played_time": datetime.fromisoformat(
                        it["played_time"].replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(),
                    "artist": r["artist"],
                    "track": r["track"],
                    "logged_as": f"{', '.join(artists)} – {title}",
                })
                break
    return hits


CREDIT_SPLIT = re.compile(r"\s*(?:,|&|\+|/|\bx\b|\bvs\.?\b|\bfeat\.?|\bft\.?|\bfeaturing\b|\bwith\b)\s*", re.I)


def roster_artist_for(play_artist_names: list[str], roster_artists: dict[str, str]) -> str | None:
    """Strict artist match for unlisted tracks: a credited name must equal a roster artist exactly
    (after normalising), so 'Lucky Daye' never counts as 'Lucky'."""
    for name in play_artist_names:
        for part in [name] + CREDIT_SPLIT.split(name):
            hit = roster_artists.get(norm(part))
            if hit:
                return hit
    return None


def find_unlisted(items: list[dict], station: str, roster: list[dict]) -> list[dict]:
    """Plays by a roster artist of a title that isn't on the roster."""
    roster_artists = {**WATCH_ARTISTS, **{norm(r["artist"]): r["artist"] for r in roster}}
    listed = {(norm(r["artist"]), r["key"]) for r in roster}
    out = []
    for it in items:
        rec = it.get("recording") or {}
        title = (rec.get("title") or "").strip()
        if not title or not it.get("played_time"):
            continue
        names = play_artists(it)
        artist = roster_artist_for(names, roster_artists)
        if not artist or (norm(artist), norm_title(title)) in listed or is_excluded(artist, title):
            continue
        if match_plays([it], station, roster):   # already counted under a roster track
            continue
        out.append({
            "station": it.get("service_id") or station,
            "played_time": datetime.fromisoformat(it["played_time"].replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(),
            "artist": artist,
            "track": title,
            "logged_as": f"{', '.join(names)} – {title}",
        })
    return out


def update_unlisted(new: list[dict], roster: list[dict]) -> tuple[list[dict], list[dict]]:
    """Merge new unlisted plays into data/unlisted.json, drop old ones, and move any whose track has
    since been added to the roster into the main play history. Returns (still_unlisted, promoted)."""
    old = json.loads(UNLISTED.read_text()) if UNLISTED.exists() else []
    seen = {play_id(p): p for p in old}
    for p in new:
        seen.setdefault(play_id(p), p)
    cutoff = datetime.now(timezone.utc) - timedelta(days=UNLISTED_KEEP_DAYS)
    by_key = {(norm(r["artist"]), r["key"]): r for r in roster}
    keep, promoted = [], []
    for p in sorted(seen.values(), key=lambda p: p["played_time"]):
        if is_excluded(p["artist"], p["track"]):
            continue
        r = by_key.get((norm(p["artist"]), norm_title(p["track"])))
        if r:
            promoted.append({**p, "artist": r["artist"], "track": r["track"]})
        elif datetime.fromisoformat(p["played_time"]) >= cutoff:
            keep.append(p)
    UNLISTED.parent.mkdir(exist_ok=True)
    UNLISTED.write_text(json.dumps(keep, indent=1, ensure_ascii=False))
    if promoted:
        print(f"Unlisted: {len(promoted)} earlier spins now counted under newly added roster tracks")
    print(f"Unlisted: {len(keep)} spins by roster artists on tracks not in the roster (last {UNLISTED_KEEP_DAYS} days)")
    return keep, promoted


# ---------------------------------------------------------------- artwork

def update_artwork(roster: list[dict]) -> None:
    """Make small square thumbnails of each tracked release's cover, once per cover.
    Sources: data/artwork_sources.json, plus an optional 'artwork' column in the roster (a link)."""
    import hashlib, io
    try:
        from PIL import Image
    except ImportError:
        print("Artwork: Pillow not installed, skipping")
        return
    sources = json.loads(ART_SOURCES.read_text()) if ART_SOURCES.exists() else {}
    for r in roster:
        if r.get("artwork"):
            sources[f"{r['artist']} || {r['track']}"] = r["artwork"]
    keys = {f"{r['artist']} || {r['track']}" for r in roster}
    ART_DIR.mkdir(parents=True, exist_ok=True)
    index, made, failed = {}, 0, []
    for k, url in sorted(sources.items()):
        if k not in keys or not url:
            continue
        h = hashlib.sha1(url.encode()).hexdigest()[:10]
        rel = f"art/{h}.jpg"
        path = ROOT / "docs" / rel
        if not path.exists():
            try:
                resp = requests.get(url, timeout=60, headers={"User-Agent": "CM-spin-tracker/1.0"})
                resp.raise_for_status()
                im = Image.open(io.BytesIO(resp.content))
                im = im.convert("RGB")
                w, ht = im.size
                side = min(w, ht)
                im = im.crop(((w - side) // 2, (ht - side) // 2, (w + side) // 2, (ht + side) // 2))
                im = im.resize((ART_SIZE, ART_SIZE), Image.LANCZOS)
                im.save(path, "JPEG", quality=82, optimize=True, progressive=True)
                made += 1
            except Exception as e:  # a missing cover never stops the sweep
                failed.append(f"{k} ({e.__class__.__name__})")
                continue
        index[k] = rel
    # remove thumbnails no longer used
    used = {ROOT / "docs" / v for v in index.values()}
    for f in ART_DIR.glob("*.jpg"):
        if f not in used:
            f.unlink()
    ART_INDEX.write_text(json.dumps(index, indent=1, ensure_ascii=False))
    print(f"Artwork: {len(index)} covers ({made} new)" + (f"; couldn't fetch {len(failed)}: " + "; ".join(failed) if failed else ""))


# ---------------------------------------------------------------- health check

def health_problems(scanned: dict[str, int], days: int) -> list[str]:
    """Reasons to believe the feed is broken. Thresholds can be changed in config.json ("health")."""
    h = {"triplej_min_per_day": 150, "min_plays_per_station": 1, **(CONFIG.get("health") or {})}
    out = []
    for st, n in scanned.items():
        if n < h["min_plays_per_station"]:
            out.append(f"{LABELS.get(st, st)} returned no plays at all over {days} day(s).")
    tj = scanned.get("triplej")
    if tj is not None and days >= 1 and tj / days < h["triplej_min_per_day"]:
        out.append(f"triple j returned only {tj / days:.0f} plays a day (normally 300+; the alarm is set "
                   f"below {h['triplej_min_per_day']}).")
    return out


# ---------------------------------------------------------------- storage

def play_id(p: dict) -> str:
    return f"{p['station']}|{p['played_time']}|{norm_title(p['track'])}"


def merge_history(new: list[dict]) -> list[dict]:
    old = json.loads(HISTORY.read_text()) if HISTORY.exists() else []
    seen = {play_id(p): p for p in old}
    added = 0
    for p in new:
        if play_id(p) not in seen:
            seen[play_id(p)] = p
            added += 1
    plays = sorted(seen.values(), key=lambda p: p["played_time"])
    before = len(plays)
    plays = [p for p in plays if not is_excluded(p["artist"], p["track"])]
    if before != len(plays):
        print(f"History: removed {before - len(plays)} spins of excluded tracks")
    HISTORY.parent.mkdir(exist_ok=True)
    HISTORY.write_text(json.dumps(plays, indent=1, ensure_ascii=False))
    print(f"History: {len(plays)} plays ({added} new)")
    return plays


def write_dashboard_data(plays: list[dict], roster: list[dict], fetched_from: datetime | None,
                         unlisted: list[dict] | None = None) -> None:
    """tracking_since = earliest moment the feed has been scanned, kept across runs,
    so the dashboard knows when a 'previous period' comparison is complete."""
    since = []
    if DASH_DATA.exists():
        try:
            old = json.loads(DASH_DATA.read_text()).get("tracking_since")
            if old:
                since.append(datetime.fromisoformat(old))
        except ValueError:
            pass
    if fetched_from:
        since.append(fetched_from)
    if plays:
        since.append(datetime.fromisoformat(plays[0]["played_time"]))
    DASH_DATA.parent.mkdir(exist_ok=True)
    DASH_DATA.write_text(json.dumps({
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tracking_since": min(since).isoformat() if since else None,
        "timezone": CONFIG.get("timezone"),
        "stations": CONFIG["stations"],
        "station_labels": LABELS,
        "roster": [{"artist": r["artist"], "track": r["track"], "group": r["group"],
                    **({"rotation_add": r.get("rotation_add", "")} if HAS_ROTATION_COLUMN else {}),
                    **({"first_play": r["first_play"]} if r.get("first_play") else {})} for r in roster],
        "roster_sheet_url": (CONFIG.get("roster_sheet") or "").strip(),
        "plays": plays,
        "unlisted": unlisted if unlisted is not None else (json.loads(UNLISTED.read_text()) if UNLISTED.exists() else []),
        "unlisted_since": unlisted_since(),
        "roster_source": ROSTER_SOURCE,
        "watch_artists": sorted(WATCH_ARTISTS.values(), key=str.lower),
        "warnings": WARNINGS,
    }, ensure_ascii=False))


def unlisted_since() -> str | None:
    """When unlisted-track watching began (kept in data.json across runs)."""
    if DASH_DATA.exists():
        try:
            v = json.loads(DASH_DATA.read_text()).get("unlisted_since")
            if v:
                return v
        except ValueError:
            pass
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------- email

def weekly_summary(plays: list[dict], roster: list[dict]):
    days = CONFIG.get("report_days", 7)
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=days)
    recent = [p for p in plays if datetime.fromisoformat(p["played_time"]) >= start]
    rows = []
    for r in roster:
        mine = [p for p in recent if p["artist"] == r["artist"] and p["track"] == r["track"]]
        per = {s: sum(1 for p in mine if p["station"] == s) for s in CONFIG["stations"]}
        last = max((p["played_time"] for p in plays
                    if p["artist"] == r["artist"] and p["track"] == r["track"]), default=None)
        rows.append({**r, "per": per, "total": len(mine), "last": last})
    rows.sort(key=lambda x: (-x["total"], x["artist"].lower()))
    return start, now, rows


def fmt_local(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    return datetime.fromisoformat(iso_str).astimezone(TZ).strftime("%a %-d %b, %-I:%M%p").replace("AM", "am").replace("PM", "pm")


def build_email(plays, roster):
    start, end, rows = weekly_summary(plays, roster)
    period = f"{start.astimezone(TZ):%-d %b} – {end.astimezone(TZ):%-d %b %Y}"
    played = [r for r in rows if r["total"]]
    silent = [r for r in rows if not r["total"]]
    stations = CONFIG["stations"]
    dash = os.environ.get("DASHBOARD_URL", "")

    th = "".join(f'<th style="padding:6px 10px;text-align:right">{escape(LABELS.get(s, s))}</th>' for s in stations)
    body_rows = ""
    for r in played:
        cells = "".join(f'<td style="padding:6px 10px;text-align:right">{r["per"][s] or ""}</td>' for s in stations)
        body_rows += (f'<tr style="border-top:1px solid #ddd"><td style="padding:6px 10px">{escape(r["artist"])}</td>'
                      f'<td style="padding:6px 10px">{escape(r["track"])}</td>{cells}'
                      f'<td style="padding:6px 10px;text-align:right"><b>{r["total"]}</b></td>'
                      f'<td style="padding:6px 10px;color:#666">{fmt_local(r["last"])}</td></tr>')
    table = (f'<table style="border-collapse:collapse;font-size:14px"><tr style="color:#555">'
             f'<th style="padding:6px 10px;text-align:left">Artist</th><th style="padding:6px 10px;text-align:left">Track</th>'
             f'{th}<th style="padding:6px 10px;text-align:right">Total</th><th style="padding:6px 10px;text-align:left">Last spin</th></tr>'
             f'{body_rows}</table>') if played else "<p>No roster spins logged this week.</p>"
    silent_html = ("<p style='color:#666;font-size:13px'><b>No spins this week:</b> "
                   + escape("; ".join(f"{r['artist']} – {r['track']}" for r in silent)) + "</p>") if silent else ""
    dash_html = f'<p><a href="{escape(dash)}">Open the dashboard</a> for the full play log.</p>' if dash else ""
    note = ("<p style='color:#888;font-size:12px'>Source: ABC play-history feed. Plays aired off vinyl/CD "
            "(mostly late-night specialist shows) may not be logged.</p>")
    html = (f"<div style='font-family:Arial,sans-serif;color:#222'><h2 style='margin:0 0 4px'>Roster radio spins</h2>"
            f"<p style='margin:0 0 16px;color:#555'>{period} · {sum(r['total'] for r in rows)} spins across "
            f"{len(played)} tracks</p>{table}{silent_html}{dash_html}{note}</div>")

    text_lines = [f"Roster radio spins, {period}", ""]
    for r in played:
        split = ", ".join(f"{LABELS.get(s, s)} {r['per'][s]}" for s in stations if r["per"][s])
        text_lines.append(f"{r['artist']} – {r['track']}: {r['total']} ({split}); last {fmt_local(r['last'])}")
    if not played:
        text_lines.append("No roster spins logged this week.")
    if dash:
        text_lines += ["", f"Dashboard: {dash}"]
    subject = f"Radio spins: {len(played)} roster tracks, {sum(r['total'] for r in rows)} spins ({period})"
    return subject, html, "\n".join(text_lines)


def send_email(subject, html, text):
    to = [a.strip() for a in os.environ.get("EMAIL_TO", "").split(",") if a.strip()]
    if not to:
        sys.exit("EMAIL_TO is not set")
    sender = os.environ.get("EMAIL_FROM") or os.environ["SMTP_USER"]
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, sender, ", ".join(to)
    msg.attach(MIMEText(text, "plain", "utf-8"))
    msg.attach(MIMEText(html, "html", "utf-8"))
    host, port = os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=30) as s:
        s.starttls()
        s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        s.sendmail(sender, to, msg.as_string())
    print(f"Email sent to {len(to)} recipient(s)")


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=2, help="how many days back to fetch")
    ap.add_argument("--email", action="store_true")
    ap.add_argument("--dry-run-email", action="store_true")
    ap.add_argument("--skip-fetch", action="store_true", help="rebuild outputs from saved history only")
    ap.add_argument("--find", default="", help="list every play whose artist/title contains this text")
    args = ap.parse_args()

    roster = load_roster()
    print(f"Roster: {len(roster)} tracks")
    new, new_unlisted, scanned = [], [], {}
    if not args.skip_fetch:
        for st in CONFIG["stations"]:
            items = fetch_plays(st, args.days)
            hits = match_plays(items, st, roster)
            extra = find_unlisted(items, st, roster)
            scanned[st] = len(items)
            print(f"{LABELS.get(st, st)}: scanned {len(items)} plays over {args.days} days "
                  f"(~{len(items) / max(args.days, 1):.0f}/day), {len(hits)} roster spins, "
                  f"{len(extra)} by roster artists on unlisted tracks")
            if args.find:
                find_report(items, st, args.find, roster)
            new.extend(hits)
            new_unlisted.extend(extra)
            del items
        problems = health_problems(scanned, args.days)
        if problems:
            print("\nHEALTH CHECK FAILED: the ABC feed looks broken or incomplete, so nothing was saved.")
            for p in problems:
                print("  - " + p)
            print("If this keeps happening, the feed may have changed. The dashboard will show a warning "
                  "once its data is more than 36 hours old.")
            sys.exit(1)
    unlisted, promoted = update_unlisted(new_unlisted, roster)
    plays = merge_history(new + promoted)
    fetched_from = None if args.skip_fetch else datetime.now(timezone.utc) - timedelta(days=args.days)
    write_dashboard_data(plays, roster, fetched_from, unlisted)
    update_artwork(roster)

    if args.email or args.dry_run_email:
        subject, html, text = build_email(plays, roster)
        if args.dry_run_email:
            print(subject, "\n", text)
        else:
            send_email(subject, html, text)


if __name__ == "__main__":
    main()
