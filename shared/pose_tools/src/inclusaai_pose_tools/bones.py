"""Keypoint -> rigged bone-rotation retargeting (``format="bones"``).

The default pose wire format is the raw 51-point MediaPipe/Holistic landmark list
(:class:`~inclusaai_contracts.events.PoseKeypoint`). Client-side rendering into a
GLB rig then has to run inverse kinematics for every frame, which is costly on
mobile. This module performs the (deterministic, lightweight) part of that job on
the server: for each canonical bone it converts the vector between two joints into
a quaternion rotating a rest-pose direction onto that vector.

This is a *transport convenience*, not motion synthesis — it carries no ASL
content and makes no claim about linguistic correctness (ADR-0002). The returned
quaternions are numerically stable and cheap to apply in Three.js
(``bone.quaternion.set(x, y, z, w)``).

Public API
----------
``BONE_DEFINITIONS``    bone name -> (start joint, end joint, rest direction)
``keypoints_to_bones``  one keypoint frame -> {bone: BoneRotation}
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from inclusaai_contracts.api import BoneRotation, Quaternion
from inclusaai_sign_vocab import SKELETON

_Vec = tuple[float, float, float]

# Joint indices are resolved from the canonical SKELETON layout (names only).
# ``*_center`` names are virtual joints computed from the two real joints.
BONE_DEFINITIONS: dict[str, tuple[str, str, _Vec]] = {
    "neck": ("shoulders_center", "nose", (0.0, -1.0, 0.0)),
    "head": ("neck", "nose", (0.0, -1.0, 0.0)),
    "spine": ("hips_center", "shoulders_center", (0.0, -1.0, 0.0)),
    "leftUpperArm": ("left_shoulder", "left_elbow", (0.8, 0.6, 0.0)),
    "leftLowerArm": ("left_elbow", "left_wrist", (1.0, 0.0, 0.0)),
    "leftHand": ("left_wrist", "left_hand_middle_mcp", (1.0, 0.0, 0.0)),
    "rightUpperArm": ("right_shoulder", "right_elbow", (-0.8, 0.6, 0.0)),
    "rightLowerArm": ("right_elbow", "right_wrist", (-1.0, 0.0, 0.0)),
    "rightHand": ("right_wrist", "right_hand_middle_mcp", (-1.0, 0.0, 0.0)),
}

_VIRTUAL_JOINTS = frozenset({"shoulders_center", "hips_center", "neck"})


def _joint_index(name: str) -> int:
    try:
        return SKELETON.index(name)
    except ValueError as exc:  # pragma: no cover - protects against skeleton edits
        raise ValueError(f"unknown skeleton joint {name!r} in bone definition") from exc


def _sub(a: _Vec, b: _Vec) -> _Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: _Vec, b: _Vec) -> _Vec:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a: _Vec, factor: float) -> _Vec:
    return (a[0] * factor, a[1] * factor, a[2] * factor)


def _dot(a: _Vec, b: _Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: _Vec, b: _Vec) -> _Vec:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _normalize(v: _Vec) -> _Vec | None:
    norm = math.sqrt(_dot(v, v))
    if norm < 1e-12:
        return None
    return _scale(v, 1.0 / norm)


def _point(keypoints: Sequence[object], name: str) -> _Vec | None:
    """Resolve a real or virtual joint into an (x, y, z) point."""
    if name == "shoulders_center":
        left = _point(keypoints, "left_shoulder")
        right = _point(keypoints, "right_shoulder")
        return None if left is None or right is None else _scale(_add(left, right), 0.5)
    if name == "hips_center":
        left = _point(keypoints, "left_hip")
        right = _point(keypoints, "right_hip")
        return None if left is None or right is None else _scale(_add(left, right), 0.5)
    if name == "neck":
        center = _point(keypoints, "shoulders_center")
        nose = _point(keypoints, "nose")
        return None if center is None or nose is None else _scale(_add(center, nose), 0.5)
    idx = _joint_index(name)
    if idx >= len(keypoints):
        return None
    kp = keypoints[idx]
    return (float(kp.x), float(kp.y), float(kp.z))  # type: ignore[attr-defined]


def _quaternion_between(rest: _Vec, direction: _Vec) -> Quaternion:
    """Shortest-arc quaternion rotating unit ``rest`` onto unit ``direction``."""
    a, b = _normalize(rest), _normalize(direction)
    if a is None or b is None:
        return Quaternion(x=0.0, y=0.0, z=0.0, w=1.0)
    dot = max(-1.0, min(1.0, _dot(a, b)))
    if dot > 1.0 - 1e-9:
        return Quaternion(x=0.0, y=0.0, z=0.0, w=1.0)
    if dot < -1.0 + 1e-9:
        # Antiparallel: rotate 180 degrees about any axis perpendicular to a.
        axis = _normalize(_cross(a, (1.0, 0.0, 0.0))) or _normalize(
            _cross(a, (0.0, 1.0, 0.0))
        )
        if axis is None:  # pragma: no cover - a is a unit vector, never here
            return Quaternion(x=0.0, y=0.0, z=0.0, w=1.0)
        return Quaternion(x=axis[0], y=axis[1], z=axis[2], w=0.0)
    c = _cross(a, b)
    qx, qy, qz, qw = c[0], c[1], c[2], 1.0 + dot
    # _dot() is a 3-vector helper; a quaternion needs its own 4-component norm.
    norm = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
    return Quaternion(x=qx / norm, y=qy / norm, z=qz / norm, w=qw / norm)


def keypoints_to_bones(keypoints: Sequence[object]) -> dict[str, BoneRotation]:
    """Retarget one keypoint frame into canonical bone rotations.

    Degenerate vectors (coincident joints, truncated frames) yield the identity
    quaternion rather than an error, so malformed upstream poses never break the
    render loop.
    """
    bones: dict[str, BoneRotation] = {}
    for name, (start, end, rest) in BONE_DEFINITIONS.items():
        p0, p1 = _point(keypoints, start), _point(keypoints, end)
        direction = _sub(p1, p0) if p0 is not None and p1 is not None else rest
        bones[name] = BoneRotation(rotation=_quaternion_between(rest, direction))
    return bones
