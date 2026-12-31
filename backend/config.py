from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    eye_enabled: bool = True
    yawn_enabled: bool = True
    pose_enabled: bool = False
    brightness_adaptation: bool = False
    ear_threshold: float = Field(default=0.22, ge=0.05, le=0.5)
    eye_warning_seconds: float = Field(default=1.0, ge=0.2, le=15)
    eye_critical_seconds: float = Field(default=2.5, ge=0.3, le=30)
    mar_threshold: float = Field(default=0.6, ge=0.1, le=2)
    yawn_min_seconds: float = Field(default=1.5, ge=0.3, le=15)
    yawn_count: int = Field(default=3, ge=2, le=10)
    yawn_window_seconds: float = Field(default=60, ge=10, le=300)
    yaw_left_degrees: float = Field(default=25, ge=5, le=70)
    yaw_right_degrees: float = Field(default=25, ge=5, le=70)
    pitch_up_degrees: float = Field(default=20, ge=5, le=60)
    pitch_down_degrees: float = Field(default=25, ge=5, le=60)
    pose_warning_seconds: float = Field(default=1.5, ge=0.2, le=15)
    pose_critical_seconds: float = Field(default=3.0, ge=0.3, le=30)
    cooldown_seconds: float = Field(default=15, ge=1, le=120)
    sound_enabled: bool = True
    show_landmarks: bool = False

    @model_validator(mode="after")
    def validate_timing(self) -> "Settings":
        if self.eye_critical_seconds <= self.eye_warning_seconds:
            raise ValueError("Eye critical duration must exceed warning duration.")
        if self.pose_critical_seconds <= self.pose_warning_seconds:
            raise ValueError("Head-pose critical duration must exceed warning duration.")
        if self.yawn_min_seconds >= self.yawn_window_seconds:
            raise ValueError("Yawn duration must be shorter than the yawn window.")
        return self
