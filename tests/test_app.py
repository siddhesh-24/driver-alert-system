import csv
import io
import json
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.detector.metrics import Measurements
from backend.main import create_app
from backend.services.camera import Monitor


@pytest.fixture
def monitor(tmp_path):
    return Monitor(tmp_path)


def test_readiness_guard_settings_save_and_validation(monitor):
    with TestClient(create_app(monitor)) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/status").json()["mode"] == "idle"
        assert client.post("/api/start").status_code == 409
        settings = Settings(ear_threshold=0.25).model_dump()
        response = client.put("/api/settings", json={"settings": settings, "save": True})
        assert response.status_code == 200
        assert Monitor(monitor.data).settings.ear_threshold == 0.25
        settings["eye_critical_seconds"] = 0.5
        assert client.put("/api/settings", json={"settings": settings}).status_code == 422
        assert monitor.settings.ear_threshold == 0.25


def test_local_origin_and_video_path_restrictions(monitor):
    with TestClient(create_app(monitor)) as client:
        assert (
            client.post("/api/check", headers={"Origin": "https://evil.example"}).status_code == 403
        )
        assert client.get("/api/status", headers={"Host": "evil.example"}).status_code == 400
        assert (
            client.post(
                "/api/check", json={"kind": "video", "video_name": "../token.json"}
            ).status_code
            == 422
        )
        assert client.get("/api/snapshots/not-a-snapshot.jpg").status_code == 404
        assert client.post("/api/stop", headers={"Origin": "http://testserver"}).status_code == 200


def test_incident_snapshot_and_csv_export(monitor):
    frame = np.zeros((60, 80, 3), dtype=np.uint8)
    session = monitor.events.begin("Test camera", Settings().model_dump())
    event = monitor.events.record(
        session,
        "Sustained eye closure",
        Measurements(0.1, 0.2, 0, 0, 150),
        0.22,
        frame,
    )
    with TestClient(create_app(monitor)) as client:
        assert client.get("/api/events").json()[0]["id"] == event["id"]
        image = client.get(f"/api/snapshots/{event['snapshot']}")
        assert image.status_code == 200
        assert image.headers["content-type"] == "image/jpeg"
        rows = list(csv.DictReader(io.StringIO(client.get("/api/events.csv").text)))
        assert rows[0]["reason"] == "Sustained eye closure"


def test_preview_is_ready_without_recording_and_stop_releases(monkeypatch, tmp_path):
    class Capture:
        released = False

        def __init__(self, source):
            pass

        def isOpened(self):
            return True

        def set(self, key, value):
            return True

        def get(self, key):
            return 30

        def read(self):
            return True, np.zeros((60, 80, 3), dtype=np.uint8)

        def release(self):
            self.released = True

    class Detector:
        closed = False

        def process(self, frame, show_landmarks, pose_enabled):
            return Measurements(0.1, 0.2, 0, 0, 150), frame

        def close(self):
            self.closed = True

    capture = Capture(0)
    detector = Detector()
    monkeypatch.setattr("backend.services.camera.cv2.VideoCapture", lambda source: capture)
    monitor = Monitor(tmp_path, detector_factory=lambda: detector)
    try:
        monitor.check("camera", 0, "")
        deadline = time.monotonic() + 3
        while not monitor.status()["ready"] and time.monotonic() < deadline:
            time.sleep(0.03)
        assert monitor.status()["ready"]
        assert monitor.status()["mode"] == "preview"
        assert monitor.jpeg()
        assert monitor.events.recent() == []
        assert monitor.events.sessions() == []
        monitor.start()
        assert monitor.status()["mode"] == "monitoring"
        monitor.apply_settings(Settings(ear_threshold=0.3), False)
        assert not monitor.pipeline.starts
    finally:
        monitor.stop()
    assert capture.released and detector.closed
    assert monitor.status()["mode"] == "idle"
    assert monitor.status()["session"] is not None
    session = monitor.events.sessions()[0]
    assert session["status"] == "completed"
    assert session["incident_count"] == 0
    assert session["settings_changes"][0]["settings"]["ear_threshold"] == 0.3


def test_session_isolation_confirmed_deletion_and_active_guard(monitor):
    first = monitor.events.begin("Camera 0", Settings().model_dump())
    second = monitor.events.begin("Video", Settings().model_dump())
    event = monitor.events.record(
        first,
        "Sustained eye closure",
        Measurements(0.1, 0.2, 0, 0, 150),
        0.22,
        np.zeros((20, 20, 3), dtype=np.uint8),
    )
    with TestClient(create_app(monitor)) as client:
        assert len(client.get("/api/sessions").json()) == 2
        assert len(client.get("/api/events", params={"session_id": first["id"]}).json()) == 1
        assert client.get("/api/events", params={"session_id": second["id"]}).json() == []
        assert (
            client.get(f"/api/sessions/{second['id']}/snapshots/{event['snapshot']}").status_code
            == 404
        )
        assert client.request("DELETE", f"/api/sessions/{first['id']}", json={}).status_code == 422
        monitor.mode = "monitoring"
        assert (
            client.request(
                "DELETE",
                f"/api/sessions/{first['id']}",
                json={"confirmation": "DELETE"},
            ).status_code
            == 409
        )
        monitor.mode = "idle"
        assert (
            client.request(
                "DELETE",
                f"/api/sessions/{first['id']}",
                json={"confirmation": "DELETE"},
            ).status_code
            == 200
        )
        assert not monitor.events.session_path(first["id"]).exists()
        assert monitor.events.session_path(second["id"]).exists()
        assert (
            client.request(
                "DELETE",
                "/api/sessions",
                json={"confirmation": "DELETE"},
            ).status_code
            == 422
        )
        assert (
            client.request(
                "DELETE",
                "/api/sessions",
                json={"confirmation": "CLEAR ALL"},
            ).status_code
            == 200
        )
        assert client.get("/api/sessions").json() == []


def test_legacy_history_migrates_once_and_preserves_snapshots(tmp_path):
    logs = tmp_path / "logs"
    snapshots = tmp_path / "snapshots"
    logs.mkdir()
    snapshots.mkdir()
    session_id = "a" * 32
    name = "b" * 32 + ".jpg"
    (snapshots / name).write_bytes(b"legacy-snapshot")
    from backend.services.event_logger import EventLogger

    with (logs / "events.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=EventLogger.fields)
        writer.writeheader()
        writer.writerow(
            {
                "id": "b" * 32,
                "session_id": session_id,
                "timestamp": "2026-12-31T10:00:00+00:00",
                "reason": "Sustained eye closure",
                "ear": "0.1",
                "mar": "0.2",
                "pitch": "0",
                "yaw": "0",
                "ear_threshold": "0.22",
                "snapshot": name,
            }
        )
    monitor = Monitor(tmp_path)
    with TestClient(create_app(monitor)) as client:
        sessions = client.get("/api/sessions").json()
        assert len(sessions) == 1
        assert sessions[0]["status"] == "imported"
        assert sessions[0]["incident_count"] == 1
        assert (
            client.get(f"/api/sessions/legacy-{session_id}/snapshots/{name}").content
            == b"legacy-snapshot"
        )
    assert (tmp_path / "legacy-events.csv").exists()
    assert not (logs / "events.csv").exists()
    reloaded = Monitor(tmp_path)
    with TestClient(create_app(reloaded)) as client:
        assert len(client.get("/api/sessions").json()) == 1
        client.request("DELETE", "/api/sessions", json={"confirmation": "CLEAR ALL"})
    assert not (tmp_path / "legacy-events.csv").exists()
    assert reloaded.events.sessions() == []


def test_history_paths_cannot_escape_session_directory(tmp_path):
    monitor = Monitor(tmp_path / "data")
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_text("keep")
    session_id = "legacy-" + "c" * 32
    (monitor.events.root / session_id).symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="Invalid session directory"):
        monitor.events.delete(session_id)
    with pytest.raises(ValueError, match="Invalid session identifier"):
        monitor.events.session_path("../outside")
    assert sentinel.read_text() == "keep"


def test_new_defaults_do_not_override_saved_head_pose_choice(monitor):
    assert Settings().pose_enabled is False
    monitor.apply_settings(Settings(pose_enabled=True), save=True)
    assert Monitor(monitor.data).settings.pose_enabled is True


def test_unfinished_sessions_are_marked_interrupted(monitor):
    session = monitor.events.begin("Camera 0", Settings().model_dump())
    monitor.events.record(
        session,
        "Sustained eye closure",
        Measurements(0.1, 0.2, 0, 0, 150),
        0.22,
        np.zeros((20, 20, 3), dtype=np.uint8),
    )
    session["incident_count"] = 0
    session["counts"] = {}
    monitor.events.save_session(session)
    monitor.events.initialize()
    summary = json.loads((monitor.events.session_path(session["id"]) / "session.json").read_text())
    assert summary["status"] == "interrupted"
    assert summary["ended_at"] is not None
    assert summary["incident_count"] == 1
    assert summary["counts"] == {"Sustained eye closure": 1}


def test_camera_failure_is_explicit(monkeypatch, monitor):
    class FailedCapture:
        def isOpened(self):
            return False

        def release(self):
            pass

    monkeypatch.setattr("backend.services.camera.cv2.VideoCapture", lambda source: FailedCapture())
    monitor.check("camera", 0, "")
    monitor.thread.join(timeout=2)
    status = monitor.status()
    assert status["mode"] == "error"
    assert not status["ready"]
    assert "Source unavailable" in status["message"]
    monitor.stop()


def test_stalled_capture_cannot_report_normal(monitor):
    monitor.mode = "monitoring"
    monitor.ready = True
    monitor.last_frame_at = time.monotonic() - 4
    monitor.assessment = {"state": "normal"}
    status = monitor.status()
    assert status["mode"] == "error"
    assert status["assessment"] == {}
    assert not status["ready"]
    assert monitor.stop_event.is_set()
