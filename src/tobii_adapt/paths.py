"""Where things live, both when run from source and from the installed app."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    """True when running from the PyInstaller build (the installed app)."""
    return getattr(sys, "frozen", False)


def bundle_dir() -> Path:
    """Folder holding bundled read-only resources (the stimuli folder)."""
    if is_frozen():
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parents[2]  # repository root


def default_session_file() -> Path:
    return bundle_dir() / "stimuli" / "medusa.yaml"


def bundled_session_files() -> list[Path]:
    """All session files that come with the app, the default first."""
    default = default_session_file()
    return sorted(default.parent.glob("*.yaml"), key=lambda p: (p != default, p.name))


def data_dir() -> Path:
    """Where session data is written. Outside the install folder, so updates never touch it."""
    override = os.environ.get("TOBII_ADAPT_DATA")
    if override:
        return Path(override)
    return Path.home() / "Documents" / "tobii_adapt"


def sessions_dir() -> Path:
    return data_dir() / "sessions"


def updates_dir() -> Path:
    return data_dir() / "updates"
