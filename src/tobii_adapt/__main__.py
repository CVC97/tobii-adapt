"""Entry point: ``python -m tobii_adapt`` or the installed tobii_adapt.exe."""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__, paths


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="tobii_adapt", description="Gaze-adaptive learning materials.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--participant", default="", help="prefill the participant ID")
    p.add_argument("--session", default="", help="session YAML file (default: bundled example)")
    p.add_argument("--group", choices=["IG", "KG1", "KG2"], default="",
                   help="study group (only for sessions with gaze-triggered hints)")
    p.add_argument("--source", choices=["tobii", "mouse", "webcam", "replay"], default=None,
                   help="gaze source (default: tobii in the installed app, mouse when run from source)")
    p.add_argument("--replay", default="", help="gaze.csv to replay (with --source replay)")
    p.add_argument("--no-prolab", action="store_true", help="do not record in Pro Lab")
    p.add_argument("--no-calibration", action="store_true", help="skip calibration")
    p.add_argument("--screen", type=int, default=0, help="screen index for the experiment window")
    p.add_argument("--debug", action="store_true", help="start with the debug overlay")
    p.add_argument("--start", action="store_true", help="skip the start dialog (needs --participant)")
    p.add_argument("--selftest", metavar="OUT.json", help=argparse.SUPPRESS)  # used by CI on the built app
    return p.parse_args(argv)


def setup_logging() -> None:
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # None in the windowed (installed) app
        handlers.append(logging.StreamHandler())
    try:
        log_dir = paths.data_dir() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_dir / "tobii_adapt.log", encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=logging.INFO, format=fmt, handlers=handlers or [logging.NullHandler()])


def selftest(out: str) -> int:
    """Check that the (frozen) app can load its parts. Writes a JSON report, returns 0 if all OK."""
    import json
    import os
    import tempfile
    import traceback
    from pathlib import Path

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    report: dict = {"version": __version__, "frozen": paths.is_frozen(), "checks": {}}

    def check(name, fn):
        try:
            report["checks"][name] = {"ok": True, "result": fn()}
        except Exception:  # noqa: BLE001
            report["checks"][name] = {"ok": False, "error": traceback.format_exc()}

    def tobii():
        import tobii_research as tr

        return {"system_time_stamp": tr.get_system_time_stamp(),
                "trackers_found": len(tr.find_all_eyetrackers())}

    def session():
        from .stimuli import load_session

        s = load_session(paths.default_session_file())
        return [st.id for st in s.stimuli]

    def qt_render():
        from PySide6.QtWidgets import QApplication

        from .stimuli import load_session
        from .ui.render import render_session

        app = QApplication.instance() or QApplication([])  # noqa: F841
        with tempfile.TemporaryDirectory() as tmp:
            states = render_session(load_session(paths.default_session_file()), 1920, 1080, Path(tmp))
        return len(states)

    def https():
        # TLS handshake only: no API request, so no GitHub rate limit.
        import socket

        from .updater import ssl_context

        host = "api.github.com"
        with socket.create_connection((host, 443), timeout=15) as sock:
            with ssl_context().wrap_socket(sock, server_hostname=host) as tls:
                return tls.version()

    check("tobii_research", tobii)
    check("bundled_session", session)
    check("qt_render", qt_render)
    check("websocket", lambda: __import__("websocket").__version__)
    check("https", https)
    ok = all(c["ok"] for c in report["checks"].values())
    report["ok"] = ok
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    setup_logging()
    if args.selftest:
        return selftest(args.selftest)

    from PySide6.QtWidgets import QApplication

    from .app import prepare_run
    from .ui.launcher import Launcher, RunConfig

    app = QApplication(sys.argv[:1])
    app.setApplicationName("tobii_adapt")
    app.setApplicationVersion(__version__)

    source = args.source or ("tobii" if paths.is_frozen() else "mouse")
    cfg = RunConfig(
        participant=args.participant,
        session_path=args.session,
        group=args.group,
        source=source,
        replay_path=args.replay,
        prolab=not args.no_prolab and source == "tobii",
        calibrate=not args.no_calibration,
        screen=args.screen,
        debug=args.debug,
    )
    if not cfg.session_path:
        cfg.session_path = str(paths.default_session_file())
    first = True
    while True:
        if not (args.start and first and cfg.participant):
            launcher = Launcher(cfg, auto_check_updates=first and paths.is_frozen() and sys.platform == "win32")
            if not launcher.exec():
                return 0
            cfg = launcher.cfg
        first = False
        window = prepare_run(cfg)
        if window is None:
            continue  # back to the start dialog
        window.showFullScreen()
        app.exec()
        if args.start:
            return 0
        cfg.participant = cfg.group = ""  # next run: new participant


if __name__ == "__main__":
    sys.exit(main())
