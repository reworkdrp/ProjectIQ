"""Tabs and sub-pages: 6 free tabs and 4 Pro tabs. Every feature lives inside one of them; related pages are
reached with the switch under the page title, and the parent tab stays highlighted in the sidebar."""
from __future__ import annotations

# (key, label, icon) — the sidebar
NAV = [
    ("dashboard", "Command Centre", "dashboard"),
    ("analyse", "Analyse", "analyse"),
    ("monitor", "Live", "pulse"),
    ("fix", "Fix & Render", "fix"),
    ("enhance", "Enhance", "enhance"),
    ("library", "Library", "library"),
]
# (key, label, icon, licence feature, fully locked on Free?)
PRO_NAV = [
    ("ai_analysis", "AI Analysis", "analyse", "ai_analysis", False),   # Scene Doctor's measured check is free
    ("optimizer", "Smart Optimizer", "bolt", "smart_optimizer", True),
    ("assistant", "Assistant", "sparkle", "assistant", True),
    ("colour", "Colour Assistant", "palette", "colour_assistant", False),  # consistency check is free
]
# sub-pages under each tab: (key, label)
GROUPS = {
    "dashboard": [("dashboard", "Overview"), ("insights", "Insights")],
    "monitor": [("monitor", "Live monitor"), ("activity", "Activity")],
    "fix": [("fix", "Fix"), ("renders", "Render queue"), ("pack", "Pack & share")],
    "enhance": [("enhance", "Scene Enhance"), ("recommend", "Recommendations"), ("palettes", "Palettes")],
    "library": [("library", "Assets"), ("nodes", "Presets & Nodes"), ("versions", "Versions")],
    "ai_analysis": [("ai_analysis", "Project analysis"), ("doctor", "Scene Doctor")],
}
NAV_PARENT = {k: parent for parent, items in GROUPS.items() for k, _ in items if k != parent}


def switch(key: str):
    """The sub-page switch for the tab that `key` belongs to."""
    from .widgets import SubNav
    parent = NAV_PARENT.get(key, key)
    return SubNav(GROUPS[parent], key) if parent in GROUPS else None
