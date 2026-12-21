# PyInstaller build spec (one-folder app). Build with:
#   uv run pyinstaller installer/tobii_adapt.spec --noconfirm
# Output: dist/tobii_adapt/tobii_adapt(.exe)
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

root = Path(SPECPATH).parent  # noqa: F821 (SPECPATH is provided by PyInstaller)

datas = [(str(root / "stimuli"), "stimuli")]
binaries = []
hiddenimports = ["tobii_research"]
# The Tobii Pro SDK ships native libraries inside the "tobiiresearch" package.
d, b, h = collect_all("tobiiresearch")
datas += d
binaries += b
hiddenimports += h

a = Analysis(
    [str(root / "installer" / "entry.py")],
    pathex=[str(root / "src")],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "eyetrax", "mediapipe", "cv2"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="tobii_adapt",
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="tobii_adapt", upx=False)
