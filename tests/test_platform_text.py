"""Mac and Windows see their own words and their own workstation details."""
import subprocess
import sys

from projectiq.ui import platform_text as pt


def test_mac_words():
    f = lambda s: pt.for_os(s, mac=True)
    assert f("Press Ctrl+Shift+V in Blender") == "Press Cmd+Shift+V in Blender"
    assert f("Open the ring with Ctrl + Alt + Space") == "Open the ring with Cmd + Option + Space"
    assert f("Show it in Explorer") == "Show it in Finder"
    assert f("Not available on this PC") == "Not available on this Mac"
    assert f("Start ProjectIQ in the background when Windows starts") == \
        "Start ProjectIQ in the background when you log in"
    assert f("Show Windows notifications while ProjectIQ is in the notification area") == \
        "Show macOS notifications while ProjectIQ is in the menu bar"
    assert f("Light, dark or Match Windows") == "Light, dark or Match macOS"
    assert f("Alt-click the stopwatch") == "Option-click the stopwatch"
    assert f("8 GB VRAM") == "8 GB GPU memory"
    assert f("windows of the app") == "windows of the app"          # only the system's name changes


def test_windows_text_is_untouched():
    s = "Press Ctrl+V on this PC in Explorer"
    assert pt.for_os(s, mac=False) == s


def test_every_qt_text_goes_through_on_a_mac():
    code = r'''
import os; os.environ["QT_QPA_PLATFORM"] = "offscreen"
from projectiq.ui import platform_text as pt
pt.install(force=True)
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QCheckBox, QComboBox, QMenu
app = QApplication([])
l = QLabel("this PC"); l2 = QLabel(); l2.setText("Ctrl+C"); b = QPushButton("Explorer")
c = QCheckBox("when Windows starts"); b.setToolTip("your PC"); cb = QComboBox(); cb.addItems(["Put the PC to sleep"])
m = QMenu(); a = m.addAction("Copy (Ctrl+C)")
print("|".join([l.text(), l2.text(), b.text(), c.text(), b.toolTip(), cb.itemText(0), a.text()]))
'''
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == ("this Mac|Cmd+C|Finder|when you log in|your Mac|Put the Mac to sleep|"
                                  "Copy (Cmd+C)"), out.stderr


def test_workstation_rows_differ():
    from projectiq.ui.pages.dashboard import workstation_rows
    mac_hw = {"cpu": "Apple M3 Pro", "cpu_cores": 11, "cpu_threads": 11, "cpu_perf_cores": 5, "cpu_eff_cores": 6,
              "ram_gb": 18, "ram_available_gb": 7,
              "gpus": [{"name": "Apple M3 Pro", "vram_gb": 13.5, "vendor": "Apple", "unified": True, "cores": 14,
                        "metal": True}],
              "storage": [{"mount": "/", "name": "Macintosh HD", "location": "Internal", "media_type": "SSD",
                           "bus": "NVMe", "total_gb": 494, "free_gb": 120}]}
    rows = workstation_rows(mac_hw, mac=True)
    text = " | ".join(f"{t} — {s}" for _, t, s in rows)
    assert "11-core CPU · 5 performance + 6 efficiency" in text and "14-core GPU" in text
    assert "18 GB unified memory" in text and "Shared by the CPU and GPU" in text and "Metal" in text
    assert "Macintosh HD  120 GB free of 494 GB — Internal SSD" in text and "VRAM" not in text
    win_hw = {"cpu": "AMD Ryzen 7 7840HS", "cpu_cores": 8, "cpu_threads": 16, "ram_gb": 32, "ram_available_gb": 20,
              "gpus": [{"name": "NVIDIA GeForce RTX 4060 Laptop GPU", "vram_gb": 8, "vendor": "NVIDIA"}],
              "storage": [{"mount": "C:\\", "total_gb": 953, "free_gb": 300, "media_type": "SSD", "bus": "NVMe"}]}
    text = " | ".join(f"{t} — {s}" for _, t, s in workstation_rows(win_hw, mac=False))
    assert "8 cores · 16 threads" in text and "8 GB VRAM · Blender: OptiX" in text
    assert "32 GB system memory" in text and "C:\\  300 GB free of 953 GB — SSD · NVMe" in text
