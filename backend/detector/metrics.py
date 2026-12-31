import math
from dataclasses import asdict, dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class Measurements:
    ear: float
    mar: float
    pitch: float
    yaw: float
    brightness: float

    def to_dict(self) -> dict[str, float]:
        return asdict(self)


def aspect_ratio(points: np.ndarray) -> float:
    width = float(np.linalg.norm(points[0] - points[3]))
    if width < 1e-6:
        raise ValueError("Collapsed facial landmarks.")
    return float(
        (np.linalg.norm(points[1] - points[5]) + np.linalg.norm(points[2] - points[4]))
        / (2 * width)
    )


# Fixed face geometry in millimetres, in OpenCV's x-right/y-down/z-forward axes.
MODEL_POINTS = np.array(
    [
        (0, 0, 0),
        (0, 63.6, -12.5),
        (-43.3, -32.7, -26),
        (43.3, -32.7, -26),
        (-28.9, 28.9, -24.1),
        (28.9, 28.9, -24.1),
    ],
    dtype=np.float64,
)


def camera_matrix(width: int, height: int) -> np.ndarray:
    return np.array(
        [[width, 0, width / 2], [0, width, height / 2], [0, 0, 1]],
        dtype=np.float64,
    )


def head_angles(points: np.ndarray, width: int, height: int) -> tuple[float, float]:
    success, rotation, _ = cv2.solvePnP(
        MODEL_POINTS,
        points,
        camera_matrix(width, height),
        np.zeros((4, 1)),
        flags=cv2.SOLVEPNP_ITERATIVE,
    )
    if not success:
        raise ValueError("Head-pose estimation failed.")
    matrix, _ = cv2.Rodrigues(rotation)
    angles, *_ = cv2.RQDecomp3x3(matrix)
    pitch, yaw = float(angles[0]), float(angles[1])
    if not math.isfinite(pitch) or not math.isfinite(yaw):
        raise ValueError("Invalid head-pose angles.")
    return pitch, yaw


class FaceDetector:
    def __init__(self) -> None:
        import mediapipe as mp

        self.mesh = mp.solutions.face_mesh.FaceMesh(
            max_num_faces=1,
            refine_landmarks=True,
            min_detection_confidence=0.5,
            min_tracking_confidence=0.5,
        )

    def process(
        self,
        frame: np.ndarray,
        show_landmarks: bool,
        pose_enabled: bool = False,
    ) -> tuple[Measurements | None, np.ndarray]:
        height, width = frame.shape[:2]
        result = self.mesh.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        annotated = frame.copy()
        if not result.multi_face_landmarks:
            return None, annotated
        landmarks = result.multi_face_landmarks[0].landmark
        pixels = np.array([(p.x * width, p.y * height) for p in landmarks])
        ear = (
            aspect_ratio(pixels[[33, 160, 158, 133, 153, 144]])
            + aspect_ratio(pixels[[362, 385, 387, 263, 373, 380]])
        ) / 2
        mar = aspect_ratio(pixels[[61, 82, 312, 291, 317, 87]])
        pitch, yaw = (
            head_angles(pixels[[1, 152, 33, 263, 61, 291]], width, height)
            if pose_enabled
            else (0.0, 0.0)
        )
        brightness = float(np.mean(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)))
        if show_landmarks:
            for x, y in pixels[::4]:
                cv2.circle(annotated, (int(x), int(y)), 1, (181, 230, 74), -1)
        values = Measurements(ear, mar, pitch, yaw, brightness)
        if not all(math.isfinite(v) for v in values.to_dict().values()):
            raise ValueError("Invalid facial measurements.")
        return values, annotated

    def close(self) -> None:
        self.mesh.close()
