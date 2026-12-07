"""Canonical source frames, body-relative measurements, and phase bounds.

A wrist joint may be reported as ``None`` on a frame when a prop hides it. The
reading is kept as missing rather than interpolated: every metric is computed
from the frames where the wrist is actually visible, and carries the supporting
frame indexes so the UI can only replay intervals where the motion is visible.
"""

from dataclasses import dataclass
import hashlib
import json
import math

JOINTS = ("left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
          "left_wrist", "right_wrist", "hip")
WRISTS = ("left_wrist", "right_wrist")
PHASES = ("预备", "主动作", "收势")
METRICS = {
    "right_height": "右腕高度", "left_height": "左腕高度",
    "right_travel": "右腕横向位移", "left_travel": "左腕横向位移",
    "spread": "双腕平均间距", "right_path": "右腕运动长度",
    "left_path": "左腕运动长度",
}
# Which wrist each metric depends on. ``spread`` needs both wrists.
METRIC_WRISTS = {
    "right_height": ("right_wrist",), "left_height": ("left_wrist",),
    "right_travel": ("right_wrist",), "left_travel": ("left_wrist",),
    "right_path": ("right_wrist",), "left_path": ("left_wrist",),
    "spread": ("left_wrist", "right_wrist"),
}


@dataclass(frozen=True)
class Frame:
    at: int
    points: tuple

    def joint(self, name):
        return self.points[JOINTS.index(name)]

    def record(self):
        return {"at": self.at, "joints": dict(zip(JOINTS, self.points))}


@dataclass(frozen=True)
class Clip:
    frames: tuple

    @property
    def identity(self):
        return hashlib.sha256(self.encode().encode("utf-8")).hexdigest()

    def encode(self):
        return json.dumps(self.record(), separators=(",", ":"), sort_keys=True)

    def record(self):
        return {"frames": [frame.record() for frame in self.frames]}


@dataclass(frozen=True)
class Phase:
    name: str
    start: int
    stop: int
    values: dict
    support: dict

    def record(self):
        return {"name": self.name, "start": self.start, "stop": self.stop,
                "values": self.values, "support": self.support}


def _wrist_point(value, joint):
    """Validate one joint reading. Only the two wrists may be missing (None)."""
    if value is None:
        if joint not in WRISTS:
            raise ValueError("仅手腕可被道具遮挡而缺测，肩、肘、胯必须每帧可见。")
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 2 or any(
        type(x) not in (int, float) or not -10000 <= x <= 10000 for x in value
    ):
        raise ValueError("关节须包含两个有限坐标，范围为 -10000 至 10000")
    return tuple(float(x) if x else 0.0 for x in value)


def parse_clip(payload):
    rows = payload.get("frames") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not 9 <= len(rows) <= 900:
        raise ValueError("源片须有 9 至 900 帧")
    frames = []
    previous = -1
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("每帧须包含时间和关节坐标")
        stamp, points = row.get("at"), row.get("joints")
        if type(stamp) is not int or not previous < stamp <= 60_000:
            raise ValueError("帧时间须为严格递增的毫秒整数，且位于 0 至 60000")
        if not isinstance(points, dict) or set(points) != set(JOINTS):
            raise ValueError("每帧须包含约定的七个关节")
        coords = [_wrist_point(points[joint], joint) for joint in JOINTS]
        frame = Frame(stamp, tuple(coords))
        if math.dist(frame.joint("left_shoulder"), frame.joint("right_shoulder")) < .001:
            raise ValueError("两肩间距过小，无法确定身体尺度")
        frames.append(frame)
        previous = stamp
    return Clip(tuple(frames))


def missing_wrists(clip):
    """Per-wrist list of global frame indexes where the wrist is occluded."""
    report = {}
    for wrist in WRISTS:
        slot = JOINTS.index(wrist)
        report[wrist] = [index for index, frame in enumerate(clip.frames)
                         if frame.points[slot] is None]
    return report


def visible_frames(clip, start, stop, wrists):
    """Global frame indexes inside [start, stop) where every wrist is visible."""
    slots = [JOINTS.index(wrist) for wrist in wrists]
    return [index for index in range(start, stop)
            if all(clip.frames[index].points[slot] is not None for slot in slots)]


def longest_run(indexes):
    """Longest contiguous run in a sorted list of frame indexes."""
    best = []
    run = []
    for index in indexes:
        if run and index != run[-1] + 1:
            run = []
        run.append(index)
        if len(run) > len(best):
            best = list(run)
    if not best:
        return None
    return [best[0], best[-1] + 1]


def body_points(frame):
    left, right = frame.joint("left_shoulder"), frame.joint("right_shoulder")
    scale = math.dist(left, right)
    mid_x, mid_y = ((a + b) / 2 for a, b in zip(left, right))
    return tuple(None if point is None else
                 ((point[0] - mid_x) / scale, (mid_y - point[1]) / scale)
                 for point in frame.points)


def measures(frames, offset=0):
    """Measure wrist motion using only frames where each wrist is visible.

    ``offset`` is the global index of ``frames[0]`` so support indexes are
    global frame numbers. A metric is ``None`` when its wrist(s) are not
    observed on enough frames to compute it; its support lists the frames it
    was actually measured from.
    """
    left_slot, right_slot = JOINTS.index("left_wrist"), JOINTS.index("right_wrist")
    left, right, both, both_indexes = [], [], [], []
    for local, frame in enumerate(frames):
        points = body_points(frame)
        global_index = offset + local
        if points[left_slot] is not None:
            left.append((global_index, points[left_slot]))
        if points[right_slot] is not None:
            right.append((global_index, points[right_slot]))
        if points[left_slot] is not None and points[right_slot] is not None:
            both.append((points[left_slot], points[right_slot]))
            both_indexes.append(global_index)

    def mean(observed):
        return sum(point[1] for _, point in observed) / len(observed)

    def path(observed):
        return sum(math.dist(a[1], b[1]) for a, b in zip(observed, observed[1:]))

    def travel(observed):
        if len(observed) < 2:
            return None, tuple()
        (first_index, first), (last_index, last) = observed[0], observed[-1]
        return last[0] - first[0], tuple(index for index, _ in observed
                                         if first_index <= index <= last_index)

    right_travel, right_travel_support = travel(right)
    left_travel, left_travel_support = travel(left)
    values = {
        "right_height": mean(right) if right else None,
        "left_height": mean(left) if left else None,
        "right_travel": right_travel,
        "left_travel": left_travel,
        "spread": (sum(math.dist(a, b) for a, b in both) / len(both)) if both else None,
        "right_path": path(right) if len(right) >= 2 else (0.0 if right else None),
        "left_path": path(left) if len(left) >= 2 else (0.0 if left else None),
    }
    support = {
        "right_height": tuple(index for index, _ in right),
        "left_height": tuple(index for index, _ in left),
        "right_travel": right_travel_support,
        "left_travel": left_travel_support,
        "spread": tuple(both_indexes),
        "right_path": tuple(index for index, _ in right),
        "left_path": tuple(index for index, _ in left),
    }
    return values, support


def phases(clip):
    count = len(clip.frames)
    bounds = (0, count // 3, 2 * count // 3, count)
    result = []
    for name, start, stop in zip(PHASES, bounds, bounds[1:]):
        values, support = measures(clip.frames[start:stop], start)
        result.append(Phase(name, start, stop, values, support))
    return tuple(result)
