# PyInstaller spec — builds a windowed, one-folder ProjectIQ application.
# Run from the repository root:  pyinstaller packaging/ProjectIQ.spec --noconfirm
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = os.path.abspath(".")
PKG = os.path.join(ROOT, "projectiq")

datas = [
    (os.path.join(PKG, "assets"), "projectiq/assets"),
    (os.path.join(PKG, "ui", "assets"), "projectiq/ui/assets"),
    (os.path.join(PKG, "ui", "fonts"), "projectiq/ui/fonts"),
    (os.path.join(PKG, "integrations", "blender"), "projectiq/integrations/blender"),
    (os.path.join(PKG, "integrations", "resolve"), "projectiq/integrations/resolve"),
    (os.path.join(PKG, "integrations", "aftereffects"), "projectiq/integrations/aftereffects"),
    (os.path.join(PKG, "integrations", "unreal"), "projectiq/integrations/unreal"),
]
datas += collect_data_files("certifi")
datas += collect_data_files("imageio_ffmpeg", include_py_files=False)
binaries = collect_dynamic_libs("imageio_ffmpeg")

hiddenimports = [
    "projectiq.integrations.resolve.analyze_drp",
    "projectiq.integrations.aftereffects.analyze_aep",
    "projectiq.integrations.unreal.analyze_uproject",
    "projectiq.integrations.resolve.live",
    "projectiq.core.looks", "projectiq.core.looks_apply", "projectiq.core.livetask", "projectiq.core.helpers",
    "projectiq.core.localai",
    "projectiq.core.boost",
    "projectiq.core.productions",
    "projectiq.ui.flow",
    "OpenEXR",
    "projectiq.ui.dialogs",
    "PySide6.QtSvg",
    "zstandard",
    "cryptography.hazmat.primitives.asymmetric.ed25519",
    "numpy",   # 3D liquid rendering (projectiq/ui/liquid.py)
]

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
              "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtMultimedia", "PySide6.QtCharts",
              "PySide6.QtDataVisualization", "PySide6.QtPdf", "PySide6.QtBluetooth", "PySide6.QtNetworkAuth",
              "matplotlib", "pytest", "bpy"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ProjectIQ",
    icon=os.path.join(PKG, "assets", "projectiq.ico"),
    console=False,
    disable_windowed_traceback=False,
    upx=False,
    version=os.path.join(ROOT, "packaging", "version_info.txt"),
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ProjectIQ")
