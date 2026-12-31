import csv
import io
import json
import logging
import re
import shutil
from collections import Counter, defaultdict, deque
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np

from backend.detector.metrics import Measurements

log = logging.getLogger(__name__)


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


class EventLogger:
    fields = [
        "id",
        "session_id",
        "timestamp",
        "reason",
        "ear",
        "mar",
        "pitch",
        "yaw",
        "ear_threshold",
        "snapshot",
    ]

    def __init__(self, data: Path) -> None:
        self.root = data / "sessions"
        if self.root.is_symlink():
            raise ValueError("The sessions directory must not be a symlink.")
        self.root.mkdir(parents=True, exist_ok=True)
        self.legacy_csv = data / "logs" / "events.csv"
        self.legacy_snapshots = data / "snapshots"
        self.legacy_backup = data / "legacy-events.csv"

    def session_path(self, session_id: str) -> Path:
        if not re.fullmatch(r"(?:\d{8}T\d{6}Z|legacy)-[a-f0-9]{32}", session_id):
            raise ValueError("Invalid session identifier.")
        path = self.root / session_id
        if path.is_symlink() or path.resolve().parent != self.root.resolve():
            raise ValueError("Invalid session directory.")
        if any(
            (path / name).is_symlink()
            for name in ("session.json", "events.csv", "snapshots", "session.tmp", "events.tmp")
        ):
            raise ValueError("Session files must not be symlinks.")
        return path

    def load_session(self, session_id: str) -> dict:
        path = self.session_path(session_id) / "session.json"
        if path.is_symlink():
            raise ValueError("Invalid session file.")
        with path.open(encoding="utf-8") as stream:
            session = json.load(stream)
        if not isinstance(session, dict) or session.get("id") != session_id:
            raise ValueError("Session identifier does not match its directory.")
        return session

    def save_session(self, session: dict) -> None:
        path = self.session_path(session["id"])
        temporary = path / "session.tmp"
        temporary.write_text(json.dumps(session, indent=2, allow_nan=False), encoding="utf-8")
        temporary.replace(path / "session.json")

    def begin(self, source: str, settings: dict) -> dict:
        session_id = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid4().hex}"
        path = self.session_path(session_id)
        path.mkdir()
        session = {
            "id": session_id,
            "started_at": timestamp(),
            "ended_at": None,
            "source": source,
            "status": "monitoring",
            "settings": settings,
            "settings_changes": [],
            "duration_seconds": 0.0,
            "no_face_seconds": 0.0,
            "incident_count": 0,
            "counts": {},
        }
        try:
            (path / "snapshots").mkdir()
            with (path / "events.csv").open("w", newline="", encoding="utf-8") as stream:
                csv.writer(stream).writerow(self.fields)
            self.save_session(session)
        except OSError:
            shutil.rmtree(path)
            raise
        return session

    def sessions(self) -> list[dict]:
        sessions = [
            self.load_session(path.name)
            for path in self.root.iterdir()
            if path.is_dir() and not path.is_symlink() and (path / "session.json").is_file()
        ]
        return sorted(sessions, key=lambda session: session["started_at"], reverse=True)

    def initialize(self) -> None:
        self._migrate_legacy()
        for session in self.sessions():
            if session["status"] == "monitoring":
                with (self.session_path(session["id"]) / "events.csv").open(
                    newline="",
                    encoding="utf-8",
                ) as stream:
                    records = list(csv.DictReader(stream))
                if any(not event.get("reason") for event in records):
                    raise ValueError("Interrupted session has an incomplete incident record.")
                session["incident_count"] = len(records)
                session["counts"] = dict(Counter(event["reason"] for event in records))
                session["status"] = "interrupted"
                session["ended_at"] = timestamp()
                self.save_session(session)

    def _migrate_legacy(self) -> None:
        if not self.legacy_csv.exists():
            return
        if self.legacy_csv.is_symlink() or self.legacy_snapshots.is_symlink():
            raise ValueError("Legacy history must not use symlinked storage.")
        groups: dict[str, list[dict]] = defaultdict(list)
        with self.legacy_csv.open(newline="", encoding="utf-8") as stream:
            for event in csv.DictReader(stream):
                if not re.fullmatch(r"[a-f0-9]{32}", event["session_id"]):
                    raise ValueError("Legacy history has an invalid session identifier.")
                groups[event["session_id"]].append(event)
        for original_id, events in groups.items():
            session_id = f"legacy-{original_id}"
            path = self.session_path(session_id)
            path.mkdir(exist_ok=True)
            snapshots = path / "snapshots"
            snapshots.mkdir(exist_ok=True)
            missing = 0
            for event in events:
                event["session_id"] = session_id
                name = event["snapshot"]
                if not re.fullmatch(r"[a-f0-9]{32}\.jpg", name):
                    raise ValueError("Legacy history has an invalid snapshot name.")
                source = self.legacy_snapshots / name
                target = snapshots / name
                if source.is_symlink() or target.is_symlink():
                    raise ValueError("Legacy history has a symlinked snapshot.")
                if source.is_file():
                    source.replace(target)
                elif not target.is_file():
                    log.warning("A legacy incident snapshot is missing: %s", name)
                    event["snapshot"] = ""
                    missing += 1
            temporary = path / "events.tmp"
            with temporary.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=self.fields)
                writer.writeheader()
                writer.writerows(events)
            temporary.replace(path / "events.csv")
            self.save_session(
                {
                    "id": session_id,
                    "started_at": min(e["timestamp"] for e in events),
                    "ended_at": max(e["timestamp"] for e in events),
                    "source": "Imported history",
                    "status": "imported",
                    "settings": None,
                    "settings_changes": [],
                    "duration_seconds": 0.0,
                    "no_face_seconds": 0.0,
                    "incident_count": len(events),
                    "counts": dict(Counter(e["reason"] for e in events)),
                    "missing_snapshots": missing,
                }
            )
        if self.legacy_backup.exists():
            raise FileExistsError("Legacy history backup already exists; inspect server storage.")
        self.legacy_csv.replace(self.legacy_backup)
        log.info("Imported legacy history into %s session folders", len(groups))

    def record(
        self,
        session: dict,
        reason: str,
        values: Measurements,
        threshold: float,
        frame: np.ndarray,
    ) -> dict[str, str | float]:
        event_id = uuid4().hex
        snapshot = f"{event_id}.jpg"
        path = self.session_path(session["id"])
        image_path = path / "snapshots" / snapshot
        if not cv2.imwrite(str(image_path), frame):
            raise OSError("Unable to save incident snapshot.")
        event: dict[str, str | float] = {
            "id": event_id,
            "session_id": session["id"],
            "timestamp": timestamp(),
            "reason": reason,
            **{
                key: round(value, 4)
                for key, value in values.to_dict().items()
                if key != "brightness"
            },
            "ear_threshold": round(threshold, 4),
            "snapshot": snapshot,
        }
        try:
            with (path / "events.csv").open("a", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=self.fields)
                writer.writerow(event)
        except OSError:
            image_path.unlink()
            raise
        session["incident_count"] += 1
        counts = session["counts"]
        counts[reason] = counts.get(reason, 0) + 1
        self.save_session(session)
        return event

    def recent(self, session_id: str | None = None) -> list[dict[str, str]]:
        if session_id is None:
            events = [event for session in self.sessions() for event in self.recent(session["id"])]
            return sorted(events, key=lambda event: event["timestamp"], reverse=True)[:50]
        self.load_session(session_id)
        with (self.session_path(session_id) / "events.csv").open(
            newline="",
            encoding="utf-8",
        ) as stream:
            return list(reversed(deque(csv.DictReader(stream), maxlen=50)))

    def export(self, session_id: str | None = None) -> bytes:
        if session_id is not None:
            self.load_session(session_id)
            return (self.session_path(session_id) / "events.csv").read_bytes()
        output = io.StringIO()
        output.write(",".join(self.fields) + "\r\n")
        for session in reversed(self.sessions()):
            with (self.session_path(session["id"]) / "events.csv").open(
                newline="",
                encoding="utf-8",
            ) as stream:
                reader = csv.DictReader(stream)
                csv.DictWriter(output, fieldnames=self.fields).writerows(reader)
        return output.getvalue().encode("utf-8")

    def snapshot(self, session_id: str, name: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{32}\.jpg", name):
            raise ValueError("Invalid snapshot name.")
        self.load_session(session_id)
        path = self.session_path(session_id) / "snapshots" / name
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError("Snapshot not found.")
        return path

    def delete(self, session_id: str) -> None:
        self.load_session(session_id)
        # Delete only this validated session directory, never the sessions root.
        shutil.rmtree(self.session_path(session_id))

    def clear(self) -> None:
        for session in self.sessions():
            self.delete(session["id"])
        if self.legacy_backup.exists():
            self.legacy_backup.unlink()
