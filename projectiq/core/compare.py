"""Side-by-side comparison of two analysis reports (e.g. two versions of a project, or before/after optimising)."""
from __future__ import annotations

from .findings import LEVEL_ORDER, LEVELS, finding_level, fmt_bytes, fmt_num, level_counts


def _metric_rows(a: dict, b: dict) -> list[dict]:
    """Comparable numeric metrics. better: 'lower' or 'higher' (None = neutral)."""
    rows = []

    def add(label, va, vb, fmt, better):
        if va is None and vb is None:
            return
        rows.append({"label": label, "a": va, "b": vb, "a_text": "—" if va is None else fmt(va),
                     "b_text": "—" if vb is None else fmt(vb), "better": better,
                     "verdict": _verdict(va, vb, better)})

    add("Health", a.get("health"), b.get("health"), str, "higher")
    ba, bb = a.get("bottleneck") or {}, b.get("bottleneck") or {}
    add("Estimated memory", ba.get("memory_estimate_gb"), bb.get("memory_estimate_gb"),
        lambda v: f"{v:.2f} GB", "lower")
    add("Render cost index", ba.get("cost_index"), bb.get("cost_index"), lambda v: f"{v:g}", "lower")
    sa, sb = a.get("stats") or {}, b.get("stats") or {}
    if a.get("app") == b.get("app") == "blender":
        ta, tb = sa.get("totals") or {}, sb.get("totals") or {}
        add("Triangles (evaluated)", ta.get("tris_evaluated"), tb.get("tris_evaluated"), fmt_num, "lower")
        add("Objects", ta.get("objects"), tb.get("objects"), fmt_num, None)
        add("Materials", len(sa.get("materials") or []), len(sb.get("materials") or []), str, None)
        tex = lambda s: sum(i.get("memory_bytes", 0) for i in s.get("images") or [] if i.get("users"))  # noqa: E731
        add("Texture memory", tex(sa), tex(sb), fmt_bytes, "lower")
        ra, rb = sa.get("render") or {}, sb.get("render") or {}
        add("Render samples", ra.get("samples"), rb.get("samples"), fmt_num, "lower")
        add("Max light bounces", ra.get("max_bounces"), rb.get("max_bounces"), str, "lower")
        miss = lambda s: sum(1 for d in s.get("dependencies") or [] if not d.get("exists"))  # noqa: E731
        add("Missing files", miss(sa), miss(sb), str, "lower")
    elif a.get("app") == b.get("app") == "resolve":
        for k, lbl in (("video_clips", "Video clips"), ("fusion_comps", "Fusion compositions"),
                       ("color_nodes", "Colour nodes"), ("noise_reduction", "Noise reduction")):
            add(lbl, sa.get(k), sb.get(k), fmt_num, None if k == "video_clips" else "lower")
        add("Offline media", len(sa.get("missing_media") or []), len(sb.get("missing_media") or []), str, "lower")
    elif a.get("app") == b.get("app") == "aftereffects":
        add("Compositions", sa.get("comp_count"), sb.get("comp_count"), str, None)
        add("Effect instances", sa.get("effect_instances"), sb.get("effect_instances"), fmt_num, "lower")
        add("Expressions", sa.get("expressions"), sb.get("expressions"), fmt_num, "lower")
        add("Missing footage", len(sa.get("missing_footage") or []), len(sb.get("missing_footage") or []), str,
            "lower")
    return rows


def _verdict(va, vb, better) -> str:
    if va is None or vb is None or va == vb or better is None:
        return "same" if va == vb else "changed"
    improved = vb < va if better == "lower" else vb > va
    return "better" if improved else "worse"


def compare_reports(a: dict, b: dict) -> dict:
    """a = the older/baseline report, b = the newer one."""
    fa = {f["id"]: f for f in a.get("findings", []) if f.get("severity") != "good"}
    fb = {f["id"]: f for f in b.get("findings", []) if f.get("severity") != "good"}
    order = lambda f: (LEVEL_ORDER.get(finding_level(f), 9), f.get("title", ""))  # noqa: E731
    resolved = sorted((fa[i] for i in fa if i not in fb), key=order)
    new = sorted((fb[i] for i in fb if i not in fa), key=order)
    persisting = []
    for i in fa.keys() & fb.keys():
        la, lb = finding_level(fa[i]), finding_level(fb[i])
        persisting.append({"finding": fb[i], "level_before": la, "level_after": lb,
                           "change": ("better" if LEVEL_ORDER[lb] > LEVEL_ORDER[la] else
                                      "worse" if LEVEL_ORDER[lb] < LEVEL_ORDER[la] else "same")})
    persisting.sort(key=lambda p: order(p["finding"]))
    la, lb = level_counts(a.get("findings", [])), level_counts(b.get("findings", []))
    ha, hb = a.get("health"), b.get("health")
    return {
        "same_app": a.get("app") == b.get("app"),
        "health_delta": (hb - ha) if ha is not None and hb is not None else None,
        "levels": {lv: {"a": la[lv], "b": lb[lv], "delta": lb[lv] - la[lv]} for lv in LEVELS},
        "metrics": _metric_rows(a, b),
        "resolved": resolved, "new": new, "persisting": persisting,
    }
