import cv2
import numpy as np
import pytest
from pydantic import ValidationError

from backend.config import Settings
from backend.detector.metrics import (
    MODEL_POINTS,
    Measurements,
    aspect_ratio,
    camera_matrix,
    head_angles,
)
from backend.detector.pipeline import Pipeline


def values(ear=0.3, mar=0.2, pitch=0.0, yaw=0.0, brightness=150):
    return Measurements(ear, mar, pitch, yaw, brightness)


@pytest.mark.parametrize("step", [0.05, 0.2])
def test_eye_alert_uses_seconds_and_records_once(step):
    engine = Pipeline(Settings())
    for i in range(round(3 / step) + 1):
        now = i * step
        result = engine.update(values(ear=0.1), now)
        if now < 1:
            assert result.state == "normal"
        elif now < 2.5:
            assert result.state == "warning"
    assert result.state == "critical"
    assert result.incidents == []
    assert 2.5 <= engine.last_incidents["Sustained eye closure"] < 2.5 + step + 1e-6


def test_face_loss_and_direction_changes_reset_continuous_timers():
    engine = Pipeline(Settings(pose_enabled=True))
    engine.update(values(ear=0.1, yaw=40), 0)
    assert engine.update(None, 2).state == "no_face"
    result = engine.update(values(ear=0.1, yaw=40), 5)
    assert result.eye_seconds == result.pose_seconds == 0
    assert engine.update(values(yaw=40), 6).pose_seconds == 1
    result = engine.update(values(yaw=-40), 6.5)
    assert result.pose_seconds == 0
    result = engine.update(values(), 7)
    assert result.pose_seconds == 0


def test_completed_yawns_count_once_and_expire():
    engine = Pipeline(Settings(yawn_min_seconds=1, yawn_count=2, yawn_window_seconds=10))
    engine.update(values(mar=0.9), 0)
    engine.update(values(mar=0.9), 4)
    assert len(engine.yawns) == 0
    result = engine.update(values(), 5)
    assert result.yawns == 1
    assert result.state == "warning"
    engine.update(values(mar=0.9), 6)
    result = engine.update(values(), 7.5)
    assert result.state == "critical"
    assert result.incidents == ["Repeated yawning"]
    assert engine.update(values(), 8).incidents == []
    assert engine.update(values(), 18).yawns == 0


def test_cooldown_does_not_hide_critical_state():
    settings = Settings(eye_warning_seconds=0.2, eye_critical_seconds=0.3, cooldown_seconds=5)
    engine = Pipeline(settings)
    engine.update(values(ear=0.1), 0)
    assert engine.update(values(ear=0.1), 0.4).incidents
    engine.update(values(), 1)
    engine.update(values(ear=0.1), 2)
    result = engine.update(values(ear=0.1), 2.4)
    assert result.state == "critical"
    assert not result.incidents
    engine.update(values(), 6)
    engine.update(values(ear=0.1), 7)
    assert engine.update(values(ear=0.1), 7.4).incidents


def test_brightness_adaptation_and_disabled_detectors():
    engine = Pipeline(Settings(brightness_adaptation=True))
    assert engine.update(values(brightness=30), 0).ear_threshold == pytest.approx(0.165)
    assert engine.update(values(brightness=80), 1).ear_threshold == pytest.approx(0.1925)
    engine = Pipeline(Settings(eye_enabled=False, yawn_enabled=False, pose_enabled=False))
    engine.update(values(ear=0.01, mar=2, yaw=70), 0)
    assert engine.update(values(ear=0.01, mar=2, yaw=70), 50).state == "normal"


def test_ratio_is_pixel_scaled_and_rejects_collapsed_points():
    points = np.array([(0, 0), (2, -1), (4, -1), (6, 0), (4, 1), (2, 1)])
    assert aspect_ratio(points) == pytest.approx(1 / 3)
    assert aspect_ratio(points * 100) == pytest.approx(1 / 3)
    with pytest.raises(ValueError, match="Collapsed"):
        aspect_ratio(np.zeros((6, 2)))


@pytest.mark.parametrize("pitch,yaw", [(0, 0), (12, 0), (-12, 0), (0, 30), (0, -30)])
def test_pnp_returns_degrees_with_correct_sign(pitch, yaw):
    x = np.deg2rad(pitch)
    y = np.deg2rad(yaw)
    rx = np.array([[1, 0, 0], [0, np.cos(x), -np.sin(x)], [0, np.sin(x), np.cos(x)]])
    ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    rotation, _ = cv2.Rodrigues(ry @ rx)
    points, _ = cv2.projectPoints(
        MODEL_POINTS,
        rotation,
        np.array([0.0, 0.0, 600.0]),
        camera_matrix(640, 480),
        np.zeros(4),
    )
    result_pitch, result_yaw = head_angles(points.reshape(-1, 2), 640, 480)
    assert result_pitch == pytest.approx(pitch, abs=0.1)
    assert result_yaw == pytest.approx(yaw, abs=0.1)


@pytest.mark.parametrize(
    "change",
    [
        {"ear_threshold": float("nan")},
        {"eye_critical_seconds": 0.5},
        {"pose_warning_seconds": 4},
        {"yawn_count": 1},
        {"unexpected": 1},
    ],
)
def test_invalid_settings_are_rejected(change):
    with pytest.raises(ValidationError):
        Settings(**change)
