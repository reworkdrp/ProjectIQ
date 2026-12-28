"""Makes the still pictures of the backgrounds (projectiq/ui/assets/sky) with the app's own shader.
Run after changing projectiq/ui/sky.py, on a machine with OpenGL:  python packaging/make_sky.py [page …]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QSize, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)
from projectiq.ui import sky  # noqa: E402

sky.ASSETS.mkdir(parents=True, exist_ok=True)
only = sys.argv[1:] or list(sky.SCENES)
for light in (False, True):
    for page, im in zip(only, sky.render(only, QSize(2560, 1600), 26, light)):
        im.scaled(1920, 1200, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).save(str(sky.ASSETS / f"{page}-{'light' if light else 'dark'}.webp"), "webp", 88)
