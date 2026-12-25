"""Tabs and sub-pages: 6 free tabs and 3 Pro tabs. Every feature lives inside one of them; related pages are
reached with the switch under the page title, and the parent tab stays highlighted in the sidebar."""
from __future__ import annotations

# (key, label, icon) — the sidebar
NAV = [
    ("dashboard", "Command Centre", "dashboard"),
    ("analyse", "Analyse", "analyse"),
    ("fix", "Fix", "fix"),
    ("deliver", "Deliver", "film"),
    ("space", "Space Saver", "disk"),
    ("library", "Library", "library"),
]
# (key, label, icon, licence feature, fully locked on Free?)
PRO_NAV = [
    ("ai_analysis", "AI Analysis", "analyse", "ai_analysis", False),   # Scene Doctor's measured check is free
    ("optimizer", "Smart Optimizer", "bolt", "smart_optimizer", True),
    ("colour", "Colour Assistant", "palette", "colour_assistant", False),  # consistency check is free
]
# sub-pages under each tab: (key, label)
GROUPS = {
    "dashboard": [("dashboard", "Overview"), ("insights", "Insights"), ("activity", "Activity")],
    "analyse": [("analyse", "Report"), ("forecast", "Render Forecast")],
    "deliver": [("deliver", "Export Check"), ("convert", "Convert"), ("pack", "Pack & share")],
    "colour": [("colour", "Shot matching"), ("palettes", "Palettes")],
    "library": [("library", "Assets"), ("nodes", "Presets & Nodes"), ("versions", "Versions")],
    "ai_analysis": [("ai_analysis", "Project analysis"), ("doctor", "Scene Doctor")],
}
NAV_PARENT = {k: parent for parent, items in GROUPS.items() for k, _ in items if k != parent}


def switch(key: str):
    """The sub-page switch for the tab that `key` belongs to."""
    from .widgets import SubNav
    parent = NAV_PARENT.get(key, key)
    return SubNav(GROUPS[parent], key) if parent in GROUPS else None
