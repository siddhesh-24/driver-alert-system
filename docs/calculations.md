# Understanding EAR, MAR and alert timing

[Back to the project README](../README.md)

Driver Alert System processes each camera frame once with MediaPipe Face Mesh.
It converts normalized landmarks to pixel coordinates before measuring distances:
`x_pixel = x_normalized × frame_width`, `y_pixel = y_normalized × frame_height`.
This avoids distorting ratios on non-square frames.

The diagrams below are original illustrations, not photographs or calibrated measurements.
They are also used in the dashboard's **How it works** tab.

## 1. Eye Aspect Ratio (EAR)

![Six eye landmarks and the effect of eye closure](diagrams/ear.svg)

For six ordered points, let `d(Pi, Pj)` be their Euclidean distance:

$$d(P_i,P_j)=\sqrt{(x_i-x_j)^2+(y_i-y_j)^2}$$

$$EAR=\frac{d(P_2,P_6)+d(P_3,P_5)}{2\,d(P_1,P_4)}$$

- `P1 → P4`: horizontal eye width.
- `P2 → P6` and `P3 → P5`: two vertical eye-opening measurements.
- The application averages the two eye ratios: `EAR_avg = (EAR_eye1 + EAR_eye2) / 2`.
- Eyes closing normally reduces the vertical distances, so EAR decreases.

### Actual MediaPipe landmark ordering

| Point | Eye 1 | Eye 2 |
| --- | --- | --- |
| P1 | 33 | 362 |
| P2 | 160 | 385 |
| P3 | 158 | 387 |
| P4 | 133 | 263 |
| P5 | 153 | 373 |
| P6 | 144 | 380 |

These are the ordered points used by `backend/detector/metrics.py`; diagram left/right
positions are schematic, not labels for the driver's anatomical side.

**Worked example:** vertical distances of 6 px and 6 px, with horizontal width 30 px,
give `(6 + 6) / (2 × 30) = 0.20`. If the active threshold is `0.22`, the eye-closure
timer runs. This is an illustration, not a universal threshold recommendation.

### Optional lighting adaptation

This experimental option is off by default. Brightness is the mean grayscale value
of the whole frame (0–255). The configured EAR threshold is multiplied by:

| Brightness | Multiplier |
| --- | --- |
| Less than 50 | 0.75 |
| 50 to less than 100 | 0.875 |
| 100 and above | 1.0 |

For example, a chosen `0.22` becomes `0.165` below brightness 50.
The UI displays the active threshold. This heuristic does not compensate for
unreliable landmarks or make the application dependable in darkness.

## 2. Mouth Aspect Ratio (MAR)

![Six mouth landmarks and the effect of mouth opening](diagrams/mar.svg)

$$MAR=\frac{d(P_2,P_6)+d(P_3,P_5)}{2\,d(P_1,P_4)}$$

The ratio uses the same distance calculation, but applies it to mouth landmarks.
`P1 → P4` measures mouth width; the two vertical distances measure opening.
Opening the mouth increases MAR.

| Point | MediaPipe index |
| --- | --- |
| P1 | 61 |
| P2 | 82 |
| P3 | 312 |
| P4 | 291 |
| P5 | 317 |
| P6 | 87 |

**Worked example:** vertical distances of 40 px and 40 px, with a width of 60 px,
give `(40 + 40) / (2 × 60) ≈ 0.667`. With threshold `0.60`, this starts the
mouth-open timer; it does not immediately create a yawn event.

Talking, eating and deliberate mouth opening can resemble yawning. This is a
mouth-opening heuristic, not a trained classifier of genuine yawns.

## 3. Alert timing

### Eye closure

While average EAR is **strictly below** its active threshold:

1. Start a continuous timer.
2. At the warning duration, show **Warning**.
3. At the critical duration, show **Critical** and record an incident.

Default durations are **1.0 s warning** and **2.5 s critical**.
When EAR reaches or exceeds the threshold, the unfinished eye timer resets.
A normal short blink therefore usually ends before the warning duration.

### Completed yawns

While MAR is **strictly above** its configured threshold:

1. Track how long the mouth remains open.
2. When MAR returns to or below the threshold, count **one yawn** only if that
   opening lasted at least the minimum duration (default **1.5 s**).
3. Show a brief warning for a completed yawn (3 seconds).
4. Raise **Critical** when the completed-yawn count reaches the selected count
   within the rolling time window (default **3 in 60 s**).

Holding the mouth open does not repeatedly count yawns. Old yawns expire from the
window; losing the face cancels an unfinished opening but preserves already completed
yawns until they expire.

### Recording, recovery and unavailable input

- Timing uses **seconds**, not frame counts. The alert is evaluated on the next
  processed frame after a threshold duration is reached.
- One continuous critical condition produces one incident. A per-reason cooldown
  (default **15 s**) limits records for recurring conditions; it never hides
  a visible critical warning.
- A **0.5 s visual recovery delay** briefly displays Warning after a condition clears.
- No face means **assessment unavailable**, not Normal; unfinished timers reset.
- A capture gap exceeding one second resets temporal detection state.
- Applying settings resets timers, completed-yawn history and cooldowns.
- Preview mode never records incidents or sounds an alarm.

## Limitations

Defaults are heuristic and require adjustment while stationary. Individual face shape,
glasses, camera placement, illumination and landmark errors affect results.
Neither these ratios nor the alert state establishes whether someone is safe to drive.
Personal calibration, improved head rotation and mobile-phone detection are future work.
