# Roster radio spin tracker

Counts spins of Community Music roster tracks on triple j, Double J, triple j Unearthed and ABC Country, using ABC's play-history feed (the same log behind the "recently played" lists on the ABC station sites).

- **Daily** (around 6am Melbourne): collects the last two days of plays and updates the dashboard.
- **Dashboard**: open any time; filter by 7 / 28 / 90 days, by station, or by artist; click a track to see every spin with date and time.
- **Rotation watch**: the panel at the top of the dashboard labels every track by its triple j rotation (New add, Building, High / Medium / Light rotation, Occasional, Stepping down, Overnight only, Off air) and flags changes worth acting on: spins dropping, lost its daytime slots, prime-time share falling, down from its peak, gone quiet, plus good news (new adds, crossovers from Unearthed, building, first prime-time spin, back on air). Status badges also appear next to each track and in the airplay report. Click an alert to jump to the track.
- **Airplay report**: the purple *Airplay report* button (or *Airplay report for this track* inside an expanded track) builds a Community Music–branded A4 report for the whole roster, chosen artists or chosen tracks, over 7 / 14 / 21 / 28 / 42 / 56 / 90 days, all time or custom dates. It breaks spins down by daypart (weekday prime time, evenings & weekends, overnight), shows when they landed by day and hour, the trend, a per-track table and the full spin log. Use *Save as PDF* or *Download CSV* at the top of the report. Report links can be shared or bookmarked; any number of days works in the link, e.g. `report.html?days=35`.
- **Other tracks by roster artists**: spins of tracks by a roster artist that aren't in the roster yet (a new single, a B-side) are listed in their own panel below the main table, so nothing slips past. Only exact artist names count. Add the track to the roster and its spins from the last 120 days are counted at the next sweep, no backfill needed.
- **Shareable views**: the dashboard keeps its period, grouping, stations, search and open tracks in the address, so *Copy link to this view* (or the browser address) opens straight onto what you were looking at.
- **Health check**: if the ABC feed looks broken (triple j returning far fewer plays than normal, or a station returning none), the daily run stops with an error so GitHub emails you, and nothing is saved. The dashboard also shows a warning if its data is more than 36 hours old. Thresholds are under `health` in `config.json`.

## One-time setup (about 20 minutes)

1. **Create a GitHub repo** (public is fine) and upload everything in this folder, including the hidden `.github` folder.
2. **Turn on the dashboard**: repo **Settings → Pages → Build and deployment**, set Source to *Deploy from a branch*, branch `main`, folder `/docs`. GitHub shows the URL (something like `https://<account>.github.io/<repo>/`).
3. **Add the dashboard URL for the email**: **Settings → Secrets and variables → Actions → Variables**, add `DASHBOARD_URL`.
4. **Add the email settings** under **Secrets** (same page):

   | Secret | Example |
   |---|---|
   | `SMTP_HOST` | `smtp.office365.com` or `smtp.gmail.com` |
   | `SMTP_PORT` | `587` |
   | `SMTP_USER` | the sending mailbox |
   | `SMTP_PASSWORD` | its password or app password |
   | `EMAIL_FROM` | usually the same as `SMTP_USER` |
   | `EMAIL_TO` | comma-separated list, e.g. `nathan@…, james@…` |

   If you send from a Microsoft 365 mailbox, IT may need to enable "Authenticated SMTP" for it. A dedicated Gmail account with an [app password](https://support.google.com/accounts/answer/185833) is the quickest alternative.
5. **Backfill**: **Actions → Radio spin sweep → Run workflow**, set days to `90`, tick *Send the summary email* to test delivery.

## Day to day

- **Add or remove tracks**: edit the roster Google Sheet ("CM radio spin tracker roster", linked as `roster_sheet` in `config.json`). Columns: `artist`, `track`, `rotation_add` and optionally `group`, with artist and track spelled as they appear on the release. A row with an artist but no track watches that artist: all their spins show under *Other tracks by roster artists* until you add specific tracks. To leave a track out completely (for example a collaboration released by another label), keep its row and put `yes` in the `exclude` column: it's never counted or listed, and any spins already saved for it are removed at the next run. The sheet must be shared as *Anyone with the link: Viewer* so the daily run can read it. Each run saves a copy to `roster.csv`; if the sheet can't be read, the run uses that copy and the dashboard shows a warning. To go back to editing `roster.csv` directly, remove `roster_sheet` from `config.json`.
- **Artwork**: each tracked song shows its release cover, taken from the Community Music platform. Cover links live in `data/artwork_sources.json` ("artist || track": link); the daily run downloads each new cover once and saves a small thumbnail in `docs/art`. To add or change one, either edit that file or put the cover's link in an `artwork` column in the roster Sheet.
- **Official First Plays**: a spin on triple j isn't a First Play. When a track is premiered as an official First Play on one of triple j's shows, put the date in the roster's `first_play` column (DD/MM/YYYY, or `yes` if you don't know the date). Only those tracks get the *First Play* badge and alert, for two weeks from that date. The dashboard's *Edit roster* button opens the Sheet.
- **Rotation adds vs spot plays**: put the date a track was added to triple j rotation in `rotation_add` (DD/MM/YYYY, e.g. `02/11/2026`) and leave it blank for tracks that aren't on rotation. Tracks with a date get rotation statuses and alerts (New add, High / Medium / Light rotation, Stepping down, etc.); tracks without one show as New on air, Spot plays or No recent plays, with alerts for a track's or artist's first triple j spin. Take add dates from the weekly radio adds in the #unified_crossteam_updatez Slack channel: use full rotation adds (or “added to rotation on triple j”), not spot adds or Unearthed-only adds. Changes show up after the next sweep (daily, or Actions → Run workflow). Without a `rotation_add` column, every track is treated as on rotation. Small differences (capitals, "feat.", "(Radio Edit)", "&" vs "and") are handled automatically; remixes are counted separately unless you list the remix title.
- **Change recipients**: update the `EMAIL_TO` secret.
- **Run a sweep now**: Actions → Run workflow.
- **Change stations**: edit `stations` in `config.json` (known IDs: `triplej`, `doublej`, `unearthed`, `country`).

## Notes

- The dashboard page carries a `noindex` tag so search engines won't list it. Anyone with the link can still open it, and the repo itself is visible on GitHub if public.
- The ABC feed isn't an official public API and could change. If a sweep fails, the Actions tab shows the error and nothing is overwritten.
- Plays aired off vinyl or CD (mostly late-night specialist shows) may not be logged by ABC, so treat counts as a floor.
- History is kept in `data/plays.json` from the day you start, so trends build up over time.
- Dayparts and rotation rules live in `docs/airplay-core.js`, shared by the dashboard and the report. Daypart hours are clock-based and named after triple j's weekday shows; edit `DAYPARTS` if the schedule changes, and `ROTATION` to adjust thresholds (e.g. what counts as high rotation) or the station rotation is judged on.
