"""Start dialog: participant, session, gaze source, Pro Lab, screen; plus updates."""

from __future__ import annotations

import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QProgressDialog,
                               QPushButton, QToolButton, QVBoxLayout, QWidget)

from .. import __version__, paths, updater
from ..stimuli.model import is_adaptive, session_title
from ..study import GROUPS

SOURCES = [("tobii", "Tobii eye tracker"), ("webcam", "Webcam (for playing, inaccurate)"),
           ("mouse", "Mouse (development)"), ("replay", "Replay a gaze.csv")]


@dataclass
class RunConfig:
    participant: str = ""
    session_path: str = ""
    group: str = ""  # one of study.GROUPS, for sessions with gaze-triggered hints
    source: str = "tobii"
    replay_path: str = ""
    prolab: bool = True
    calibrate: bool = True
    screen: int = 0
    debug: bool = False


class _Bridge(QObject):
    """Carries results from worker threads to the GUI thread."""

    release_found = Signal(object)
    check_failed = Signal(str)
    progress = Signal(int, int)
    downloaded = Signal(object)
    download_failed = Signal(str)


class Launcher(QDialog):
    def __init__(self, cfg: RunConfig, auto_check_updates: bool) -> None:
        super().__init__()
        self.setWindowTitle(f"tobii_adapt {__version__}")
        self.cfg = cfg
        self.bridge = _Bridge()
        self.bridge.release_found.connect(self._on_release)
        self.bridge.check_failed.connect(self._on_check_failed)
        self._manual_check = False

        form = QFormLayout()
        self.participant = QLineEdit(cfg.participant)
        self.participant.setPlaceholderText("e.g. P01")
        form.addRow("Participant ID", self.participant)

        self.session = QComboBox()
        for path in paths.bundled_session_files():
            self.session.addItem(session_title(path), str(path))
        self._select_session(cfg.session_path or str(paths.default_session_file()))
        form.addRow("Session", self._with_button(self.session, self._browse_session))

        self.group = QComboBox()
        self.group.addItem("Please choose…", "")
        for key, (_, label) in GROUPS.items():
            self.group.addItem(label, key)
        self.group.setCurrentIndex(max(0, self.group.findData(cfg.group)))
        self.session.currentIndexChanged.connect(self._update_group)
        form.addRow("Group", self.group)
        self._update_group()

        self.source = QComboBox()
        for key, label in SOURCES:
            if key != "webcam" or not paths.is_frozen():  # the installed app comes without webcam support
                self.source.addItem(label, key)
        self.source.setCurrentIndex(max(0, self.source.findData(cfg.source)))
        self.source.currentIndexChanged.connect(self._update_enabled)
        form.addRow("Gaze source", self.source)

        self.replay = QLineEdit(cfg.replay_path)
        self.replay_row = self._with_browse(self.replay, "Gaze data (gaze.csv)")
        form.addRow("Replay file", self.replay_row)

        self.calibrate = QCheckBox("Calibrate before starting")
        self.calibrate.setChecked(cfg.calibrate)
        form.addRow("", self.calibrate)
        self.prolab = QCheckBox("Record in Tobii Pro Lab (External Presenter)")
        self.prolab.setChecked(cfg.prolab)
        form.addRow("", self.prolab)

        self.screen = QComboBox()
        for i, s in enumerate(QApplication.screens()):
            g = s.geometry()
            dpr = s.devicePixelRatio()
            self.screen.addItem(f"{i}: {s.name()}  {round(g.width() * dpr)}×{round(g.height() * dpr)}", i)
        self.screen.setCurrentIndex(min(cfg.screen, self.screen.count() - 1))
        form.addRow("Screen", self.screen)

        self.debug = QCheckBox("Start with debug overlay (AOIs, gaze); toggle with D")
        self.debug.setChecked(cfg.debug)
        form.addRow("", self.debug)

        self.update_label = QLabel("")
        self.update_label.setWordWrap(True)
        self.update_label.setTextFormat(Qt.TextFormat.PlainText)

        upd = QToolButton()
        upd.setText("Updates")
        upd.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(upd)
        menu.addAction("Check for updates", self._check_now)
        menu.addAction("Install from file…", self._install_from_file)
        upd.setMenu(menu)

        buttons = QDialogButtonBox()
        start = buttons.addButton("Start", QDialogButtonBox.ButtonRole.AcceptRole)
        start.setDefault(True)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        footer = QHBoxLayout()
        footer.addWidget(QLabel(f"Version {__version__}"))
        footer.addWidget(upd)
        footer.addStretch()
        footer.addWidget(buttons)

        root = QVBoxLayout(self)
        root.addLayout(form)
        root.addWidget(self.update_label)
        root.addLayout(footer)
        self.resize(640, self.sizeHint().height())
        self._update_enabled()

        if auto_check_updates:
            self._check_async()

    # -- form ------------------------------------------------------------------
    def _select_session(self, path: str) -> None:
        """Select a session file; one that is not in the list yet is added to it."""
        for i in range(self.session.count()):
            if Path(self.session.itemData(i)).resolve() == Path(path).resolve():
                self.session.setCurrentIndex(i)
                return
        self.session.addItem(f"{session_title(path)}  ({path})", path)
        self.session.setCurrentIndex(self.session.count() - 1)

    def _browse_session(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose session file",
                                              str(Path(self.session.currentData()).parent), "Session (*.yaml *.yml)")
        if path:
            self._select_session(path)

    def _with_browse(self, edit: QLineEdit, filt: str) -> QWidget:
        return self._with_button(edit, lambda: self._browse(edit, filt))

    def _with_button(self, field: QWidget, on_browse) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(field, 1)
        b = QPushButton("Browse…")
        b.clicked.connect(lambda: on_browse())
        lay.addWidget(b)
        return w

    def _browse(self, edit: QLineEdit, filt: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose file", str(Path(edit.text()).parent), filt)
        if path:
            edit.setText(path)

    def _update_group(self) -> None:
        """Only sessions with gaze-triggered hints have groups."""
        self.group.setEnabled(is_adaptive(self.session.currentData()))

    def _update_enabled(self) -> None:
        kind = self.source.currentData()
        self.replay_row.setEnabled(kind == "replay")
        self.calibrate.setEnabled(kind == "tobii")  # a webcam always needs it
        self.prolab.setEnabled(kind != "webcam")

    def _accept(self) -> None:
        pid = self.participant.text().strip()
        if not pid:
            QMessageBox.warning(self, "Missing participant", "Please enter a participant ID.")
            return
        if self.group.isEnabled() and not self.group.currentData():
            QMessageBox.warning(self, "Missing group", "This session has gaze-triggered hints. Please choose a group.")
            return
        if self.source.currentData() == "replay" and not Path(self.replay.text()).is_file():
            QMessageBox.warning(self, "Missing replay file", "Please choose a gaze.csv to replay.")
            return
        self.cfg = RunConfig(
            participant=pid,
            session_path=self.session.currentData(),
            group=self.group.currentData() if self.group.isEnabled() else "",
            source=self.source.currentData(),
            replay_path=self.replay.text().strip(),
            prolab=self.prolab.isChecked() and self.source.currentData() != "webcam",
            calibrate=self.calibrate.isChecked() and self.source.currentData() == "tobii",
            screen=self.screen.currentData(),
            debug=self.debug.isChecked(),
        )
        self.accept()

    # -- updates ---------------------------------------------------------------
    def _check_now(self) -> None:
        self._manual_check = True
        self.update_label.setText("Checking for updates…")
        self._check_async()

    def _check_async(self) -> None:
        def work() -> None:
            try:
                self.bridge.release_found.emit(updater.latest_release())
            except Exception as e:  # noqa: BLE001
                self.bridge.check_failed.emit(str(e))

        threading.Thread(target=work, daemon=True).start()

    def _on_check_failed(self, msg: str) -> None:
        if self._manual_check:
            self.update_label.setText(f"Update check failed: {msg}")
        self._manual_check = False

    def _on_release(self, rel: updater.Release) -> None:
        manual, self._manual_check = self._manual_check, False
        if not updater.is_newer(rel.version):
            if manual:
                self.update_label.setText(f"You have the latest version ({__version__}).")
            return
        self.update_label.setText(f"Version {rel.version} is available (you have {__version__}).")
        box = QMessageBox(self)
        box.setWindowTitle("Update available")
        box.setText(f"Version {rel.version} is available. You have {__version__}.\n\n"
                    "Install now? The app will close and restart after the update.\n"
                    "Don't update in the middle of a study unless the team agreed to.")
        box.setDetailedText(rel.notes or "(no release notes)")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if box.exec() == QMessageBox.StandardButton.Yes:
            self._download(rel)

    def _download(self, rel: updater.Release) -> None:
        if sys.platform != "win32":
            QMessageBox.information(self, "Update", "Installing updates is only possible on Windows.")
            return
        dlg = QProgressDialog(f"Downloading {rel.installer_name}…", "", 0, 100, self)
        dlg.setCancelButton(None)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.show()
        self.bridge.progress.connect(lambda d, t: dlg.setValue(int(100 * d / t)) if t else None)
        self.bridge.downloaded.connect(lambda path: (dlg.close(), self._install(Path(path), silent=True)))
        self.bridge.download_failed.connect(
            lambda msg: (dlg.close(), QMessageBox.critical(self, "Update failed", msg)))

        def work() -> None:
            try:
                path = updater.download(rel, paths.updates_dir(), self.bridge.progress.emit)
                self.bridge.downloaded.emit(str(path))
            except Exception as e:  # noqa: BLE001
                self.bridge.download_failed.emit(str(e))

        threading.Thread(target=work, daemon=True).start()

    def _install_from_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose installer", str(Path.home()),
                                              "Installer (tobii_adapt-*-setup.exe)")
        if not path:
            return
        if QMessageBox.question(self, "Install update",
                                f"Run {Path(path).name}?\nThe app will close. Only use installers from the "
                                "project's GitHub releases.") == QMessageBox.StandardButton.Yes:
            self._install(Path(path), silent=False)

    def _install(self, path: Path, silent: bool) -> None:
        try:
            updater.run_installer(path, silent=silent)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Update failed", str(e))
            return
        QApplication.quit()
        sys.exit(0)
