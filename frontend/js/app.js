"use strict";

const $ = (id) => document.getElementById(id);
const groups = [
  ["Eye closure", [
    ["eye_enabled", "Enable eye monitoring", "Detect sustained closure using EAR.", "bool"],
    ["ear_threshold", "EAR threshold", "Below this ratio, eyes are considered closed.", .05, .5, .01],
    ["eye_warning_seconds", "Warning after (seconds)", "Early visual warning.", .2, 15, .1],
    ["eye_critical_seconds", "Critical after (seconds)", "Must exceed warning duration.", .3, 30, .1],
    ["brightness_adaptation", "Adapt to lighting", "Reduce EAR threshold in dim light. Experimental; off by default.", "bool"],
  ]],
  ["Yawning", [
    ["yawn_enabled", "Enable yawn monitoring", "One completed mouth opening counts as one yawn.", "bool"],
    ["mar_threshold", "MAR threshold", "Above this ratio, mouth is considered open.", .1, 2, .05],
    ["yawn_min_seconds", "Minimum yawn (seconds)", "Mouth must stay open this long before closing.", .3, 15, .1],
    ["yawn_count", "Yawns for critical alert", "Completed yawns within the time window.", 2, 10, 1],
    ["yawn_window_seconds", "Time window (seconds)", "Old yawns expire outside this window.", 10, 300, 1],
  ]],
  ["Head pose · Experimental", [
    ["pose_enabled", "Enable inattention monitoring", "Optional; off by default. Accuracy improvements are future work.", "bool"],
    ["yaw_left_degrees", "Left limit (degrees)", "Negative yaw direction.", 5, 70, 1],
    ["yaw_right_degrees", "Right limit (degrees)", "Positive yaw direction.", 5, 70, 1],
    ["pitch_up_degrees", "Up limit (degrees)", "Negative pitch direction.", 5, 60, 1],
    ["pitch_down_degrees", "Down limit (degrees)", "Positive pitch direction.", 5, 60, 1],
    ["pose_warning_seconds", "Warning after (seconds)", "Continuous time beyond a direction limit.", .2, 15, .1],
    ["pose_critical_seconds", "Critical after (seconds)", "Must exceed warning duration.", .3, 30, .1],
  ]],
  ["Alerts & display", [
    ["cooldown_seconds", "Incident cooldown (seconds)", "Per reason; ongoing warnings are never hidden.", 1, 120, 1],
    ["sound_enabled", "Enable sound alarm", "Browser audio; activated by Start monitoring.", "bool"],
    ["show_landmarks", "Show face landmarks", "Overlay landmark dots in the video.", "bool"],
  ]],
];
let status = null;
let connected = false;
let busy = false;
let initialized = false;
let streamActive = false;
let lastEvents = 0;
let lastEventKey = null;
let audio = null;
let alarmTimer = null;
let muted = false;
let availableVideos = 0;
let sessions = [];
let selectedSession = "";
let lastSessionsKey = null;
let pendingDelete = null;
const history = [];

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options, headers: { "Content-Type": "application/json", ...options.headers },
  });
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      const body = await response.json();
      message = Array.isArray(body.detail)
        ? body.detail.map((item) => `${item.loc.slice(1).join(".")}: ${item.msg}`).join(" · ")
        : body.detail || message;
    } else {
      message = await response.text() || message;
    }
    throw new Error(message);
  }
  return response.json();
}

function notice(message, success = false) {
  $("notification").textContent = message;
  $("notification").classList.remove("hidden");
  $("notification").classList.toggle("success", success);
}

function buildSettings() {
  for (const [title, fields] of groups) {
    const section = document.createElement("fieldset");
    section.className = "settings-group";
    const legend = document.createElement("legend");
    legend.textContent = title;
    section.append(legend);
    for (const [key, name, help, min, max, step] of fields) {
      const row = document.createElement("div");
      row.className = "setting-row";
      const label = document.createElement("label");
      label.htmlFor = `setting-${key}`;
      label.textContent = name;
      const hint = document.createElement("small");
      hint.textContent = help;
      hint.id = `help-${key}`;
      label.append(hint);
      const input = document.createElement("input");
      input.id = `setting-${key}`;
      input.name = key;
      input.setAttribute("aria-describedby", hint.id);
      if (min === "bool") {
        input.type = "checkbox";
      } else {
        input.type = "number";
        input.min = min;
        input.max = max;
        input.step = step;
        input.required = true;
      }
      row.append(label, input);
      section.append(row);
    }
    $("setting-fields").append(section);
  }
}

function fillSettings(settings) {
  for (const [, fields] of groups) {
    for (const [key, , , kind] of fields) {
      const input = $(`setting-${key}`);
      if (kind === "bool") input.checked = settings[key];
      else input.value = settings[key];
    }
  }
}

function readSettings() {
  const settings = {};
  for (const [, fields] of groups) {
    for (const [key, , , kind] of fields) {
      const input = $(`setting-${key}`);
      settings[key] = kind === "bool" ? input.checked : Number(input.value);
    }
  }
  return settings;
}

function setSourceUi(resetMirror = false) {
  const video = $("source-kind").value === "video";
  $("camera-index").classList.toggle("hidden", video);
  $("video-name").classList.toggle("hidden", !video);
  $("refresh-videos").classList.toggle("hidden", !video);
  const locked = status && ["checking", "preview", "monitoring"].includes(status.mode);
  $("source-hint").textContent = locked
    ? "Source selection is locked. Click Stop before switching cameras or videos."
    : video ? availableVideos
      ? "Choose a local sample video. Refresh videos reloads files from data/samples/. No uploads."
      : "No sample videos found. Add an MP4, AVI, MOV or MKV to data/samples/, then click Refresh videos."
    : "The backend accesses your local camera only after you click Check source.";
  if (resetMirror) $("mirror").checked = !video;
  $("video").classList.toggle("mirrored", $("mirror").checked);
}

async function refreshVideos() {
  const { videos } = await api("/api/sources");
  const previous = $("video-name").value;
  availableVideos = videos.length;
  $("video-name").replaceChildren();
  for (const name of videos) {
    const option = document.createElement("option");
    option.value = name;
    option.textContent = name;
    $("video-name").append(option);
  }
  if (!videos.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No sample videos found";
    $("video-name").append(option);
  } else if (videos.includes(previous)) {
    $("video-name").value = previous;
  }
  setSourceUi();
  updateButtons();
}

function updateButtons() {
  const active = status && ["checking", "preview", "monitoring"].includes(status.mode);
  $("check").disabled = !connected || busy || status?.mode === "monitoring"
    || ($("source-kind").value === "video" && !availableVideos);
  $("start").disabled = !connected || busy || status?.mode !== "preview" || !status.ready;
  $("stop").disabled = !connected || busy || !(active || status?.mode === "error");
  for (const id of ["source-kind", "camera-index", "video-name"]) {
    $(id).disabled = busy || Boolean(active);
  }
  $("check").textContent = status?.mode === "checking" ? "Checking…" : "1. Check source";
  $("refresh-videos").disabled = !connected || busy || Boolean(active);
  updateHistoryButtons();
  setSourceUi();
}

function updateHistoryButtons() {
  const blocked = !connected || busy || status?.mode === "monitoring";
  $("delete-session").disabled = blocked || !selectedSession;
  $("clear-history").disabled = blocked || !sessions.length;
  $("session-export").classList.toggle("disabled", !selectedSession);
  $("session-export").setAttribute("aria-disabled", String(!selectedSession));
  $("session-export").href = selectedSession
    ? `/api/events.csv?session_id=${encodeURIComponent(selectedSession)}` : "/api/events.csv";
}

async function command(path, body = undefined) {
  busy = true;
  updateButtons();
  try {
    status = await api(path, { method: "POST", body: body ? JSON.stringify(body) : undefined });
    $("notification").classList.add("hidden");
    render(status);
    if (path === "/api/start") selectedSession = status.session.id;
    lastEvents = 0;
  } catch (error) {
    notice(error.message);
  } finally {
    busy = false;
    updateButtons();
  }
}

function tone() {
  if (!audio || audio.state !== "running") return;
  const oscillator = audio.createOscillator();
  const volume = audio.createGain();
  const now = audio.currentTime;
  oscillator.type = "sine";
  oscillator.frequency.setValueAtTime(740, now);
  oscillator.frequency.linearRampToValueAtTime(980, now + .25);
  volume.gain.setValueAtTime(0, now);
  volume.gain.linearRampToValueAtTime(.12, now + .04);
  volume.gain.linearRampToValueAtTime(0, now + .55);
  oscillator.connect(volume);
  volume.connect(audio.destination);
  oscillator.start(now);
  oscillator.stop(now + .6);
  oscillator.onended = () => { oscillator.disconnect(); volume.disconnect(); };
}

function alarm(active) {
  if (active && !alarmTimer) {
    tone();
    alarmTimer = setInterval(tone, 1500);
  } else if (!active && alarmTimer) {
    clearInterval(alarmTimer);
    alarmTimer = null;
  }
}

function formatTime(seconds) {
  const total = Math.floor(seconds || 0);
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function render(data) {
  const active = ["preview", "monitoring"].includes(data.mode);
  if (active && data.source_kind && $("source-kind").value !== data.source_kind) {
    $("source-kind").value = data.source_kind;
    setSourceUi(true);
  }
  if (active && !streamActive) {
    $("video").src = `/api/stream?t=${Date.now()}`;
    streamActive = true;
  } else if (!active && streamActive) {
    $("video").removeAttribute("src");
    streamActive = false;
  }
  $("video").classList.toggle("hidden", !active);
  $("video-empty").classList.toggle("hidden", active);
  $("video-badge").classList.toggle("hidden", !active);
  $("mode-label").textContent = data.mode.toUpperCase();
  $("status-message").textContent = data.message;
  $("fps").textContent = active ? `${data.fps.toFixed(1)} FPS` : "— FPS";
  const metrics = active ? data.metrics : null;
  $("face-label").textContent = metrics ? "Face landmarks detected" : active ? "No face in view" : "Face detection pending";
  $("camera-check").classList.toggle("ok", active);
  $("face-check").classList.toggle("ok", Boolean(metrics));
  $("ready-check").classList.toggle("ok", data.ready);
  const assessment = data.assessment;
  const state = data.mode === "monitoring" ? assessment.state || "no_face"
    : data.mode === "preview" ? data.ready ? "ready" : "no_face"
    : data.mode;
  const titles = {
    idle: "Standing by", checking: "Checking source", ready: "Ready to start",
    normal: "Normal", warning: "Warning", critical: "Critical alert",
    no_face: "Face unavailable", error: "System unavailable", ended: "Session ended",
  };
  $("state-card").dataset.state = state;
  $("state-title").textContent = titles[state] || "Standing by";
  $("state-description").textContent = assessment.reasons?.length
    ? assessment.reasons.join(" · ")
    : state === "normal" ? "No configured alert condition detected."
    : state === "ready" ? "Camera and landmarks are responding."
    : state === "no_face" ? "Look straight ahead in good lighting."
    : state === "error" ? "Check the source or server logs and retry."
    : "Complete the readiness check.";
  $("state-caption").textContent = data.mode === "monitoring"
    ? state === "no_face" ? "Assessment paused — not normal" : "Time-based assessment active"
    : "Assessment inactive";
  const threshold = assessment.ear_threshold ?? data.settings.ear_threshold;
  $("ear").textContent = metrics ? metrics.ear.toFixed(3) : "—";
  $("mar").textContent = metrics ? metrics.mar.toFixed(3) : "—";
  $("ear-bar").value = metrics?.ear || 0;
  $("mar-bar").value = metrics?.mar || 0;
  $("ear-limit").textContent = data.settings.eye_enabled ? `Threshold ${threshold.toFixed(3)}` : "Detector disabled";
  $("mar-limit").textContent = data.settings.yawn_enabled ? `Threshold ${data.settings.mar_threshold.toFixed(2)}` : "Detector disabled";
  $("eye-duration").textContent = `${(assessment.eye_seconds || 0).toFixed(1)}s closed`;
  $("pose-duration").textContent = data.settings.pose_enabled ? `${(assessment.pose_seconds || 0).toFixed(1)}s looking away` : "Detector disabled";
  $("yawns").textContent = `${assessment.yawns || 0} recent yawns`;
  $("yaw").textContent = metrics && data.settings.pose_enabled ? `${metrics.yaw.toFixed(1)}°` : "—";
  $("pitch").textContent = metrics && data.settings.pose_enabled ? `${metrics.pitch.toFixed(1)}°` : "—";
  $("light").textContent = metrics ? metrics.brightness < 50 ? "LOW LIGHT" : metrics.brightness < 100 ? "DIM LIGHT" : "BRIGHT" : "LIGHT —";
  $("duration").textContent = formatTime(data.session?.duration_seconds);
  $("incident-count").textContent = data.session?.incident_count || 0;
  $("no-face-time").textContent = `${Math.round(data.session?.no_face_seconds || 0)}s`;
  $("session-label").textContent = data.session ? data.mode === "monitoring" ? "LIVE SESSION" : "LAST SESSION" : "NO SESSION";
  const counts = Object.entries(data.session?.counts || {});
  $("session-counts").textContent = counts.length ? counts.map(([reason, count]) => `${reason}: ${count}`).join(" · ")
    : data.session ? "No critical incidents in this session." : "Your session summary will appear here.";
  $("mute").textContent = muted ? "Muted" : data.settings.sound_enabled ? "Sound on" : "Sound off";
  $("mute").setAttribute("aria-pressed", String(muted));
  $("mute").setAttribute("aria-label", muted ? "Unmute alarm" : "Mute alarm");
  alarm(connected && data.mode === "monitoring" && state === "critical" && data.settings.sound_enabled && !muted);
  if (metrics) history.push({ time: Date.now(), ear: metrics.ear, mar: metrics.mar });
  else history.push({ time: Date.now(), ear: null, mar: null });
  while (history.length && Date.now() - history[0].time > 30000) history.shift();
  drawTrend();
  updateButtons();
}

function drawTrend() {
  const canvas = $("trend");
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  ctx.strokeStyle = "#26352b";
  ctx.lineWidth = 1;
  for (let y = 12; y < height; y += 24) {
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(width, y); ctx.stroke();
  }
  const now = Date.now();
  for (const [key, max, color] of [["ear", .5, "#c5ef69"], ["mar", 1.5, "#7ccda5"]]) {
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let drawing = false;
    for (const item of history) {
      if (item[key] === null) { drawing = false; continue; }
      const x = width * (1 - (now - item.time) / 30000);
      const y = height - 5 - Math.min(item[key] / max, 1) * (height - 10);
      if (drawing) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      drawing = true;
    }
    ctx.stroke();
  }
}

function renderHistorySummary() {
  const session = sessions.find((item) => item.id === selectedSession);
  $("history-summary").replaceChildren();
  if (!session) {
    $("history-summary").textContent = "Start monitoring to create your first session.";
    return;
  }
  for (const [label, value] of [
    ["Started", new Date(session.started_at).toLocaleString()],
    ["Source / state", `${session.source} · ${session.status}`],
    ["Monitoring time", session.status === "imported" ? "Unavailable (imported)" : formatTime(session.duration_seconds)],
    ["Critical incidents", String(session.incident_count)],
  ]) {
    const item = document.createElement("div");
    item.textContent = label;
    const strong = document.createElement("strong");
    strong.textContent = value;
    item.append(strong);
    $("history-summary").append(item);
  }
  const note = document.createElement("p");
  note.className = "session-note";
  note.textContent = session.status === "imported"
    ? `Imported from the earlier shared history. ${session.missing_snapshots || 0} snapshot(s) unavailable.`
    : `${Math.round(session.no_face_seconds)}s with face unavailable. Settings and changes are saved in this session's session.json.`;
  $("history-summary").append(note);
}

async function renderSessions() {
  sessions = await api("/api/sessions");
  if (!sessions.some((item) => item.id === selectedSession)) selectedSession = sessions[0]?.id || "";
  const key = JSON.stringify(sessions.map((item) => [item.id, item.status, item.source]));
  if (key !== lastSessionsKey) {
    lastSessionsKey = key;
    $("session-select").replaceChildren();
    if (!sessions.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "No sessions yet";
      $("session-select").append(option);
    }
    for (const session of sessions) {
      const option = document.createElement("option");
      option.value = session.id;
      option.textContent = `${new Date(session.started_at).toLocaleString()} · ${session.source} · ${session.status}`;
      $("session-select").append(option);
    }
  }
  $("session-select").value = selectedSession;
  renderHistorySummary();
  updateHistoryButtons();
  await renderEvents();
}

async function renderEvents() {
  const requested = selectedSession;
  const events = requested ? await api(`/api/events?session_id=${encodeURIComponent(requested)}`) : [];
  if (requested !== selectedSession) return;
  const key = requested + JSON.stringify(events);
  if (key === lastEventKey) return;
  lastEventKey = key;
  const list = $("event-list");
  list.replaceChildren();
  if (!events.length) {
    const box = document.createElement("div");
    box.className = "empty-events";
    const icon = document.createElement("span"); icon.textContent = "◎";
    const title = document.createElement("h3"); title.textContent = "No incidents recorded";
    const help = document.createElement("p"); help.textContent = requested
      ? "This session has no critical incidents." : "Start monitoring to create a session. Preview checks do not record incidents.";
    box.append(icon, title, help); list.append(box);
    return;
  }
  for (const event of events) {
    const row = document.createElement("div"); row.className = "event-row";
    const name = /^[a-f0-9]{32}\.jpg$/.test(event.snapshot) ? event.snapshot : "";
    const image = document.createElement(name ? "img" : "span");
    if (name) {
      image.src = `/api/sessions/${encodeURIComponent(requested)}/snapshots/${encodeURIComponent(name)}`;
      image.alt = `Incident snapshot: ${event.reason}`;
      image.loading = "lazy";
    } else {
      image.className = "event-snapshot-missing";
      image.textContent = "Snapshot unavailable";
    }
    const detail = document.createElement("div"); detail.className = "event-detail";
    const title = document.createElement("strong"); title.textContent = event.reason;
    const measurements = document.createElement("p");
    measurements.textContent = `EAR ${event.ear} · MAR ${event.mar} · Yaw ${event.yaw}° · Pitch ${event.pitch}°`;
    detail.append(title, measurements);
    const time = document.createElement("div"); time.className = "event-time";
    time.textContent = new Date(event.timestamp).toLocaleString();
    if (name) {
      const link = document.createElement("a");
      link.href = image.src; link.target = "_blank"; link.rel = "noopener"; link.textContent = "View snapshot ↗";
      time.append(link);
    }
    row.append(image, detail, time); list.append(row);
  }
}

function showPanel(name) {
  const panel = ["overview", "incidents", "how-it-works"].includes(name) ? name : "overview";
  for (const section of document.querySelectorAll(".tab-panel")) {
    section.classList.toggle("hidden", section.id !== panel);
  }
  for (const link of document.querySelectorAll("nav [data-panel]")) {
    const active = link.dataset.panel === panel;
    link.classList.toggle("nav-active", active);
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (panel === "overview") drawTrend();
}

function openDelete(sessionId = null) {
  const session = sessions.find((item) => item.id === sessionId);
  if (sessionId && !session) { notice("Select an available session first."); return; }
  pendingDelete = { id: sessionId, confirmation: sessionId ? "DELETE" : "CLEAR ALL" };
  $("delete-title").textContent = sessionId ? "Delete this session?" : "Clear all history?";
  $("delete-description").textContent = sessionId
    ? `Permanently delete the session from ${new Date(session.started_at).toLocaleString()}, including its summary, CSV and snapshots. This cannot be undone.`
    : `Permanently delete all ${sessions.length} recorded sessions, CSVs and snapshots, including imported history. This cannot be undone.`;
  $("delete-label").textContent = `Type ${pendingDelete.confirmation} to confirm`;
  $("delete-confirmation").value = "";
  $("delete-error").textContent = "";
  $("delete-confirm").disabled = true;
  $("delete-dialog").showModal();
  $("delete-confirmation").focus();
}

async function poll() {
  try {
    const data = await api("/api/status");
    connected = true;
    $("connection").classList.remove("offline");
    $("connection").lastChild.textContent = " Backend online";
    status = data;
    if (!initialized) {
      fillSettings(data.settings);
      initialized = true;
      if (data.settings_error) notice(data.settings_error);
    }
    render(data);
    if (Date.now() - lastEvents > 3000) {
      lastEvents = Date.now();
      try { await renderSessions(); }
      catch (error) { notice(`Incident history: ${error.message}`); }
    }
  } catch (error) {
    connected = false;
    alarm(false);
    $("connection").classList.add("offline");
    $("connection").lastChild.textContent = " Backend offline";
    $("state-card").dataset.state = "error";
    $("state-title").textContent = "Connection lost";
    $("state-description").textContent = "Assessment unavailable. Reconnecting…";
    $("state-caption").textContent = "Telemetry may be stale";
    $("video").removeAttribute("src");
    $("video").classList.add("hidden");
    $("video-empty").classList.remove("hidden");
    $("video-badge").classList.add("hidden");
    streamActive = false;
    $("status-message").textContent = error.message;
    updateButtons();
  } finally {
    setTimeout(poll, 350);
  }
}

buildSettings();
$("source-kind").addEventListener("change", () => { setSourceUi(true); updateButtons(); });
$("mirror").addEventListener("change", () => setSourceUi());
$("refresh-videos").addEventListener("click", async () => {
  try { await refreshVideos(); }
  catch (error) { notice(`Could not refresh videos: ${error.message}`); }
});
$("check").addEventListener("click", () => {
  if ($("source-kind").value === "camera" && !$("camera-index").checkValidity()) {
    $("camera-index").reportValidity(); return;
  }
  history.length = 0;
  command("/api/check", {
    kind: $("source-kind").value,
    camera_index: Number($("camera-index").value),
    video_name: $("video-name").value,
  });
});
$("start").addEventListener("click", async () => {
  let audioError = null;
  try {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) throw new Error("Web Audio is not supported.");
    audio = audio || new AudioContextClass();
    await audio.resume();
  } catch (error) {
    audioError = `Audio unavailable: ${error.message}. Visual alerts and logging still work.`;
  }
  await command("/api/start");
  if (audioError) notice(audioError);
  else if (audio && audio.state !== "running") notice("Audio is suspended. Visual alerts and logging still work.");
});
$("stop").addEventListener("click", () => { alarm(false); command("/api/stop"); });
$("mute").addEventListener("click", async () => {
  muted = !muted;
  if (!muted && audio) {
    try { await audio.resume(); } catch (error) { notice(`Audio unavailable: ${error.message}`); }
  }
  if (status) render(status);
});
$("settings-open").addEventListener("click", () => {
  if (status) fillSettings(status.settings);
  $("settings-error").textContent = "";
  $("settings-dialog").showModal();
});
$("settings-close").addEventListener("click", () => $("settings-dialog").close());
$("reset-settings").addEventListener("click", async () => {
  try {
    fillSettings(await api("/api/defaults"));
    $("settings-error").textContent = "Defaults loaded. Click Apply to activate them.";
  } catch (error) { $("settings-error").textContent = error.message; }
});
$("settings-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = event.submitter;
  submit.disabled = true;
  try {
    status = await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify({ settings: readSettings(), save: $("save-settings").checked }),
    });
    render(status);
    $("settings-dialog").close();
    notice($("save-settings").checked ? "Settings applied and saved on this machine." : "Settings applied for this server run.", true);
  } catch (error) { $("settings-error").textContent = error.message; }
  finally { submit.disabled = false; }
});
window.addEventListener("resize", drawTrend);
window.addEventListener("hashchange", () => showPanel(location.hash.slice(1)));
$("session-select").addEventListener("change", async () => {
  selectedSession = $("session-select").value;
  renderHistorySummary();
  updateHistoryButtons();
  try { await renderEvents(); }
  catch (error) { notice(`Could not load session incidents: ${error.message}`); }
});
$("session-export").addEventListener("click", (event) => {
  if (!selectedSession) event.preventDefault();
});
$("delete-session").addEventListener("click", () => openDelete(selectedSession));
$("clear-history").addEventListener("click", () => openDelete());
$("delete-cancel").addEventListener("click", () => $("delete-dialog").close());
$("delete-confirmation").addEventListener("input", () => {
  $("delete-confirm").disabled = $("delete-confirmation").value !== pendingDelete?.confirmation;
});
$("delete-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!pendingDelete || $("delete-confirmation").value !== pendingDelete.confirmation) {
    $("delete-error").textContent = "Enter the exact confirmation phrase.";
    return;
  }
  busy = true;
  $("delete-confirm").disabled = true;
  updateButtons();
  try {
    const url = pendingDelete.id ? `/api/sessions/${encodeURIComponent(pendingDelete.id)}` : "/api/sessions";
    const result = await api(url, {
      method: "DELETE", body: JSON.stringify({ confirmation: pendingDelete.confirmation }),
    });
    selectedSession = "";
    await renderSessions();
    $("delete-dialog").close();
    notice(result.message, true);
  } catch (error) {
    $("delete-error").textContent = error.message;
  } finally {
    busy = false;
    $("delete-confirm").disabled = $("delete-confirmation").value !== pendingDelete?.confirmation;
    updateButtons();
  }
});
refreshVideos().catch((error) => notice(`Could not load sources: ${error.message}`));
setSourceUi(true);
showPanel(location.hash.slice(1));
poll();
