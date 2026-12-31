from collections import deque
from dataclasses import dataclass, field

from backend.config import Settings
from backend.detector.metrics import Measurements


@dataclass
class Assessment:
    state: str = "no_face"
    reasons: list[str] = field(default_factory=list)
    incidents: list[str] = field(default_factory=list)
    ear_threshold: float = 0.22
    eye_seconds: float = 0
    pose_seconds: float = 0
    yawns: int = 0


class Pipeline:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.starts: dict[str, float] = {}
        self.yawns: deque[float] = deque()
        self.active_incidents: set[str] = set()
        self.last_incidents: dict[str, float] = {}
        self.recovery_until = 0.0
        self.previous = Assessment()

    def _duration(self, key: str, active: bool, now: float) -> float:
        if not active:
            self.starts.pop(key, None)
            return 0
        return now - self.starts.setdefault(key, now)

    def update(self, values: Measurements | None, now: float) -> Assessment:
        settings = self.settings
        threshold = settings.ear_threshold
        if values is not None and settings.brightness_adaptation:
            threshold *= (
                0.75 if values.brightness < 50 else (0.875 if values.brightness < 100 else 1)
            )
        while self.yawns and now - self.yawns[0] > settings.yawn_window_seconds:
            self.yawns.popleft()
        if values is None:
            self.starts.clear()
            self.active_incidents.clear()
            self.recovery_until = 0
            self.previous = Assessment(ear_threshold=threshold, yawns=len(self.yawns))
            return self.previous

        eye_seconds = self._duration(
            "eyes",
            settings.eye_enabled and values.ear < threshold,
            now,
        )
        mouth_open = settings.yawn_enabled and values.mar > settings.mar_threshold
        if (
            not mouth_open
            and "mouth" in self.starts
            and now - self.starts["mouth"] >= settings.yawn_min_seconds
        ):
            self.yawns.append(now)
        self._duration("mouth", mouth_open, now)

        directions = {
            "Looking left": values.yaw < -settings.yaw_left_degrees,
            "Looking right": values.yaw > settings.yaw_right_degrees,
            "Looking up": values.pitch < -settings.pitch_up_degrees,
            "Looking down": values.pitch > settings.pitch_down_degrees,
        }
        pose_durations = {
            name: self._duration(name, settings.pose_enabled and active, now)
            for name, active in directions.items()
        }
        warnings: list[str] = []
        critical: list[str] = []
        if eye_seconds >= settings.eye_critical_seconds:
            critical.append("Sustained eye closure")
        elif eye_seconds >= settings.eye_warning_seconds:
            warnings.append("Eyes closed")
        for name, duration in pose_durations.items():
            if duration >= settings.pose_critical_seconds:
                critical.append(name)
            elif duration >= settings.pose_warning_seconds:
                warnings.append(name)
        if settings.yawn_enabled and len(self.yawns) >= settings.yawn_count:
            critical.append("Repeated yawning")
        elif settings.yawn_enabled and self.yawns and now - self.yawns[-1] < 3:
            warnings.append("Yawn detected")
        incidents = []
        for reason in critical:
            if reason not in self.active_incidents:
                last = self.last_incidents.get(reason)
                if last is None or now - last >= settings.cooldown_seconds:
                    incidents.append(reason)
                    self.last_incidents[reason] = now
        self.active_incidents = set(critical)
        state = "critical" if critical else "warning" if warnings else "normal"
        reasons = critical + warnings
        if reasons:
            self.recovery_until = now + 0.5
        elif now < self.recovery_until and self.previous.state in ("warning", "critical"):
            state, reasons = "warning", ["Recovering"]
        result = Assessment(
            state=state,
            reasons=reasons,
            incidents=incidents,
            ear_threshold=threshold,
            eye_seconds=eye_seconds,
            pose_seconds=max(pose_durations.values()),
            yawns=len(self.yawns),
        )
        self.previous = result
        return result
