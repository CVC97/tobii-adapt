"""Gaze sources: where gaze samples come from.

Everything downstream works on :class:`GazeSample` in normalized screen
coordinates (0..1, origin top-left), so the trigger logic does not care
whether gaze comes from the tracker, a webcam, the mouse or a replayed recording.
"""

from .base import GazeSample, GazeSource

__all__ = ["GazeSample", "GazeSource", "make_source"]


def make_source(kind: str, **kwargs) -> GazeSource:
    """Create a gaze source by name: "tobii", "mouse", "webcam" or "replay"."""
    if kind == "tobii":
        from .tobii import TobiiSource

        return TobiiSource(**kwargs)
    if kind == "mouse":
        from .mouse import MouseSource

        return MouseSource(**kwargs)
    if kind == "webcam":
        from .webcam import WebcamSource

        return WebcamSource(**kwargs)
    if kind == "replay":
        from .replay import ReplaySource

        return ReplaySource(**kwargs)
    raise ValueError(f"Unknown gaze source: {kind!r}")
