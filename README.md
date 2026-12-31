# Driver Alert System

**A local-first dashboard for driver drowsiness and inattention detection.**

Driver Alert System combines facial measurements, time-based alert rules and local incident evidence
in a lightweight web application. Built with **FastAPI, MediaPipe, OpenCV and vanilla JavaScript**.
No cloud account, frontend build step or external API key is needed.

> **Demonstration prototype, not a safety-certified driving aid.** Thresholds are heuristic,
> not clinical recommendations. Do not interact with the dashboard while driving or rely
> on it to decide whether driving is safe.

![Driver Alert System dashboard](docs/dashboard.png)

**Understand the maths:** [EAR, MAR and alert timing](docs/calculations.md) —
with labelled diagrams, exact landmark indices and worked examples.

## Features

- **Readiness check:** verifies camera frames, initializes MediaPipe, and requires a face
  with valid measurements for 0.8 seconds before enabling monitoring.
- **Eye closure:** EAR with separate warning and critical durations; optional experimental
  lighting adaptation.
- **Yawning:** MAR with minimum mouth-open duration; one completed opening is one yawn.
  Repeated yawns inside a configurable window raise a critical alert.
- **Head pose (experimental):** optional 3D pitch/yaw detection with editable limits.
  Disabled by default; accuracy improvements are future work. Existing saved choices are respected.
- **Live dashboard:** local video preview, measurements, signal timeline, face visibility
  and normal/warning/critical states.
- **Editable settings:** validated numeric inputs, detector toggles, reset to defaults
  and optional settings persistence. Apply without restarting the server.
- **Session history:** each monitoring run gets its own summary, settings, CSV and snapshots.
  Select a session, export its incidents or delete history with typed confirmation.
- **Mirror preview:** on by default for webcams, off for videos; calculations and saved
  evidence stay unmirrored.
- **How it works:** a dedicated GUI section for EAR, MAR and alert timing.
- **Browser sound alarm:** user-activated audio with a mute control.
- **Webcam and local sample videos:** one source and one shared monitoring session per server.

## Quick start

Use **Python 3.12** (the tested runtime), including its `venv` support. On Linux or
macOS, run:

```bash
./setup.sh
./run.sh
```

Setup creates `.venv` if necessary and installs the runtime requirements. The run
script starts the local server; press Ctrl+C to stop it. Open **http://127.0.0.1:8000**.
The scripts clear inherited `PYTHONPATH` and `PYTHONHOME` to avoid mixing unrelated
Python packages into the environment.

Alternatively, or on Windows, set up and start the application manually:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

On Windows, use `py -3.12 -m venv .venv` and activate with
`.venv\Scripts\activate` instead. If using a shell with `PYTHONPATH` or
`PYTHONHOME` set, clear those variables before running the manual commands.

1. Choose **Live camera** and its index (usually `0`).
2. Click **Check source**. Allow camera access for the local Python process if your OS asks.
3. Face the camera in good light. Wait for all three readiness indicators.
4. Adjust **Settings** if needed, then click **Start monitoring**.
5. Click **Stop** to release the camera and review the session summary.

The backend, not the browser, captures the camera. A browser camera permission prompt
is therefore not normally needed. Preview mode never sounds an alarm or records incidents.
Keep the dashboard tab open for audio; visual detection/logging runs on the backend.

### A simple frontend and backend

There is **one Python server** and no frontend build command:

```text
Browser (HTML / CSS / JavaScript)
    -> Start, Stop and Settings requests
FastAPI backend, served by Uvicorn
    -> OpenCV captures frames
    -> MediaPipe locates facial landmarks once per frame
    -> Python calculates ratios and decides alert states
    -> Session folders store local evidence
Browser
    <- Video, measurements and alerts
```

FastAPI serves the frontend too. The browser displays results and plays the sound;
the backend performs detection and logging. No React, Docker, cloud deployment,
database or external accounts are required.

### Offline video

Place an existing `.mp4`, `.avi`, `.mov` or `.mkv` directly in `data/samples/`, click **Refresh videos**,
then select **Local sample video**. Arbitrary paths, URLs and uploads are not accepted.
Video plays once and stops at the end; run the check again to replay.
Timing uses wall-clock seconds during playback, not frame counts or original video timestamps.
The source controls are locked during checking, preview and monitoring.
Click **Stop** before switching sources. With no sample files, the dashboard explains
what to add and disables the video readiness check.

## Workflow

```mermaid
flowchart LR
    A[Select source] --> B[Check camera + detector]
    B --> C[Face ready]
    C --> D[Start session]
    D --> E[Single Face Mesh pass]
    E --> F[EAR / MAR + optional head pose]
    F --> G[Time-based alert rules]
    G --> H[Live status + audio]
    G --> I[Critical incident CSV + snapshot]
    D --> J[Stop + session summary]
```

| State | Meaning |
| --- | --- |
| Normal | No enabled detector currently meets an alert condition. Not proof of safe driving. |
| Warning | Eye closure / looking away exceeds the warning time, or a completed yawn was detected. |
| Critical | Sustained eye closure, looking away or repeated-yawn criteria are met. |
| Face unavailable | Valid measurements are absent. Assessment pauses; unfinished timers clear. |
| System unavailable | Capture, detector or storage failed. The error is visible; retry the source. |

A 0.5-second visual recovery delay prevents abrupt warning flicker.
Critical evidence is recorded once per continuous condition, with a per-reason cooldown
for recurring incidents. Cooldown never suppresses the visible critical state.

## Settings and measurements

- **EAR:** average of both eyes' two vertical distances divided by twice the horizontal width.
  Pixel coordinates avoid distorting ratios on non-square frames.
- **MAR:** the same six-point ratio applied to mouth landmarks. A qualifying opening is
  counted only when it closes; losing the face cancels an unfinished yawn.
- **Head pose (experimental):** six facial points and a fixed generic 3D face model feed OpenCV `solvePnP`.
  Rotation decomposition returns **degrees**, not degrees multiplied by 360.
  Negative yaw is left, positive yaw right; negative pitch up, positive pitch down,
  using an unmirrored feed. These are estimates from an uncalibrated camera.
- **Lighting adaptation:** when enabled, multiplies the chosen EAR threshold by `0.75`
  below brightness 50, `0.875` below 100, otherwise `1`. This heuristic does not
  make the system reliable in darkness; the dashboard displays the active threshold.

Default EAR is `0.22`, MAR `0.60`; eye warning/critical times are `1.0s / 2.5s`,
pose times `1.5s / 3.0s`, repeated yawns `3 in 60s`. Tune using live measurements
while stationary. Camera placement, glasses and individual faces affect these values.

**Apply** resets temporal detection state, including yawn history and cooldowns.
**Remember on this machine** saves validated settings in `data/settings.json`.
Otherwise changes last until the server exits. Invalid settings never replace active settings.
Audio mute is a separate per-tab control.

## Session history and storage

Only **Start monitoring** creates a session folder; readiness preview does not.
Even a session with no incidents gets a summary:

```text
data/sessions/<UTC-timestamp>-<unique-id>/
├── session.json     # Source, settings, changes, duration and incident counts
├── events.csv
└── snapshots/
```

Summaries are checkpointed every five seconds and at incidents, settings changes and stop.
After an unexpected server exit, unfinished sessions are marked **interrupted** on restart;
their duration reflects the last saved checkpoint.

In **History**, select a session to see its latest 50 incidents and export its complete CSV.
**Delete session** requires typing `DELETE`; **Clear all history** requires `CLEAR ALL`.
Both permanently remove the corresponding session evidence and are blocked during monitoring.

Earlier shared history is automatically imported into `legacy-<id>` folders on startup.
Snapshot files move with their incidents; the original CSV is retained as
`data/legacy-events.csv` for reference. Imported sessions have no reliable duration/settings
because the old format did not store them. Missing old snapshots are reported explicitly.
Clear all history also removes the retained legacy CSV. Migration runs once, so deleted
records do not reappear on restart.

## Project structure

```text
backend/
  main.py                 # FastAPI, local-only controls and streaming APIs
  config.py               # Validated detection settings
  detector/
    metrics.py            # MediaPipe, ratios and solvePnP
    pipeline.py           # Pure time-based detection state machine
  services/
    camera.py             # Single worker, readiness and session lifecycle
    event_logger.py       # Session files, migration, CSV, snapshots and deletion
frontend/
  index.html
  css/styles.css
  js/app.js
docs/
  calculations.md         # EAR, MAR and timing explanation
  diagrams/               # Original SVGs also used in the GUI
tests/                    # Detection, lifecycle, history and API tests
e2e/                      # Optional isolated browser tests
data/                     # Ignored runtime evidence, samples and settings
```

Original notebooks, datasets, media and model experiments are kept in a local archive
outside this repository. It is not needed to run the app and may contain private
credentials: **do not copy it into the repository or publish it**.
Revoke any previously exposed credentials; ignoring a file does not revoke a token.
There is no dependency on the archived YOLOv5 clone or phone models in V1.

### Local API

| Endpoint | Purpose |
| --- | --- |
| `GET /api/status` | Mode, measurements, assessment, settings and session summary |
| `GET /api/sources` | Available local sample videos |
| `POST /api/check` | Open source and run preview/readiness |
| `POST /api/start` / `POST /api/stop` | Session lifecycle |
| `PUT /api/settings` | Apply settings, optionally persist |
| `GET /api/defaults` | Default settings |
| `GET /api/stream` | MJPEG preview |
| `GET /api/sessions` | Persistent session summaries |
| `GET /api/events?session_id=...` | Latest 50 incidents in the selected session |
| `GET /api/events.csv?session_id=...` | Complete selected-session CSV |
| `GET /api/sessions/{id}/snapshots/{name}` | A selected-session image |
| `DELETE /api/sessions/{id}` | Delete one session with `{"confirmation":"DELETE"}` |
| `DELETE /api/sessions` | Clear history with `{"confirmation":"CLEAR ALL"}` |

Interactive API documentation: **http://localhost:8000/docs**.

## Development

Activate the virtual environment before running development commands (see Quick start),
then install the optional test and lint tools:

```bash
python -m pip install -r requirements.txt pytest==9.2.0 httpx==0.29.0 ruff==0.17.8
python -m ruff check backend tests e2e
python -m ruff format --check backend tests e2e
python -m pytest -q
```

Tests cover time-based alerts at different update rates, face loss, head direction
changes, yawn event counting, cooldowns, pose units/signs, settings validation,
camera readiness/failure, persistence, session isolation, migration, confirmed deletion,
CSV export and local request restrictions.
GitHub Actions runs lint, formatting and tests without a physical camera.
It checks the code only; it does not deploy the application.

Optional isolated browser tests (do not use your camera or change your saved settings):

```bash
python -m pip install -r requirements.txt pytest==9.2.0 httpx==0.29.0 playwright==1.66.1
python -m playwright install chromium
python -m pytest -q e2e
```

## Troubleshooting and privacy

- **Camera unavailable:** close other camera apps, check OS permissions and try another index.
- **No face:** improve lighting, remove obstructions and position the camera straight ahead.
  No-face status is not silently treated as normal.
- **Detector fails:** check terminal logs and the supported Python/dependency versions.
- **No sound:** enable sound, unmute and click Start. Browser autoplay restrictions,
  suspended tabs and OS volume can prevent audio; alarms are best-effort, not guaranteed.
- **Storage error:** check permissions/free space in `data/`. Errors stop monitoring visibly.
- **Port busy:** use another port, e.g. `--port 8001`.

Bind to **127.0.0.1**, use one Uvicorn worker and do not expose this app to a network.
There is no multi-user authentication. Local host/origin checks and security headers
reduce browser-originated misuse, but do not protect against untrusted software on your machine.
All viewers of the local app share the same source/settings/session.

Frames are processed locally. Only critical snapshots and CSV records persist; those
snapshots can contain identifiable faces. Stop the server before manually removing
runtime evidence, or use the confirmed History controls. Session summaries and incident
history survive restarts.
Runtime folders are ignored by Git. No analytics, remote fonts or CDN assets are used.

## Roadmap

1. **Personal EAR/MAR calibration:** measure natural open/closed baselines and suggest
   user-specific thresholds, with validation and explicit approval.
2. **Head rotation improvements:** verify real-camera landmark geometry, direction signs,
   neutral pose and smoothing. The current optional detector remains experimental.
3. **Mobile-phone detection:** optionally integrate the archived trained YOLO model.

No validated accuracy or safety claims yet.

## Contributor

[Siddhesh Waigankar](https://github.com/siddhesh-24)

## License

Original V1 application code is provided under the [MIT License](LICENSE).
Third-party dependencies and any local archived datasets/media retain their own licenses.
