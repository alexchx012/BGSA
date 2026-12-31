from pathlib import Path
import os

from PyInstaller.utils.hooks import collect_all


ROOT = Path(SPECPATH).resolve().parents[1]
CONFIG_PATH = Path(os.environ["BGSA_BUILD_CONFIG"]).resolve()
VERSION = os.environ["BGSA_CLIENT_VERSION"]
OUTPUT_NAME = f"BGSA-Workbench-v{VERSION}"

fluent_datas, fluent_binaries, fluent_hiddenimports = collect_all("qfluentwidgets")
fluent_datas.append((str(CONFIG_PATH), "."))

analysis = Analysis(
    [str(ROOT / "src" / "bgsa" / "client" / "main.py")],
    pathex=[str(ROOT / "src")],
    binaries=fluent_binaries,
    datas=fluent_datas,
    hiddenimports=fluent_hiddenimports + ["PySide6.QtNetwork", "PySide6.QtSvg"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tests"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(analysis.pure)
executable = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="BGSA",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)
bundle = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=OUTPUT_NAME,
)
