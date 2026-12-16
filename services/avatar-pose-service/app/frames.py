"""Shared pose-frame projection for the REST and WebSocket pose endpoints."""

from __future__ import annotations

from inclusaai_contracts.api import Keypoint, PoseFormat, PoseFrame
from inclusaai_pose_tools import frame_count, keypoints_to_bones, pose_to_keypoints
from pose_format import Pose

from app.inference.engine import PoseEngine


def frames_for(
    engine: PoseEngine,
    text: str,
    *,
    start_ms: int,
    fps: int,
    format: PoseFormat,
) -> tuple[str | None, list[PoseFrame]]:
    """Generate a pose for ``text`` and project each frame to the requested format."""
    phrase_id, pose = engine.generate(text)
    return phrase_id, project_frames(pose, start_ms=start_ms, fps=fps, format=format)


def project_frames(
    pose: Pose,
    *,
    start_ms: int,
    fps: int,
    format: PoseFormat,
) -> list[PoseFrame]:
    """Project a pose-format container into client-facing ``PoseFrame`` objects."""
    step_ms = int(1000 / fps) if fps else 33
    frames: list[PoseFrame] = []
    for i in range(frame_count(pose)):
        keypoints = pose_to_keypoints(pose, i)
        frames.append(
            PoseFrame(
                frame_index=i,
                timestamp_ms=start_ms + i * step_ms,
                keypoints=(
                    [Keypoint(x=k.x, y=k.y, z=k.z, visibility=k.visibility) for k in keypoints]
                    if format == PoseFormat.KEYPOINTS
                    else None
                ),
                bones=keypoints_to_bones(keypoints) if format == PoseFormat.BONES else None,
            )
        )
    return frames
