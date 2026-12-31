import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Literal

import cv2

from backend.config import Settings
from backend.detector.metrics import FaceDetector
from backend.detector.pipeline import Pipeline
from backend.services.event_logger import EventLogger, timestamp

log = logging.getLogger(__name__)


class Monitor:
    def __init__(
        self,
        data: Path,
        detector_factory: Callable[[], FaceDetector] = FaceDetector,
    ) -> None:
        self.data = data
        self.events = EventLogger(data)
        self.samples = data / "samples"
        self.samples.mkdir(parents=True, exist_ok=True)
        self.settings_path = data / "settings.json"
        self.settings = Settings()
        self.settings_error: str | None = None
        if self.settings_path.exists():
            try:
                self.settings = Settings.model_validate_json(
                    self.settings_path.read_text(encoding="utf-8"),
                )
            except (ValueError, OSError):
                log.exception("Saved settings could not be loaded")
                self.settings_error = "Saved settings could not be loaded; defaults are active."
        self.detector_factory = detector_factory
        self.lock = threading.RLock()
        self.control_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.frame: bytes | None = None
        self.revision = 0
        self.mode = "idle"
        self.message = "Select a source and run the readiness check."
        self.ready = False
        self.metrics: dict[str, float] | None = None
        self.assessment: dict = {}
        self.fps = 0.0
        self.source_label = ""
        self.source_kind = "camera"
        self.session: dict | None = None
        self.started = 0.0
        self.last_frame_at = 0.0
        self.last_checkpoint = 0.0
        self.pipeline = Pipeline(self.settings)

    def video_names(self) -> list[str]:
        return sorted(
            path.name
            for path in self.samples.iterdir()
            if path.is_file()
            and not path.is_symlink()
            and path.suffix.lower() in {".mp4", ".avi", ".mov", ".mkv"}
        )

    def check(
        self,
        kind: Literal["camera", "video"],
        camera_index: int,
        video_name: str,
    ) -> None:
        if kind == "video":
            if video_name not in self.video_names():
                raise ValueError("Select an available video from data/samples.")
            source: int | str = str(self.samples / video_name)
        else:
            source = camera_index
        with self.control_lock:
            self._stop()
            with self.lock:
                self.stop_event.clear()
                self.mode = "checking"
                self.message = "Opening source and initializing MediaPipe..."
                self.ready = False
                self.metrics = None
                self.assessment = {}
                self.frame = None
                self.last_frame_at = time.monotonic()
                self.source_label = f"Camera {camera_index}" if kind == "camera" else video_name
                self.source_kind = kind
                self.thread = threading.Thread(
                    target=self._run,
                    args=(source, kind),
                    daemon=True,
                    name="dds-camera",
                )
                self.thread.start()

    def start(self) -> None:
        with self.lock:
            if self.mode != "preview" or not self.ready:
                raise ValueError("Complete the camera and face readiness check first.")
            session = self.events.begin(self.source_label, self.settings.model_dump())
            self.pipeline = Pipeline(self.settings)
            self.mode = "monitoring"
            self.message = "Monitoring active."
            self.started = time.monotonic()
            self.last_checkpoint = self.started
            self.session = session

    def stop(self) -> None:
        with self.control_lock:
            self._stop()

    def _stop(self) -> None:
        self.stop_event.set()
        thread = self.thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError("Camera is still shutting down. Retry in a few seconds.")
        with self.lock:
            self._finish_session()
            self.mode = "idle"
            self.message = "Stopped. Run the readiness check to start a new session."
            self.ready = False
            self.metrics = None
            self.assessment = {}
            self.fps = 0
            self.frame = None
            self.thread = None

    def _finish_session(self) -> None:
        if self.session is not None and self.started:
            self.session["duration_seconds"] = round(time.monotonic() - self.started, 1)
            self.session["ended_at"] = timestamp()
            self.session["status"] = "error" if self.mode == "error" else "completed"
            self.events.save_session(self.session)
            self.started = 0

    def apply_settings(self, settings: Settings, save: bool) -> None:
        with self.lock:
            if save:
                temporary = self.settings_path.with_suffix(".tmp")
                temporary.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
                temporary.replace(self.settings_path)
            self.settings = settings
            self.settings_error = None
            self.pipeline = Pipeline(settings)
            self.assessment = {}
            self.revision += 1
            if self.session is not None and self.started:
                self.session["settings_changes"].append(
                    {
                        "timestamp": timestamp(),
                        "settings": settings.model_dump(),
                    }
                )
                self.events.save_session(self.session)

    def delete_history(self, session_id: str | None) -> None:
        with self.control_lock, self.lock:
            if self.mode == "monitoring" or self.started:
                raise RuntimeError("Stop monitoring before deleting history.")
            if session_id is None:
                self.events.clear()
                self.session = None
            else:
                self.events.delete(session_id)
                if self.session is not None and self.session["id"] == session_id:
                    self.session = None

    def status(self) -> dict:
        with self.lock:
            timeout = 15 if self.mode == "checking" else 3
            if (
                self.mode in {"checking", "preview", "monitoring"}
                and self.last_frame_at
                and time.monotonic() - self.last_frame_at > timeout
            ):
                log.error("Camera/detector stalled without a fresh frame")
                self.stop_event.set()
                self.mode = "error"
                self.message = "Camera or detector stalled. Stop and retry the source."
                self.ready = False
                self.metrics = None
                self.assessment = {}
                self.frame = None
                self._finish_session()
            session = (
                None
                if self.session is None
                else {
                    **self.session,
                    "counts": dict(self.session["counts"]),
                }
            )
            if session is not None and self.started:
                session["duration_seconds"] = round(time.monotonic() - self.started, 1)
            return {
                "mode": self.mode,
                "message": self.message,
                "ready": self.ready,
                "metrics": self.metrics,
                "assessment": self.assessment,
                "fps": round(self.fps, 1),
                "source": self.source_label,
                "source_kind": self.source_kind,
                "settings": self.settings.model_dump(),
                "settings_error": self.settings_error,
                "session": session,
            }

    def jpeg(self) -> bytes | None:
        with self.lock:
            return self.frame

    def _run(self, source: int | str, kind: str) -> None:
        cap = None
        detector = None
        try:
            cap = cv2.VideoCapture(source)
            if not cap.isOpened():
                raise RuntimeError("Source unavailable. Check connection or another app using it.")
            if kind == "camera":
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            detector = self.detector_factory()
            with self.lock:
                self.mode = "preview"
            native_fps = cap.get(cv2.CAP_PROP_FPS)
            interval = 1 / native_fps if kind == "video" and 1 <= native_fps <= 120 else 1 / 30
            ready_since = None
            previous = time.monotonic()
            while not self.stop_event.is_set():
                began = time.monotonic()
                ok, frame = cap.read()
                if not ok:
                    if kind == "video":
                        with self.lock:
                            self.mode = "ended"
                            self.message = "Video finished. Check the source again to replay."
                        break
                    raise RuntimeError("No camera frames received. Reconnect the camera and retry.")
                height, width = frame.shape[:2]
                if width > 960:
                    frame = cv2.resize(frame, (960, round(height * 960 / width)))
                with self.lock:
                    settings = self.settings
                    revision = self.revision
                values, annotated = detector.process(
                    frame,
                    settings.show_landmarks,
                    settings.pose_enabled,
                )
                now = time.monotonic()
                elapsed = now - previous
                previous = now
                with self.lock:
                    if revision != self.revision:
                        continue
                    if self.stop_event.is_set():
                        break
                    self.last_frame_at = now
                    self.fps = 1 / max(elapsed, 1e-6)
                    self.metrics = None if values is None else values.to_dict()
                    if values is None:
                        ready_since = None
                    elif ready_since is None:
                        ready_since = now
                    self.ready = ready_since is not None and now - ready_since >= 0.8
                    if self.mode == "preview":
                        self.message = (
                            "Camera and face landmarks ready. You can start monitoring."
                            if self.ready
                            else "Look straight into the camera in good lighting."
                        )
                    elif self.mode == "monitoring":
                        # A stalled capture is not evidence of continuous eye closure.
                        if elapsed > 1:
                            self.pipeline = Pipeline(self.settings)
                        assessment = self.pipeline.update(values, now)
                        self.assessment = asdict(assessment)
                        self.message = (
                            "No face detected. Move into view; assessment is paused."
                            if values is None
                            else "Monitoring active."
                        )
                        if self.session is not None:
                            self.session["duration_seconds"] = round(now - self.started, 1)
                            if values is None:
                                self.session["no_face_seconds"] += max(
                                    0, min(elapsed, now - self.started)
                                )
                            if values is not None:
                                for reason in assessment.incidents:
                                    evidence = annotated.copy()
                                    cv2.putText(
                                        evidence,
                                        reason,
                                        (15, 30),
                                        cv2.FONT_HERSHEY_SIMPLEX,
                                        0.65,
                                        (45, 45, 255),
                                        2,
                                    )
                                    self.events.record(
                                        self.session,
                                        reason,
                                        values,
                                        assessment.ear_threshold,
                                        evidence,
                                    )
                            if now - self.last_checkpoint >= 5:
                                self.events.save_session(self.session)
                                self.last_checkpoint = now
                    success, encoded = cv2.imencode(
                        ".jpg",
                        annotated,
                        [cv2.IMWRITE_JPEG_QUALITY, 80],
                    )
                    if not success:
                        raise RuntimeError("Unable to encode video preview.")
                    self.frame = encoded.tobytes()
                self.stop_event.wait(max(0, interval - (time.monotonic() - began)))
        except Exception as error:
            log.exception("Monitoring worker failed")
            with self.lock:
                self.mode = "error"
                self.message = (
                    str(error)
                    if isinstance(error, RuntimeError)
                    else "Detection or local storage failed. See server logs and retry."
                )
        finally:
            try:
                if cap is not None:
                    cap.release()
                if detector is not None:
                    detector.close()
            except Exception:
                log.exception("Failed to release detection resources")
                with self.lock:
                    self.mode = "error"
                    self.message = "Resource cleanup failed. Restart the server."
            with self.lock:
                self._finish_session()
                self.ready = False
                self.assessment = {}
                self.metrics = None
