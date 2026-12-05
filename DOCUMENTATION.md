# F1 Unleashed — Documentation

A Formula 1 live-timing and replay application with synchronised audio commentary, multi-source analysis, and per-session deep dives.

**First Release**: 1.0.0 "Monte Carlo", 7 June 2026 — it marks the day of the 2026 Monaco Grand Prix; McLaren's 1000th Grand Prix start; and the 60th anniversary of Mclaren's first-ever Formula 1 race, the 1966 Monaco Grand Prix.

**Current release**: 2.1.0 "Madrid special livery", 2026-09-12. See [Release history](#release-history).

The server listens on port **1950**, an homage to the first F1 World Championship.

This document describes what the application does and how it's structured. For install
instructions see [README.md](README.md). For an end-user walkthrough, the in-app **user
guide** (served at `/help`, split into the main window + one page per session type) is the
place to start.

> **Disclaimer**: F1Unleashed is an unofficial, non-commercial project. It is not associated with, endorsed by, or affiliated with Formula 1, Formula One Licensing B.V., Formula One Management, or the FIA. It is a personal project, to improve my own experience while watching Formula 1, and is not intended to infringe on any organisation's copyright or trademarks.

>F1, FORMULA 1, FORMULA ONE, GRAND PRIX and related marks are trademarks of Formula One Licensing B.V. Team, driver, sponsor, and tyre-supplier (e.g. Pirelli) names and marks belong to their respective owners; they are used here only descriptively.

This project is intended for personal and educational use only, and solely by persons legally allowed to stream and download live timing data and Formula 1 TV coverage.

While Formula 1's timing data is publicly available (with some limitations), it's still protected by copyright and its distribution is almost certainly a violation of copyright law in most jurisdictions.

Distribution of the processed data is therefore not allowed. Streaming of the client UI to others is not permitted. Sharing of formula1.com credentials is a violation of Formula 1's usage policy. 


## Contents

- [What it does](#what-it-does)
- [Installation & first-run configuration](#installation--first-run-configuration)
- [The interface](#the-interface)
- [Data stream + visuals](#data-stream--visuals)
- [Track map](#track-map)
- [Audio stream](#audio-stream)
- [Team radio](#team-radio)
- [Status footer + data-health monitor](#status-footer--data-health-monitor)
- [Weather — current conditions + forecast](#weather--current-conditions--forecast)
- [Publisher data and access keys](#publisher-data-and-access-keys)
- [Sync to a TV broadcast](#sync-to-a-tv-broadcast)
- [Login process](#login-process)
- [Settings](#settings)
- [Client performance metrics](#client-performance-metrics)
- [Caching](#caching)
- [Replays vs live](#replays-vs-live)
- [Architecture](#architecture)
- [Power-user & developer notes](#power-user--developer-notes)
- [Release history](#release-history)
- [Future developments](#future-developments)

---


## What it does

F1Unleashed connects to the F1 SignalR feed (live) or replays cached session data (historic), runs pre-processing on the raw timing stream, and visualises everything in a browser. It captures broadcast audio in parallel, aligns it to the data stream, and ships a session-aware UI tuned per session type (Practice / Qualifying / Race).

Lap classification (PUSH / SLOW / OUT / PIT / STOP / CHECKERED) is derived from telemetry and lap-time deltas — a lap is SLOW when, up to 90% of the way round the lap, its elapsed-to-here is both >10% over **and** at least 2 s slower than the reference lap to the same point. Race laps also receive PIT / OUT / STOP / CHECKERED labels; only timed (green) race laps are left unlabelled.

---

## Installation & first-run configuration

### Requirements

Two ways to run it — Docker (recommended, cross-platform) or native Python (Mac/Linux only):

- **Docker** — [Docker](https://www.docker.com/products/docker-desktop/) is the only host
  requirement; Python 3.13 and `ffmpeg`/`ffprobe` are bundled in the image.
- **Native Python (Mac/Linux only, no Windows path)** — Python 3.13 (a venv is recommended)
  and `ffmpeg` + `ffprobe` on the `PATH` (commentary HLS capture + duration probing).

Either way:
- A **formula1.com subscription** for live sessions and premium audio/telemetry (downloading
  historic timing data may work without one).
- A modern browser — **Firefox** is the reference; others should work. **Hardware
  acceleration must be on** in the browser: with it off, animations drop to about 1 frame per
  second or lower and the UI is very choppy. This is expected, not a bug. It is on by default;
  if you have turned it off, turn it back on (Firefox: Settings > General > Performance >
  "Use hardware acceleration when available"; Chrome: Settings > System > "Use graphics
  acceleration when available").
- macOS is the most-tested platform; Linux is expected to work the same way (both Docker and
  native). Windows: Docker only.

### Installation

#### Option A: Docker (recommended — Mac/Linux/Windows)

Requires [Docker](https://www.docker.com/products/docker-desktop/).

**Mac/Linux:**

```bash
git clone https://github.com/nelsonsousa/f1-unleashed.git f1unleashed && cd f1unleashed
./docker-run.sh install
./docker-run.sh start
```

**Windows:**

```powershell
git clone https://github.com/nelsonsousa/f1-unleashed.git f1unleashed
cd f1unleashed
.\docker-run.ps1 install
.\docker-run.ps1 start
```

#### Option B: Native Python (Mac/Linux only, no Docker)

Not available on Windows — use Docker above instead.

```bash
git clone https://github.com/nelsonsousa/f1-unleashed.git f1unleashed && cd f1unleashed
./f1unleashed.sh install
./f1unleashed.sh start
```

#### Open the application

In your browser go to `http://localhost:1950` 

#### Environment variables

Copy `instance.env.example` to `instance.env`. Edit the file to change the location of the working directory and port.

By default the server listens on port 1950 and the working directory is OS dependent.

Log files (`app.log`, `server.log`, `login.log`) are written to `F1UNLEASHED_DATA_HOME/log` by default, or to the folder named by `F1UNLEASHED_LOG_HOME`. `app.log` rotates at 10 MB keeping 5 files. `server.log` (the process output of `f1unleashed.sh start`) is rotated at each start when it is over 10 MB, keeping 5 files (`server.log.1` to `server.log.5`). `login.log` (the stand-alone `python -m app.cli.login`) follows the same folder, and the CLI still prints to the terminal if the folder cannot be written. In Docker the default is `/f1unleashed-data/log`, inside the data volume.

`F1UNLEASHED_LOG_LEVEL` sets how much the server writes: `error`, `warning`, `normal`, `verbose` or `debug`. When unset the app uses `error` and the data service (DS) uses `warning`. It is read at start from the environment or `instance.env`, so restart to change it; it is not in the settings dialog. An unknown value means `normal` and one warning line.

| Level | Written |
|---|---|
| `error` | errors, tracebacks |
| `warning` | the above, plus warnings |
| `normal` | the above, plus session, connection and build lifecycle |
| `verbose` | the above, plus per-operation detail (seek timing, client restore sizes, flush decisions, reconnect decisions, send failures) and the web server access log (one line per request) |
| `debug` | the above, plus periodic summaries (processing rate and queue depth, broadcast frames per second, SignalR messages per topic) |

`F1UNLEASHED_CLIENT_LOG_LEVEL` sets the same five levels for the browser console; when empty it follows `F1UNLEASHED_LOG_LEVEL`. One browser can override it by running `localStorage.f1LogLevel = 'debug'` in the developer console and reloading (`delete localStorage.f1LogLevel` undoes it). Debug lines appear only when the console shows its `Verbose` level. Browser logs stay in the browser.

Every failure to parse a circuit map PDF (including its download and the map build from received track data) is logged at `error` and, when `ntfy.webhookUrl` is set, sent to that topic once per distinct failure until the next restart.

`docker-run.sh` does not forward the two variables; pass them with `docker run -e F1UNLEASHED_LOG_LEVEL=verbose ...`.

`HOST` sets the address the native server binds to. The default is `127.0.0.1`, so only this machine can connect. To reach the app from another device on your network, set `HOST=0.0.0.0` **and** add the name or address you type in that device's browser to `F1UNLEASHED_ALLOWED_HOSTS`; set both, or that device gets a `400` whose message names `F1UNLEASHED_ALLOWED_HOSTS` (the server log also warns once per refused host).

`F1UNLEASHED_ALLOWED_HOSTS` is a comma-separated list of extra host names or IP addresses the server answers to, in addition to `localhost` and `127.0.0.1`, for example `F1UNLEASHED_ALLOWED_HOSTS=192.168.1.20,f1.example.com`. Ports are ignored (the entry matches on any port); write IPv6 addresses in brackets (`[::1]`); wildcards are not supported. It is read at start-up from the environment or `instance.env`, never from `settings.json`. A request naming any other host in its `Host` header is refused with `400`, which protects the local server from DNS-rebinding web pages, and browsers may read the API cross-origin only from `http` or `https` pages on these same hosts.

Docker: the container always binds all interfaces inside the container, and `docker-run.sh` publishes the port on `127.0.0.1` only, so `http://localhost:<PORT>` works unchanged. Any other name (a LAN address, a public host behind a reverse proxy) must be passed with `docker run -e F1UNLEASHED_ALLOWED_HOSTS=...`.

### First-run configuration

1. **Log in**: click **Login** on the home page. F1's login page opens **inline**, in an
   embedded browser window right on the page (no separate app window pops up); once you sign
   in, the token is captured automatically and the login view closes on its own. The token
   lasts ~72 h and is required for live sessions and full data.
   (`python -m app.cli.login` remains available as a manual, stand-alone fallback that opens
   a native window instead.)
2. **Open the settings dialog** — the gear on the **home-page footer** (right side). At minimum,
   consider setting:
   - **Cache location** (`cacheDir`) — point it at a roomy drive if you'll keep many sessions.
   - **Notifications** (`ntfy.webhookUrl`) — set a webhook (ntfy/Discord/Slack) to get
     session-live / pre-session / token-expiry alerts; add favourite drivers/teams under
     `alerts`.
   - **Per-session capture toggles** — leave commentary/team-radio/keep-files on unless you want
     to save disk or skip audio for a session type.
   See [Settings](#settings) for the full reference and defaults.
3. **Get some data**: on the home page, pick a season from the year dropdown, open a past
   event, pick a session, and **Download** it (runs in the background), or use **Download
   all** / **Download missing** to grab the whole weekend at once; then **Replay** to open it.
   Live sessions capture automatically. **Note**: past audio comentary, team radio and weather
   forecasts and radar images are not downloaded. Only the historic live timing data is
   available to download.

---

## The interface

A tour of what each part of the UI shows and does.

### Main page

<p align="center"><img src="static/images/screenshots/main_page.png" width="1200"></p>

The landing page lists Grand Prix weekends for a chosen season, the sessions already cached,
a next-session countdown, and controls for login and live-capture status.

- **Season selector**: a year dropdown lets you browse any past season on record, not just
  the current one.
- **Race calendar**: one card per event for the selected season. Past events are clickable
  and open the session popover; upcoming events appear faded.
- **Next-session countdown / live banner**: shows a countdown to the next session; when a
  session is live it switches to a live banner with **Watch live** and **From start** links.
- **Session popover**: opens beneath the event card and lists the FP / Q / Sprint / Race
  sessions for that weekend. Each row shows small status icons for **timing data / audio /
  weather data** (present or absent, with a per-session re-download button once the timing
  data is cached), and one action button depending on state: **Watch live** (session is live
  now), **Replay** (already cached), or **Download** (finished but not cached, greyed out if
  the session hasn't started yet). A **Download all / Download missing / Re-download all**
  button (its label depends on what's already cached) covers the whole weekend in one click.
- **Cached sessions**: a separate panel giving an overview of everything on disk, grouped by
  event, with per-session and per-event (**delete all**) removal, and an **Open cache
  folder** button that reveals the cache directory in the OS file browser.
- **Login button**: opens the embedded F1 login (see [Login process](#login-process)).
- **Footer**: the app name and version sit in the centre, a Help (?) icon on the left opens
  this documentation page, and a settings gear on the right opens the settings dialog (see
  [Settings](#settings)).

### Practice view

<p align="center"><img src="static/images/screenshots/practice.png" width="1200"></p>


Optimised for free practice: lots of timed-lap context, pace classification, tyre history, telemetry comparison.

- **Header** — local + session clock, track status, playback controls, audio controls.
- **Standings** — position, driver, lap type, best lap, gap to leader, mini-sectors, S1/S2/S3 times, last lap time, tyre history, number of laps.
- **Track map** — track SVG with the position of each driver, the Current Conditions weather panel, the rain-radar overlay, and a short-range weather forecast widget (In 15' / 30' / 60', with rain probability for wet slots). See [Track map](#track-map) for the map's own visual features (compass, flag flash, data-quality banner).
- **Telemetry** — opens in the two-driver **Dashboard** view (see [Dashboard view](#dashboard-view)); a **Telemetry** toggle switches to multi-driver SPD / RPM / GEAR / THR-BRK traces with a per-driver lap list. The trace view can show the live trace, last lap, best lap, and a selection of laps for comparison; in qualifying, part tabs (Q1/Q2/Q3) show one part's laps at a time. Corner labels along the x-axis match the circuit map.
- **Race control** — RC message stream (with team-radio clips interleaved by time) plus a **Team Radio** tab listing every clip. Each clip has Play / Stop buttons; playing a clip ducks the commentary for its duration and then restores it.

<p align="center"><img src="static/images/screenshots/telemetry.png" width="750"></p>


### Qualifying view

<p align="center"><img src="static/images/screenshots/qualifying.png" width="1200"></p>


Practice-like layout plus Q-specific features: knockout-zone indicator, lap-time prediction, and predicted qualifying pace per team.

- **Standings** — for drivers in the elimination zone, the gap is shown to the driver on the bubble. Only the current tyre is shown. During a qualifying attempt the driver's delta to their best lap is shown live with the positions it would gain; once the lap completes, the actual delta and positions gained are shown.
- **Pecking order** — a tab in the race-control tile shows the predicted ranking of teams and their gaps.

### Race view

<p align="center"><img src="static/images/screenshots/qualifying.png" width="1200"></p>


Optimised for the race: gaps to leader and to the car ahead, tyre history, penalties, and championship standings.

- **Standings** — like the Practice view but showing gaps to leader and to the car ahead. Also shows blue flags, penalties (under investigation and imposed), and black-and-white flags.
- **Race control** — tabs, in order: **Race control** (live RC message stream with team-radio clips interleaved by time); **Team Radio** (every captured clip, each with Play / Stop; playing a clip ducks the commentary); **Pecking order** (pre-race predicted team rank and pace); **Championship** (provisional driver + constructor standings updated from the current order); **Pit stops** (every in-race stop with stationary time, total time lost, SC/VSC context, position change and rejoin traffic, plus the pre-race predicted vs. currently-measured pit-lane transit time).


<p align="center"><img src="static/images/screenshots/pitstops.png" width="500"></p>


### Common controls


<p align="center"><img src="static/images/screenshots/scrubber.png" width="500"></p>


- **Scrubber** — drag to seek to any point in the session. Click an event marker to jump to ~60 s before that event. Marked events: session start; session finished; safety car / virtual safety car; green flags; red flags.
- **LIVE button** (live sessions only) — replaces the speed button; red when at the live edge, black when behind. Click to snap to the latest available state.
- **Speed** — 1× during live; 1×–10× during replay (cycles 1× / 2× / 5× / 10×).
- **Audio controls** — mute, volume, a **Delay** box (`ss.SSS`; manual fallback offset — positive plays the commentary later, negative earlier), and a traffic light (green = audio in sync; yellow = seeking / loading; red = audio expected but not ready; a genuine content gap shows no light). By default Firefox prevents audio auto-play without user intervention. Click the Mute/Unmute button to enable audio.
- **Status footer** — see [Status footer + data-health monitor](#status-footer-data-health-monitor).
- **SYNC TO** — seek the data clock to a shared reference marker to line up with a TV broadcast; see [Sync to a TV broadcast](#sync-to-a-tv-broadcast).
- **Player help** — a link on the right of the status footer opens a modal with the playback-control reference and keyboard shortcuts; it is a client-only overlay, so it does not pause playback.

<p align="center"><img src="static/images/screenshots/audio_sync.png" width="400"></p>


### Dashboard view

The telemetry tile **opens in the Dashboard view by default**; a **Telemetry** toggle switches
to the multi-driver trace chart. The Dashboard is a focused **two-driver** view, tuned per
session type:

- **Practice / Qualifying** — live gauges per driver plus a mini telemetry (speed-trace) viewer.
  The stopwatch shows a **lap-time forecast** (label `FORECAST`) while a lap is
  running, switching to `LAP TIME` once the lap is confirmed.

<p align="center"><img src="static/images/screenshots/qualifying_dashboard.png" width="600"></p>

- **Race** — a battle panel per driver (TLA, position, the interval between the pair, a pit
  indicator, tyre compound/age, and a close-gap highlight) plus a **zoomed, self-centring mini
  track-map** (`track_map.js` secondary SVG instance) that follows the chasing car.

<p align="center"><img src="static/images/screenshots/race_dashboard.png" width="600"></p>

**Auto-select** (`DashboardAutoSelectProcessor`, `dashAutoSelect` topic; on by default) picks
the two drivers most worth watching and re-picks as the session evolves: closest to finishing
a push lap (practice); the at-risk drivers on a push lap (Q1/Q2); predicted/current top-5 (Q3);
the frontmost close battle (race). A manual TLA click hands control back to the user (auto
off); the picker holds a changed pick for a few seconds of session time so a just-completed lap
can be read before switching. The two-driver panels are computed by `DashboardInfoProcessor`
(`dashInfo:{num}` topic) — server-computed, client-rendered, as everywhere else.

---

## Data stream + visuals

The data stream is a sequence of typed messages on a server-side message bus, replayed from a SQLite cache or streamed live.

**Visuals** 

| Tile | What it shows |
|------|----------------|
| Header | Local time, session clock, track status, playback controls, audio controls (= mute, volume, sync indicator) |
| Standings | Position; time gaps; penalty + flag indicators (R); timing sectors; lap classifications; tyre history, etc. |
| Track map | Circuit SVG with per-driver positions, a north compass, flag-state flash, yellow-flag sector overlays, a data-quality banner, Current Conditions weather, the rain radar/mini-radar overlay, and a short-range weather forecast widget (see [Track map](#track-map)) |
| Telemetry | Opens in the two-driver **Dashboard** view; a **Telemetry** toggle shows the multi-driver speed / RPM / gear / throttle+brake (one combined channel) traces with lap selection and lap history |
| Race control | Tabs: Race control (RC message stream + interleaved team-radio clips); Team Radio; Pecking order; Championship; Pit stops (race) |
| Status footer | A slim bar at the bottom of the player: live/replay indicator, stream throughput (msg/s), total messages, on-disk cache size, audio bitrate, data/audio buffered ahead of the playhead, live download speeds, and the data-health monitor (timing / telemetry / position) |

The frontend listens via a message bus pattern:

```javascript
F1Unleashed.messageBus.on('TopicName', (data, offsetMs) => {
    // The 2nd arg is offset_ms — a NUMBER (ms from session start), NOT a Date.
    // Read the current playback clock from F1Unleashed.messageBus.clockTime (a Date):
    const now = F1Unleashed.messageBus.clockTime.getTime();
});
```

Read the clock only from `F1Unleashed.messageBus.clockTime`; never `Date.now()`. (Calling `.getTime()` on the handler's 2nd argument would throw, it's a number.)

---

## Track map

Circuit maps are generated from the official **FIA circuit-map documents** published for
each Grand Prix weekend, then calibrated against the first live GPS positions the app sees
on that circuit: a brief **"calibrating track map..."** overlay shows on the tile while the
fit is in progress. If a circuit's map hasn't been built yet, the client retries fetching it
in the background rather than failing outright.

Once calibrated:

- A **north compass** in the corner of the map shows which way is north, relative to the
  track's own orientation.
- The track outline **flashes** on a flag-state change (green / yellow for SC or VSC / red),
  so the change is visible on the map itself, not just in the header.
- If GPS position and/or telemetry degrade, a banner appears directly on the map: "Position
  data unavailable. Track position estimated from telemetry", or, if both are out, "Telemetry
  and position data unavailable. Data is unreliable." (See the Practice/Race guide pages for
  what drives the position estimate when GPS is missing.)
- Clicking a car marker focuses that driver in the two-driver Dashboard (see
  [Dashboard view](#dashboard-view)).

---

## Audio stream

The commentary URL comes only from the live feed's `AudioStreams` message (only `http` and `https` are accepted, there is no setting for it); with F1 data it is `rdio.formula1.com`. The app starts listening once that message and `SessionInfo` have arrived. Recording starts only at the first sustained sound (10 s of sound above -60 dBFS with no silent gap of 3 s or more, including the start of that run), so there is no audio file before then. Audio commentary is captured as HLS (`ffmpeg -c copy`), written to disk as `commentary.aac`, and stored alongside the session data. The browser plays it through **MediaSource Extensions**: the raw ADTS-AAC bytes are range-fetched and transmuxed to fMP4 in-browser (`static/js/lib/aac_fmp4.js`), so live and replay share one natively-seekable playback path.

**Sync rules:**
- **Byte-0 anchoring.** `audio_info.json:start_utc` is pinned to the broadcast `PROGRAM-DATE-TIME` (UTC) of the first recorded audio, derived from the *exact first segment ffmpeg captured* (identified from ffmpeg's own log, so it is race-free regardless of when capture started) plus the offset at which recording started. A background side-car (`app/services/audio_pdt_tracker.py`) reads the HLS playlist to establish and persist this anchor, identically for live and replay.
- The client maps the data clock to an audio position via that per-segment anchor (`clockToAudioSec`), so the two stay aligned across reconnects, HLS rolling-window drift, and ffmpeg jitter. A capture restart produces additional segments; the server serves them as one virtual concatenation so the mapping still holds.
- **Live-edge cap.** During live capture the data clock is held to whichever stream is lagging — `min(data_edge, audio_edge) − buffer` — where the audio edge is the *captured-file* edge (byte-0 anchor + the duration of the bytes ffmpeg has written), tracked in `pdt_map.jsonl`. This keeps audio available at the live tail; if the audio edge goes stale (a capture stall) the cap releases so the data clock keeps flowing.

The audio controls in the header are: a traffic light (sync state), mute, volume, and a **Delay** box (`ss.SSS`, ±) — a manual fallback offset, rarely needed now that the byte-0 anchor is automatic.

During live capture a watchdog restarts the commentary ffmpeg process if its HLS download stalls (= no more bytes arrive from ffmpeg). After `SessionStatus=Finalised`, audio capture stops after one minute of continuous silence (or one minute with no data), and is not restarted. `SessionStatus=Ends` does not stop it, and the live capture stays open past `ArchiveStatus=Complete` while audio is still running. A max-duration backstop (6 h) also applies.

---

## Team radio

F1 `TeamRadio` messages carry `Captures` of `{Utc, RacingNumber, Path}`, where `Path` points at an mp3 on the livetiming CDN. During live capture the clips are downloaded and cached to `{session}/TeamRadio/*.mp3` (existing sessions can be backfilled from `live.jsonl`).

- `TeamRadioProcessor` emits a `teamRadio` topic (`{num, file, utc}`) for each clip as it airs live, at the clip's broadcast `Utc`. The pre-session backlog carried on the initial subscribe is downloaded but not emitted for playback.
- In the race-control tile a **Team Radio** tab (between Race control and Pecking order) lists every clip; clips are also interleaved into the Race control message stream by time. Each entry shows an audio icon, the driver TLA, "Team radio", and Play / Stop buttons.
- Playing a clip **ducks** the commentary (mutes it for the duration of the clip, then restores it). Auto-play when a clip airs during replay is settings-gated (default off); otherwise clips play on demand via the Play button.
- Clips are served by `GET /api/v1/livetiming/teamradio/{session}/{file}`.

Transcription is not implemented (deferred).

<p align="center"><img src="static/images/screenshots/team_radio.png" width="500"></p>

---

## Status footer + data-health monitor

A slim status bar (= about half the header height) sits at the bottom of the session/player window. It shows the live/replay indicator, stream throughput (msg/s) with a traffic light, total messages, on-disk cache size, the commentary audio bitrate, the data and audio buffered ahead of the playhead (Data buf / Audio buf), and — for live sessions only — the data and audio download speeds.

<p align="center"><img src="static/images/screenshots/status_bar.png" width="800"></p>

---

## Weather — current conditions + forecast

The weather tile header is **Current Conditions**. The data is drawn from three sources:

- **Sky-condition icon** — from Open-Meteo (`/api/v1/weather`, hourly `weather_code` + `is_day`), indexed by the playback clock.
- **Live measurements** — temperature, track temperature, humidity, pressure and wind come from the F1 `WeatherData` feed.
- **Rain radar** — the precipitation overlay only; Rainviewer (no key needed) is used solely for the radar imagery, not the condition icon.

A **Weather Forecast** widget overlays the top-right of the radar/weather tile, showing the In 15' / 30' / 60' forecast condition icons and a rain probability (%) for wet slots.

A compact **mini radar** widget shows a circular, track-centred readout of the wider area
around the circuit, with distance rings and a track marker; it only appears when rain is
present somewhere in range, so it stays out of the way in dry conditions. A **wind
indicator**, anchored near the north compass, shows live wind speed and a 16-point compass
direction (e.g. "NW") with an arrow pointing the way the wind is blowing, oriented to match
the track map. A **rain alert** flags precipitation as it approaches the circuit (with
distance and direction) or arrives overhead.

The forecast is **captured live**: `ForecastCapture` (`app/services/weather_forecast.py`) fetches the Open-Meteo `minutely_15` forecast (`weather_code` + `precipitation_probability`) every 10 minutes during a live session and appends snapshots to `{session}/weather_forecast.jsonl`. Because Open-Meteo does not archive past forecasts, capturing live is the only way to replay what was predicted. Replay reads the snapshots via `GET /api/v1/weather/forecast?session=…` and indexes them by the playback clock.

<p align="center"><img src="static/images/screenshots/rain_radar.png" width="500"></p>


---

## Publisher data and access keys

Some of the analysis is computed centrally and sent to every app by a **publisher**: track data and calibration, live delta and lap
predictions in qualifying, the pecking order and pit loss estimates. Your app still reads the F1 live timing feed itself, with your
own F1 login; the publisher only adds to it.

- **Access key**: there is nothing to do. The first time the app needs one it asks the publisher and stores it in `settings.json`.
  Keys are free and limited in number; each internet address can be given at most three in total. If no key can be given, the app
  works without the publisher data.
- **What the publisher records**: connections are logged with the client's internet address. With a key it also keeps a one-way
  keyed hash of the address it was issued to, to enforce the limit.
- **If the connection drops**: the app reconnects by itself. A replay gives up after a few failed attempts and carries on without
  the publisher data.
- **Turning it off**: set `ds.url` to `""` in `settings.json`.
- **Upgrading**: if your `settings.json` already holds an empty `ds.url`, set it to `https://f1unleashed.nelsonsousa.pt` to get
  the publisher data.

---

## Sync to a TV broadcast

Line the data clock up with a live TV broadcast you are watching alongside. There is **no
screen-sharing or OCR** — you sync to a shared reference point that the TV also shows, then
fine-tune by ear/eye. Audio stays auto-anchored to the data clock via the PDT anchor, so you
only ever move the *data* clock.

**SYNC TO** (header) — a single button that seeks to the **previous marker at/before the
playhead**, with a small label showing the mode and target. Markers are context-dependent:

- **Pre/post-session** — the previous whole **wall-clock minute** (`hh:MM`); mode `CLOCK`.
- **Practice / Qualifying running** — the previous whole **session-clock minute** (`MM:ss`);
  mode `CLOCK`.
- **Race** — the start of the **current lap** (`Lap N`); mode `LAP`. The **Lap 1** marker
  targets **lights-out** and is the one exception that can seek *forward* of the playhead (so
  it also works during the pre-race window / when the TV is ahead). The button is greyed when
  its marker is beyond the playhead.

**Keyboard**

- **ENTER** — jump to the current SYNC TO marker and resume playback if paused.
- **`←` / `→`** — skip 10 s back / forward (works playing or paused); with **Shift**, 1 minute.
- **`+` / `=`** — the TV is ahead: nudge the data forward ~1 s.
- **`−`** — the TV is behind: pause ~0.1 s so the picture catches up.
- **Space** — play / pause both streams. 
- **M** — mute/unmute.

**How to sync**

- **Practice / Qualifying** — you can sync to an exact minute (the track clock or the session
  clock) by pressing **ENTER**. The app must be running **ahead** of the TV, so it can snap
  *back* to the minute the moment the TV reaches it.
- **Race** — get a **rough** sync before the race starts (snap to a whole minute as above), then
  an **exact** sync at the **start of the formation lap**; again, the app needs to be ahead of
  the TV to snap-sync. For a **near-perfect** result, snap-sync at **lights-out**: press ENTER
  the instant the five red lights go out.
- **Fine-tuning** — even with best efforts, perfect sync is very hard. Use the **`+` / `−`** keys
  for sub-second accuracy, until the engine sounds match what's showing on the video.

---

## Login process

Access to non-public F1 data (live session feeds, premium audio, telemetry) requires a `formula1.com` subscription and login token.

- Login is **browser-based**. Clicking **Login** on the home page opens F1's login page
  **inline**, in an embedded browser window right inside the app; no separate window pops up.
  Once you sign in, the token is captured automatically and the login view closes.
  `python -m app.cli.login` remains available as a manual, stand-alone fallback (this one
  opens a native window instead).
- Only one login window can be open at a time. Starting a second one is refused (`409`, "A login
  window is already open"); the home page then offers **Close it and log in**, which closes the
  open window and starts a new one. A window closes by itself after
  `auth.loginAttemptMaxMinutes` (15 minutes), and only one viewer at a time can be connected to it.
- The token is stored in the app's own data directory alongside `settings.json` (e.g.
  `~/Library/Application Support/F1Unleashed/f1auth.json` on macOS; see
  [Caching](#caching) for the equivalent location on other platforms), and lasts about 72
  hours.
- The app monitors token expiry. If the token expires within 24 hours **and** the next session starts within 6 hours before expiry, a notification is sent via the configured webhook (= e.g. ntfy).

---

## Settings

All runtime configuration lives in a single JSON store, `settings.json`, under the OS data home (`app/settings.py`). `.env` and `python-dotenv` are gone — **every value has a default, so the app runs out of the box** — and the store is edited via an in-app **settings dialog** reached from the gear on the **home-page footer** (right side) only, not the session window.

**Full reference** (key → default → purpose):

| Setting | Default | Purpose / when to change |
|---------|---------|--------------------------|
| `debug` | `false` | Keep transient/ephemeral artefacts (scratch DBs, temp files) instead of deleting them on disconnect. Turn on only when troubleshooting. |
| `cacheDir` | `""` (OS data home) | The livetiming-cache root. Point it at a large/external drive if you cache many sessions (see note below). |
| `audio.{practice,qualifying,race}` | `true` | Per session type: download + play the commentary audio. Turn a type off to skip commentary capture/playback for it. |
| `teamRadio.{…}` | `true` | Per session type: download team-radio clips. |
| `keepFiles.{…}` | `true` | Per session type: keep downloaded files after the session (turn off to auto-clean and save disk). |
| `teamRadioAutoplay` | `false` | Auto-play radio clips as they air during replay. Off = play on demand from the Team Radio tab. |
| `ntfy.webhookUrl` | `""` | Push-notification endpoint (ntfy / Discord / Slack / generic). **Set this to receive alerts**; empty = no notifications. |
| `ntfy.sessionLive` | `true` | Notify when a session goes live. |
| `ntfy.preSession` | `true` | Notify before a session starts. |
| `ntfy.preSessionLeadMinutes` | `60` | How many minutes ahead the pre-session alert fires. |
| `ntfy.tokenExpiry` | `true` | Warn when the F1 login token is close to expiring. |
| `ntfy.repeat` | `false` | Repeat notifications rather than fire once. |
| `ntfy.newTopicDetected` | `true` | Notify when a session's topic catalog lists a raw F1 topic no processor recognises; useful mainly for bug reports (see [Power-user & developer notes](#power-user--developer-notes)). |
| `metrics.clientBeacon` | `true` | Send anonymous browser performance summaries (long tasks, frame times, message and seek latency) to this server's own data home, see [Client performance metrics](#client-performance-metrics). Applied live; turning it off makes the endpoint answer `404` and stores nothing. |
| `ds.url` | `https://f1unleashed.nelsonsousa.pt` | Address of the publisher that supplies the analysis data (see [Publisher data and access keys](#publisher-data-and-access-keys)). Empty = do not use a publisher. Not in the settings dialog: edit `settings.json`. |
| `ds.key` | `""` | Access key sent to the publisher. Left empty, the app asks the publisher for one the first time it needs it and stores it. You can also set it in the settings dialog (Authentication); the stored value is never sent back to the browser, saving the field empty keeps it and the "Remove" box clears it. Used from the next session loaded. Redirects are not followed, so `ds.url` must be the publisher's own address. If the publisher rejects the key the status footer says so and the session continues without the publisher data. |
| `alerts.favouriteDrivers` | `[]` | TLAs or car numbers to highlight (case-insensitive). |
| `alerts.favouriteTeams` | `[]` | Team names to highlight (substring match, case-insensitive). |
| `auth.expiryWarningHours` | `24` | Warn when the token expires within this many hours. |
| `auth.expiryCheckIntervalSeconds` | `3600` | How often to check token expiry. |
| `auth.loginAttemptMaxMinutes` | `15` | How long the browser login window may stay open before it is closed. A value that is not a positive number means `15`. `settings.json` only. |
| `weather.forecastUrl` | `https://api.open-meteo.com/v1/forecast` | Open-Meteo forecast endpoint. Read on every forecast fetch; blank = default. `settings.json` only. |
| `signalr.connectionPath` | `/signalrcore` | Live-timing SignalR connection path, appended to `endpoints.f1LivetimingBase`. `settings.json` only. |
| `signalr.negotiatePath` | `/signalrcore/negotiate` | SignalR negotiate path, appended to `endpoints.f1LivetimingBase`. `settings.json` only. |
| `weather.archiveUrl` | `https://archive-api.open-meteo.com/v1/archive` | Not read by the app at present. `settings.json` only. |

The settings API accepts only the keys the settings dialog edits, each with the type the dialog sends (booleans, finite numbers, strings, lists of strings; `ds.key` also takes `null`, which clears it). `GET` and `PUT` answer with `ds.keySet` in place of `ds.key`. A `PUT /api/v1/settings` containing any other key, or a value of the wrong type, is refused with `400`, the response names the offending keys, and nothing is saved. The read-only fields that `GET` returns (`cacheDir`, `_cacheDir`, `_dataHome`, `_port`) are ignored if sent back; the cache location changes only through `POST /api/v1/settings/cache-location`. Every other key, including the `settings.json` only ones above, is changed by editing `settings.json` directly (restart to apply): `endpoints.*` and the SignalR paths choose the hosts that receive the F1 token, and the weather URLs choose where forecast requests go. A client must send only the keys it changes. A whole GET body, with or without the URL keys removed, is refused with 400. For developers: a new setting is not writable through the API until it is added to the allowlist (`WRITABLE_SETTINGS` in `app/routers/settings.py`), and a key whose value is concatenated into a request URL must not be added.

`ntfy.webhookUrl` accepts any string, and no scheme or host check is applied to it; a value without a scheme (for example `ntfy.sh/<topic>`) is not delivered, so include `https://`.

An **Advanced** section (collapsed by default, at the bottom of the settings dialog) exposes
lower-level tuning: the live-session poll cadence,
weather-radar timing, and the raw F1 topic subscription lists (`topics.common` /
`topics.raceOnly`) used for both live subscribe and historic download. Defaults suit normal
use; most people never need to open it.

The `cacheDir` setting points **directly** at the livetiming-cache root: the chosen folder holds the season directories (`2026/`, `2025/`, …) with no extra `cache` level. Everything else — `settings.json`, `f1_signalr_topics.json`, `analysis`, and the weather-radar cache — stays at the fixed OS data home. Changing the cache location offers to **move** the existing cache and requires a restart; a native folder-picker is provided.

The settings API: `GET`/`PUT /api/v1/settings`, `POST /api/v1/settings/pick-folder` (native folder picker), `POST /api/v1/settings/cache-location` (relocate + move).

`PUT /api/v1/settings` also returns `_restartRequired`, the list of saved keys whose new value only takes effect after a server restart (`debug`, `scheduler.serverReadyGraceSeconds`). When it is not empty the dialog shows a modal naming the settings that need the restart, with a single Ok button that closes both the modal and the Settings dialog. Each writable key has an apply mode (`live`, `session` or `restart`) in `APPLY_MODES`.

`POST /api/v1/settings/cache-location` requires `Content-Type: application/json` (otherwise `415`). Every request other than `GET`, `HEAD` and `OPTIONS`, and every WebSocket handshake, is refused (`403`) when its `Origin` header is not one of this server's own hosts.

---

## Client performance metrics

The browser can send one small performance summary per minute (and one when the tab is hidden) to the server it was loaded from, so rendering stalls and slow seeks become visible after the fact. Nothing leaves the machine that runs the server.

**Setting**: `metrics.clientBeacon` (boolean, default `true`, in the settings dialog, applied without a restart). When it is `false` the endpoint answers `404` and nothing is written.

**Collector (browser)**: `static/js/components/metrics.js`, loaded on the session pages after `base.js` and before `settings.js`, exposes `F1Unleashed.metrics` with `start()`, `stop()`, `snapshot()` (the current window in the record shape, without resetting it) and `record(name, value)`. `settings.js` starts it once the settings have loaded and starts or stops it when the dialog is saved with a changed value; with the key absent it runs (default on), with `metrics.clientBeacon` false it creates no observer, timer, animation-frame callback or request. It aggregates in fixed-size counters over a 60 second window: long tasks (`PerformanceObserver` `longtask`), frame times (animation-frame deltas, ignored while the tab is hidden), render flush cost with the three slowest render ids, message handler time and queue age (hooks in `ws.onmessage`), seek latency (`seekToOffset` to the first flush after the restore), input delay (`event` timing, threshold 100 ms), reconnects and the JS heap where the browser offers it. Fields the browser cannot provide are left out of the record, never sent as zero. One record is sent every 60 seconds and one when the tab is hidden or the page is hidden (`navigator.sendBeacon` with a JSON blob, falling back once to `fetch` with `keepalive`); an empty window sends nothing. A breach (a long task over 250 ms, five frames over 100 ms, a seek over 2 s or a queue age over 1 s) sets the `breach` flag in the next record and never causes an extra request. Any failure inside the collector is swallowed there and never reaches the message bus or a render function.

**Endpoint**: `POST /api/v1/metrics/client`, body `application/json`, at most 8192 bytes. Answers `204` with no body on success. The request must carry an allowlisted `Host` (`400` otherwise); a present `Origin` must be one of this server's own hosts (`403`); other content types get `415`; larger bodies get `413`; a body that is not a record of the fixed schema (unknown fields, wrong types, values out of range, a page that is not a plain path) gets `422`. Each page id may send 10 requests in a burst and then 6 a minute, and the server accepts 60 a minute in total; beyond that the answer is `429`. The record schema is defined by `ClientRecord` in `app/services/client_metrics.py`.

**Storage**: one JSON object per line in `<data home>/metrics/client-YYYY-MM-DD.jsonl`, one file per UTC day. The server adds `instance` (the data home folder name) and `receivedAt`. No IP address, user agent string, cookie, query string, session name or session identifier is stored; the browser sends only its family and major version, a random per-page-load id and the coarse session type. The 14 newest files are kept, and when the files together exceed 50 MB the oldest are deleted first (the current day's file is never deleted; if the total is still at 50 MB after that, new records are dropped and counted, with at most one warning a minute). Writing happens on a background thread; a failing disk is logged at most once a minute and never fails the request. The beacon handler does not touch the processing database or the message pipeline.

**Review**: `python scripts/metrics_summary.py [--days N] [--instance NAME]` reads `metrics/client-*.jsonl` under `F1UNLEASHED_DATA_HOME` (or the default data home) and prints, per instance, the count of breach windows, p50, p95 and max of each metric, and the `pageId` of the worst five windows. It exits with status 1 when the p95 of the worst long task, frame, seek or message queue age per window exceeds the limits `P95_LONG_TASK_MAX_MS`, `P95_FRAME_MAX_MS`, `P95_SEEK_MAX_MS` and `P95_QUEUE_AGE_MAX_MS` in `app/services/client_metrics.py`, and 0 otherwise (also when there is no data). `--days` defaults to 14.

---

## Caching

Every captured session is stored on disk under an OS-appropriate data directory
— Windows `%LOCALAPPDATA%\F1Unleashed`, macOS `~/Library/Application Support/
F1Unleashed`, Linux `$XDG_DATA_HOME/f1unleashed`. The livetiming cache can be
redirected elsewhere with the `cacheDir` setting (see Settings); the rest of the
data home is fixed. An **Open cache folder** button on the home page's Cached
sessions panel reveals the cache directory in the OS file browser.

```
{cache-dir}/{year}/{MeetingKey}_{Location}/{SessionKey}_{SessionName}/
    live.jsonl              # one JSON message per line, payload-timestamp-ordered
    commentary.aac          # transcoded audio
    audio_info.json         # audio-clock anchor
    TeamRadio/*.mp3         # captured team-radio clips
    weather_forecast.jsonl  # 15-min forecast snapshots captured live (for replay)
```

Pre-processing reads `live.jsonl` once (or streams live), runs the processor chain, and builds a transient pre-processed SQLite DB under a temp directory (`f1unleashed-<hash>/` inside `$TMPDIR` if set, else `/dev/shm` when it is writable with at least 1 GiB free, else the system temp directory; `/tmp` tmpfs in Docker; one per session, built on demand and removed on disconnect). Formula 1 timing messages only contain changes to previous data and as such make it hard to skip playback forwards/backwards. This pre-processing step makes every message history aware, and that allows near instant playback skip.

The data directory holds:

* **cache**: Formula 1's streamed data and audio
* **weather_radar_cache**: precipitation radar images to re-use on replays
* **analysis**: supplemental data produced by the backend processing
* **tmp** (not in the data home): transient per-session pre-processed DBs in `f1unleashed-<hash>/` under the temp directory described above, plus SQLite spill files (`SQLITE_TMPDIR` defaults to the same directory)

### Storage footprint

Approximate on-disk sizes per session (they scale with session length, incidents,
and how many cars are running):

| Component | Practice / Qualifying / Sprint / Sprint-Q | Race |
|---|---|---|
| `live.jsonl` + weather | ~20 MB | ~50 MB |
| `commentary.aac` (64 kbps ≈ 29 MB per broadcast-hour) | ~30 MB (~1 h) | ~60 MB (~2 h) |

Per **weekend** (≈ 3 practice + qualifying + race, or the sprint equivalent):

| | Data | Audio | Total |
|---|---|---|---|
| Everything | ~150 MB | ~150 MB | **~300 MB** |
| Skipping audio | ~150 MB | — | **~150 MB** |

The **transient pre-processed DB** in the temp directory (tmpfs/`/dev/shm` in Docker and on most Linux hosts; on disk on macOS and Windows) adds **~100–200 MB per session
while a client is viewing it**, but it's scratch — built on demand and deleted on
disconnect, so it never accumulates (unless `debug` is on, below).

**Keep / skip guidance:**
- **`keepFiles.{type}`** (default on) — turn off for a session type to auto-clean
  its downloaded files (jsonl, audio, radio) after the session, saving disk.
- **Skip audio** — the largest single component; not capturing it (or deleting
  `commentary.aac`) roughly halves a weekend's footprint (~300 MB → ~150 MB).
- **`debug`** (default off) — keeps the transient scratch DB and temp files
  instead of deleting them on disconnect. For troubleshooting only; with it on the
  per-session DBs persist and accumulate (~100–200 MB each).

---

## Replays vs live

**Live:**
- Triggered automatically when a live session is active.
- SignalR connection writes to `live.jsonl` in append mode.
- The client streams over a WebSocket.
- Speed control is locked to 1×.
- "Live" indicator pinned to the latest data; user can rewind freely and then skip forwards to Live.

**Replay:**
- Loads processed data for the chosen cached session.
- The server replays messages at adjustable speed (1× – 10×).
- Seeking lands on requested timestamp.
- Audio follows the data clock automatically via the byte-0 PDT anchor; native (MSE) seeking lands audio together with the data.

The adaptive live-session monitor polls F1's API at intervals depending on time-to-next-session (= 60 min when > 2 h away, 5 min when 1–2 h away, 60 s when < 1 h away) so live capture starts automatically with no user action. These poll intervals, and several other scheduler constants, are editable under Settings → Advanced.

---

## Architecture

### Data flow

```
F1 SignalR (live)   ──→ F1SignalRClient    ──→ live.jsonl (disk)
F1 CDN (historical) ──→ LiveTimingFetcher  ──→ live.jsonl (disk)
                                                  │
                                         SessionPreProcessor
                                        (reads JSONL, runs processors,
                                         writes session.db)
                                                  │
                                             session.db
                                          (SQLite: messages table
                                           indexed by topic + offset_ms)
                                                  │
                                            SessionEngine
                                         (DB-driven playback,
                                          instant seeking via
                                          DB lookups)
                                                  │
                                           WebSocket clients
                                          (browser components)
```

### Key components

**Data acquisition**

| Component | File | Purpose |
|-----------|------|---------|
| `F1SignalRClient` | `app/services/signalr_client.py` | Live SignalR connection; writes messages to `live.jsonl` |
| `LiveTimingFetcher` | `app/services/livetiming_fetcher.py` | Downloads historical sessions from F1 CDN |
| `LiveCaptureService` | `app/services/live_capture.py` | Live capture lifecycle; audio HLS → AAC via ffmpeg |
| Live Session Monitor | `app/main.py` | Adaptive poll of F1 API; auto-starts capture |

**Authentication**

| Component | File | Purpose |
|-----------|------|---------|
| Browser login | `app/services/gui_login.py`, `app/cli/login.py` | Runs the F1 login page in an isolated embedded browser and captures the session token |
| Auth router | `app/routers/auth.py` | Streams the embedded browser to the client (proxied over WebSocket) and reports login/token status |

**Track-map pipeline**

| Component | File | Purpose |
|-----------|------|---------|
| Document catalog | `app/services/document_service.py` | Finds and downloads the FIA circuit-map PDF for an event; tracks what's found/built per event |
| Page extractor | `app/services/page_extractor.py` | Extracts track-outline geometry from the circuit-map PDF page |
| Map validator | `app/services/track_map_validator.py` | Sanity-checks an extracted circuit-map page before it's used |
| SVG generator | `app/services/svg_generator.py` | Builds the track SVG (centreline, sectors, marshal-sector overlays) from the extracted geometry |
| `TrackCalibrationProcessor` | `app/processing/processors/track_calibration_processor.py` | Fits the generated map to the session's live GPS positions (rotation/scale/offset, north heading) |
| Tracks router | `app/routers/tracks.py` | Serves the built map/metadata; triggers a build on first request; accepts a manual calibration override |

**Pre-processing pipeline**

| Component | File | Purpose |
|-----------|------|---------|
| `SessionPreProcessor` | `app/processing/preprocessor.py` | Main pipeline: reads JSONL, gates on SessionInfo, filters stale data, runs processors, writes session.db |
| `SessionDatabase` | `app/processing/database.py` | SQLite per session: `messages` (offset_ms, topic, data JSON) + `processing_meta` |
| `FileReader` | `app/processing/file_reader.py` | Reads JSONL with decompression + reorder buffer + tail-follow for live |
| `SessionMessageBus` | `app/processing/message_bus.py` | Python pub/sub between processors |


**Processors**

Each processor subscribes to raw F1 topics and emits processed messages. Per-driver messages use the `topic:driverNum` format.

| Processor | Subscribes to | Emits |
|-----------|----------------|-------|
| `SessionInfoProcessor` | SessionInfo, SessionData | `sessionInfo` (type, name, status, gmtOffset), `meetingName`, `trackCircuit`, `sessionBadge`, `qualifyingPart` |
| `ClockProcessor` | ExtrapolatedClock, SessionInfo | `clock` (utc, sessionTime, clockStatus) |
| `DriverListProcessor` | DriverList | `driverList` |
| `TimingProcessor` | TimingData, RaceControlMessages, trackStatus, sessionStatus, qualifyingPart, LapCount, driverList, SessionInfo | `driverSectors:{num}`, `driverMiniSectors:{num}`, `driverSectorLap:{num}` and `driverSegments:{num}` (internal) for the lap that ended; `driverBestLapColour:{num}`, `fastestLap`, `raceLaps`, `driverLaps:{num}` at the lap boundary; then `driverGap:{num}`, `driverInt:{num}`, `driverStatus:{num}` (DSQ / ELIMINATED / RET / STOP / OUT / PIT / CHECKERED / TRACK), `driverLapClassification:{num}` (OUT / PIT / PUSH) and `standings`, `qualifyingSegment` for the new lap |
| `DriverModeProcessor` | livePosition, liveTelemetry, driverInt, standings, driverStatus, sessionInfo, trackStatus, yellowFlag, overtakeMode, straightMode | `driverMode:{num}` (`{sm, ot, grip}`: straight mode by position inside a zone of the current grip set, only on green track and while the session runs; overtake mode `detected` / `detected_low` / `active` / `active_low` from either the time gap between the car and the car ahead crossing OT-D (bracketing fixes at most 300 ms apart) or the car's own Int at and after OT-D (both below 1000 ms green, before 1000 to 1100 ms inclusive and after below 1000 ms yellow), green over yellow, race and sprint only); the standings tile does not render the SM badge, SM stays in driverMode) |
| `SectorColourProcessor` / `BestSectorProcessor` | driver sector topics | `driverSectorColour:{num}`, `driverBestSectors:{num}`, `driverBestSectorColour:{num}` |
| `TyreProcessor` | TimingAppData, driverStatus | `currentTyre:{num}` (compound, isNew, age), `tyreHistory:{num}` |
| `RaceControlProcessor` | RaceControlMessages | `raceControlMessage`, `yellowFlag`, `driverFlag` |
| `FiaStewardsProcessor` | RaceControlMessages | `driverPenalties:{num}` |
| `TrackStatusProcessor` | TrackStatus, RaceControlMessages, sessionStatus (race) | `trackStatus` (race GREEN driven by `SessionStatus=Started`), `event` |
| `WeatherProcessor` | WeatherData | `weatherData` |
| `TrackCalibrationProcessor` | Position.z (GPS), SessionInfo | `trackCalibration` (fits live GPS to the FIA-derived centreline; north heading) |
| `DeltaModelProcessor` | Position.z, CarData.z, TimingData, trackCalibration, sessionInfo, driverStatus, driverLaps, driverLapClassification, currentTyre | `driverDelta:{num}` (qualifying only: delta in ms against the car's reference lap, the reference lap, lap number and `trackPct`, one row per position anchor; the reference is the driver's own fastest fast lap of the session, else the fastest fast lap of any driver, and no reference means no delta) and `lapPrediction:{num}` (practice and qualifying: predicted lap time, predicted position and pace colour, every second while a fast lap runs past 10% of the lap, computed from the delta in the same processor; position and colour are measured against every driver's better of best time and live prediction) |
| `RacePaceProcessor` / `PQPaceProcessor` | driverLaps, lapClassification, tyres | `driverPaceColour:{num}` |
| `PitStopLossProcessor` | driverStatus, driverGap/Int, tyres, trackStatus | `pitStopTimeLoss` (per in-race stop: stationary time, total loss, SC/VSC context, position change, rejoin traffic; at most once per clock tick) |
| `AnalysisPublishProcessor` | clock (DS only) | `peckingOrder` (quali and race lists: rank, team, colour, gap, confidence) and `pitLossEstimate` (pit-lane transit seconds), the prior session's analysis, once at session start; nothing when there is no result. Both, and `pitStopTimeLoss`, are published |
| `DashboardInfoProcessor` | standings, driverInt, driverStatus, currentTyre, lapPrediction, driverLapClassification | `dashInfo:{num}` (two-driver-panel state: position, interval, indicators, tyre, lap-time label) |
| `DashboardAutoSelectProcessor` | position, standings, qualifyingPart, driverLapClassification, lapPrediction, driverInt, driverStatus, sessionInfo | `dashAutoSelect` ([num1, num2] — the recommended watch pair, per session type) |
| `ChampionshipProcessor` | ChampionshipPrediction, driverList | `championshipDrivers`, `championshipConstructors` |
| `TeamRadioProcessor` | TeamRadio | `teamRadio` (per-clip play event at its broadcast Utc) |
| `HeartbeatProcessor` | Heartbeat | `heartbeat` |

> The table lists the active processors; each is registered in
> `app/processing/preprocessor.py`. Post-session analysis (pecking order, pit-loss estimate,
> stint dataset, and the per-session position timing table that `DeltaModelProcessor` reads
> back from earlier sessions of the same weekend) lives under `app/analysis/`; in-race pit-loss measurement is the
> `PitStopLossProcessor` (a processor, not an analysis module).

**Playback engine**

| Component | File | Purpose |
|-----------|------|---------|
| `SessionEngine` | `app/processing/session.py` | DB-driven playback: streams messages at clock rate; instant seek via `get_state_at()` |
| `SessionManager` | `app/processing/session.py` | Global singleton managing `SessionEngine` instances |
| `PlaybackClock` | `app/processing/clock.py` | Server-side clock with speed control + display delay |
| WS Router | `app/routers/livetiming_stream.py` | `WS /api/v1/livetiming/ws/{name}` endpoint |

**Seeking**

Instant seek via a single SQL query (latest message per topic at target offset):

```sql
SELECT topic, data FROM messages
WHERE rowid IN (
    SELECT MAX(rowid) FROM messages
    WHERE offset_ms <= ?
    GROUP BY topic
)
```

~20–40 ms for a full state restore across ~138 topics.

### On-disk cache format

```
{cache-dir}/{year}/{MeetingKey}_{Location}/{SessionName}/
    live.jsonl              # Raw F1 messages: {"Type": "...", "DateTime": "...", "Json": {...}}
    commentary.aac         # Audio recording (= live capture only)
    audio_info.json        # Audio anchor metadata (= live capture only)
    TeamRadio/*.mp3        # Team-radio clips (= live capture / backfill)
    weather_forecast.jsonl # 15-min forecast snapshots (= live capture only)
# the pre-processed DB is transient — built on demand under the system temp directory
```

**session.db schema**

```sql
CREATE TABLE messages (
    offset_ms    INTEGER NOT NULL,           -- ms from session start (= playback clock)
    topic        TEXT NOT NULL,
    data         TEXT NOT NULL               -- JSON
);
CREATE INDEX idx_msg_topic_offset ON messages (topic, offset_ms);

-- There is NO separate telemetry table. Completed-lap telemetry lives in the
-- `messages` table as `telemetryLap:{driver}:{lap}` rows, whose `data` is a JSON
-- array of samples [distPct, speed, rpm, gear, throttle, brake, t_ms_rel]
-- (t_ms_rel = offset from lap start).

CREATE TABLE processing_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
```

**Topic naming convention**

- Global topics: `trackStatus`, `weatherData`, `clock`, `standings`, etc.
- Per-driver topics: `driverLaps:44`, `driverGap:1`, `driverStatus:63`, `driverLapClassification:16`, etc.
- Live-only (= not saved to DB): `liveTelemetry:44` is emitted during playback but not persisted.

**Topic catalog (`f1_signalr_topics.json`)**

`f1_signalr_topics.json` (at the fixed data home) is a per-topic catalog. For each topic it records:

| Field | Meaning |
|-------|---------|
| `status` | `subscribed` (a processor handles it) / `received` (arrived but unhandled) / `unseen` (known baseline, absent this session) |
| `listeners` | the processor classes that subscribe to it (from the message-bus handler map) |
| `outputs` | the topics that processing produces from it (derived at runtime — a re-entrant emit inside a handler is recorded as an output of the current input topic) |
| `captured` | whether it is a raw F1 topic persisted to `live.jsonl` |
| `lastSeen` | the most-recent session it appeared in |
| `note` | a user-editable note, preserved across runs |

The existing topic-discovery alert is unchanged: when a genuinely new topic arrives that no processor handles, the app warns and sends a developer notification (`ntfy.newTopicDetected`, on by default; see [Settings](#settings)).

**Static-asset cache-busting**

Static asset URLs in templates are versioned automatically by file mtime via a Jinja `asset()` helper (`/static/<path>?v=<mtime>`) — there are no hand-bumped `?v=` tags. `index.html` is a Jinja template.

**CarData.z channel mapping**

| Channel | Value |
|---------|-------|
| 0 | RPM |
| 2 | Speed (km/h) |
| 3 | Gear |
| 4 | Throttle (0-100) |
| 5 | Brake (0-100) |

Telemetry data is streamed at roughly 3-4Hz. Position data is also streamed at roughly same frequency and these two samples are mapped together to assign a track position to each telemetry sample.

## Power-user & developer notes

Features that exist but aren't called out in the main tour:

- **Update-available indicator** — the home page polls the latest GitHub release
  (`GET /api/v1/version` → `check_latest_release()`) and shows an "update available" hint
  when the running version is behind.
- **URL parameters**: `?year=<year>&event=<event key>&session=<session>` opens a session directly; `?mode=live` follows the
  live edge and `?mode=start` opens from the start (the home page's "from start" links use it).
- **Interactive focus** — clicking a car marker on the track map, or a standings row, focuses
  that driver in the two-driver Dashboard.
- **Best-sector toggle** — clicking a sector header in standings swaps that `S{n}` column for
  its best-sector `BS{n}` value (and back).
- **Client-side persistence** — the commentary **volume** is remembered across sessions
  (`localStorage`); every session deliberately **opens muted** (browser autoplay policy); the
  season schedule is cached with a 24 h TTL.
- **Tile partial parameters**: the templates in `templates/components/tiles/` take `size_class`, the
  CSS size class added to the tile's root element: `w-<n>` is the tile's flex share of a row's width,
  `h-<n>` its flex share of a column's height (the values defined in `static/css/base.css`). Each
  partial has a `w-<n>` default. `standings` and `track_map` also take `title`.
- **Frontend namespace**: `window.F1Unleashed` is the only application namespace
  (`static/js/utils/namespace.js`, loaded first on every page that loads scripts; `/help` loads none).
  Inter-module handles live under
  it: `config` (the server-rendered session id and type), `settings` (the trimmed client
  settings: `teamRadioAutoplay` and `alerts.favouriteDrivers`/`favouriteTeams`, and `metrics.clientBeacon`), `messageBus`,
  `metrics` (the performance collector described under [Client performance metrics](#client-performance-metrics)),
  `colors.{team,defaultCar}` (read at use, they change after the colour fetch), `playback`
  (`togglePlayPause`, `seekToOffset`, `seekLive`, `syncSeek`), `audio` (`toggleMute`,
  `handleVolumeChange`, `applyAudioDelay`, `resetAudioToSync`, `playTeamRadio`,
  `stopTeamRadio`, …), `ui` (`escapeHtml`, `ensureModal`, `openSettings`, `openPlayerHelp`), `tiles`
  (`trackMap.{mountMini,setMiniFocus,unmountMini,setRainContours,repositionCompass}`,
  `dashboard.{focus,select}`, `mapStatus`), `home` (the home-page handlers) and `dev`
  (console aids such as `telemetryToggleLap`, `setSpeed`, `syncDrift`). The in-repo libraries
  `PositionSwap`, `CornerLabelLayout` and `AacFmp4` stay `window` exports. The full settings
  object stays private to the settings dialog. The scripts that are not wrapped in an IIFE
  (`base.js`, `home.js`, `settings.js` and `components/map_status.js`) still leave their
  top-level declarations in the page's global scope, a frozen set pinned by
  `tests/fixtures/815B/column0_names.json` and checked by `tests/test_815B_red_scan.py`:
  `base.js` has `loadTeamColors`, `togglePlayPause`, `seekToOffset` and `seekLive`; `home.js`
  has 76 (including `handleLogin`, `closeLoginModal` and `closeSessionPopover`); `settings.js`
  has 21; `map_status.js` has 9. Call the playback and audio functions through the namespace.
- **Dev tool note**: `tools/devTools/telemetryLapViewer.js` lives outside the git repository
  and was edited to call `window.F1Unleashed.dev.telemetryToggleLap`, so it works only on
  builds that include the namespacing.
- **Debug / utility routes** — `GET /api/v1/livetiming/meetings/{year}/debug` (raw feed),
  `GET /health`, `GET /browser` (301 → `/`).
- **Advanced settings**: a collapsed section in the settings dialog for scheduler timing and
  raw-topic subscription lists; see [Settings](#settings).
- **Manual track-map calibration**: `POST /api/v1/tracks/{year}/{cache_key}/calibration`
  accepts a manual rotation/offset/scale override for a circuit's generated map, for the rare
  case the automatic GPS fit needs correcting by hand.

---

## Release history

### v3.0.0 · 2026-12-05

#### Analysis and timing

- **Analysis service**: a new service that pushes real-time notifications to your app.
- **Live predictions**: lap time and qualifying order, predicted during hot laps.
- **Pit stop time loss**: measured against actual stops in the race.
- **Timing**: improved colour coding.
- **Animated position swaps**: when a driver overtakes another, an animation and highlight in the standings show immediately what happened.

#### Track, telemetry and weather

- **New track maps**: built from official FIA documents and calibrated automatically for each event.
- **Telemetry and position processing**: smoother animations and better placement.
- **Weather**: better forecasts and rain tiles. The weather radar shows how rain is moving near the circuit.

#### Live sessions and audio

- **Live session detection**: F1's stream is monitored from one hour before the scheduled session time.
- **Faster reconnections** when a connection drops.
- **Audio capture**: more reliable download, and better sync between audio and data.

#### Replay and playback

- **Reprocessing**: a previously captured session is now processed much faster, normally in under a minute (slightly more for races).
- **Instant seek** during playback.

#### Installation, login and notifications

- **Docker**: the whole app runs inside a container, with easier installation and configuration and no dependencies to install.
- **Login**: better management of expiring or expired tokens, with notifications.
- **Push notifications**: ntfy, Discord or Slack tell you when a session is about to start, when it goes live and when your login token is about to expire.
- **Update checker**: tells you when a new version is available.

Each release is named after the Grand Prix it was built for — like a team bringing a new
upgrade package to a race weekend. Weekend dates are the 2026 F1 calendar.

### v1.0.0 — "Monte Carlo" · 2026-06-07
*Monaco Grand Prix (round 6, Monte Carlo — race day).*

> Our first official race of the season, after a long winter (and spring!) of pre-season testing.

The first public release: live capture + replay of F1 timing in the browser, the per-session
UI (Practice / Qualifying / Race), synchronised commentary audio, the track map, standings
with lap classification and tyre history, the telemetry tile, race control and championship.

### v1.1.0 — "Barcelona upgrade" · 2026-06-14
*Spanish Grand Prix (round 7, Barcelona — race day).*

> After the winding streets of Monte Carlo, several upgrades are needed for Barcelona.

A stability and correctness package: telemetry lap-numbering and fixed-width mini-sector fixes,
qualifying per-part (Q1/Q2/Q3) correctness, render throttling to cure UI freezes, and
knockout-zone / personal-best fixes.

### v1.2.0 — "Spielberg upgrade" · 2026-06-25
*Austrian Grand Prix weekend (round 8, Spielberg) — shipped before FP1. The Austrian weekend
was a release frenzy: an upgrade before running, fixes on Saturday, and the next upgrade after
the race.*

> In Austria, with such a small lap, any mistakes can be costly. Time to bring out a new upgrade.

- In-app **settings** dialog (JSON store) replacing `.env`.
- **Status footer + data-health monitor** (TIMING / TELEMETRY / POSITION over on-track cars).
- Weather **Current Conditions** rename + live-captured **15/30/60-minute forecast** widget.
- Home-footer redesign with the in-app docs page; `f1_signalr_topics.json` topic catalog.

### v1.2.1 — "Spielberg fixes" · 2026-06-27
*Austrian Grand Prix weekend — the Saturday, before qualifying.*

> Interesting testing results in Austria on Friday. We had to do a few changes before Qualifying.

An audio overhaul mid-weekend: unified live + replay audio via **MSE** (the client transmuxes
ADTS-AAC → fMP4), exact-frame seeking, windowed loading, a steadier PDT anchor, and the manual
**Delay** box.

### v1.3.0 — "Silverstone upgrade" · 2026-06-29
*Shipped the day after the Austrian GP race — the "Silverstone upgrade" for the British Grand
Prix (round 9, race 5 July).*

> After the success in Austria it's time to bring out our newest upgrade, in time for Silverstone.

- **Automatic audio sync** — commentary anchored to the broadcast PDT of ffmpeg's first
  captured segment (the Delay box becomes a fallback).
- **Robust live-edge cap** — data clock capped to the captured-file audio edge, with a
  soft-couple stall-release.
- **Video-sync race anchoring** — ENTER snaps to the scheduled start / lights-out. *(The
  OCR-based video sync was replaced in v2.0 by [SYNC TO](#sync-to-a-tv-broadcast).)*

### v2.0.0 — "Spa-Francorchamps" · 2026-07-16
*Eve of the Belgian Grand Prix weekend (round 10, Spa-Francorchamps — race 19 July).*

> We're in Spa! New livery, more powerful engine, better gearbox, improved aero. A lot of upgrades.

The big one:

- **Live Dashboard view** — two-driver gauges + lap-time forecast and live telemetry trace (P/Q), and a race battle
  panel + zoomed self-centring mini-map (Races).
- **Auto-select** — server-picked watch pair per session type.
- **Qualifying** lap-time forecast + predicted-position rework.
- **Pecking-order predictor**; **pit-stop time-loss** (prediction + in-race measurement).
- **Position reconstruction (early)** — when GPS position data is missing or unreliable
  (notably around the pit lane), estimate position from telemetry by matching the speed trace to
  a circuit signature. Still unreliable and prone to frequent corrections; surfaced with
  data-quality warnings.
- **SYNC TO** replaces the OCR video sync; smooth marker interpolation; no-spoiler scrubber.
- Split in-app **user guide** + **Help** modal.


### v2.0.1 — "Budapest upgrade" · 2026-07-24
*Hungarian Grand Prix weekend (round 11, Hungaroring / Budapest).*

> A maintenance upgrade for Budapest: quicker, lighter, and less spoiler-y.

- **Faster, seek-safe replay** — instant seeking hardened (a unified restore-render gate;
  radio, race-start and pecking-order state now seek cleanly) and the preprocess pass is a
  single scan — clock / start / duration come from the DB, dropping the bounds + progress
  pre-scans.
- **Lighter memory** — completed-lap telemetry sample buffers are pruned to the open lap.
- **No-spoiler rule removed** — every scrubber event marker shows from the start, and the
  scrubber end no longer withholds the compressed post-chequered tail.
- **Mute fix** — the M-key mute is strictly bare-key; Cmd / Ctrl / Alt + M no longer mute.
- **First-run install** — `f1unleashed.sh install` / `f1unleashed.bat install` bootstraps the
  venv so a fresh checkout starts out-of-the-box.
- **Docs** — README / DOCUMENTATION / in-app guide corrections, Windows-launcher docs, and
  logo + buy-me-a-coffee polish.


### v2.0.2 — "Budapest hotfix" · 2026-07-24
*Hungarian Grand Prix weekend — a same-day fix during FP1.*

> Fixed live: the track map (and the traces + predictions riding on it) on the Hungaroring.

- **Track map on circuits where Location ≠ Circuit name** — the client fetches the circuit
  SVG by `Circuit.ShortName` ("Hungaroring") while the asset and the server-side geometry
  keyed on Location ("Budapest"), so the client 404'd the SVG and the map went blank —
  taking the live telemetry traces and lap predictions (which need its corner geometry) with
  it. Renamed `Budapest.svg → Hungaroring.svg` and mapped the server's Location lookup onto
  it, so client and server resolve the same file.

### v2.1.0 — "Madrid special livery" · 2026-09-12

> Live-audio reconnect fix, a faster standings tile, weather moved server-side, and the
> container-based browser login actually works now.

- **Live-topic truncation on reconnect** — a websocket reconnect could serve every live
  topic (Race Control Messages included) capped at a stale ceiling until the next tick;
  the ceiling now refreshes immediately on every live (re)connect.
- **Standings tile performance** — replaced the full table rebuild on every update with
  in-place DOM patching; falls back to a full rebuild only when the driver order actually
  changes.
- **Weather moved server-side** — forecast slot selection, tile SVG generation, and
  condition icons (now static files) all moved off the client; the client is a pure
  listener.
- **Track map coordinates fixed** — the circuit's real-world S/F coordinates weren't being
  resolved for most events, breaking anything downstream needing them (weather extent).
- **Docker container login fixed** — the embedded browser login inside the container was
  stuck on a spinner; pywebview's default ephemeral browsing mode meant it never had
  working local storage.
- **Settings hardening** — the weather-radar API key is no longer exposed by the settings
  endpoint; season-schedule and audio-debug data no longer linger in the browser's local
  storage.
- **Internal** — a full pass removing investigation-history comments from the codebase
  ahead of the public release.

---

## Future developments

Data analysis and predictions are the hardest part of this project. 

Not only is the available data very sparse, when compared to each teams own telemetry, but there are data outages on occasion (GPS failures, telemetry failures, timing data delays, etc.). 

But, as much as possible, I'll work to enrich the analysis of the data and provide what I hope is a better viewing experience for the Formula 1 fans.

For what has shipped so far, see [Release history](#release-history) above.

### Planned features

- **Session summary / highlights** (= post-session recap: fastest lap, longest stint, biggest gap closes, position changes, podium).
- **Lift-and-coast** detection.
- **Tyre-saving** detection.
- **Pit windows** (SC / VSC opportunity detection).
- **Pit-strategy** predictions and simulations.
- **Dry/wet** tyre crossover identification.

---

## Support the project

F1 Unleashed is a free, personal project built to make watching Formula 1 better. If it
improves your race weekends, you can support it by buying me a coffee:

<p align="left"><a href="https://www.buymeacoffee.com/f1unleashed" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me a Coffee" style="height: 40px !important;width: auto !important;"></a></p>


<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="static/images/icons/logo_light.svg">
    <img alt="F1Unleashed" src="static/images/icons/logo_dark.svg" width="120">
  </picture>
</p>
