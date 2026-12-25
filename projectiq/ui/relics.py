"""One interactive 3D object for every section, in the page's header: it leans towards the pointer, spins with a drag, and
a click sets it off. Each shows what the section does (gears that mesh for Fix, a box that fills for Pack & share…), in a
metal that suits the section's light. It stands large on the stage behind the page, and changing section turns one object
into the next through a cloud of particles. All original shapes; drawn by the same live 3D as the home page (gyro3d)."""
from __future__ import annotations

import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QMatrix4x4, QPainter, QRadialGradient
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import gyro3d as G
from .motion import motion_enabled

GOLD, BRONZE, PEARL = G.GOLD, G.BRONZE, G.PEARL
SILVER, STEEL, COPPER = (.80, .80, .82), (.34, .55, .70), (.95, .46, .30)
JADE, VIOLET, INK = (.24, .66, .46), (.55, .38, .92), (.16, .13, .11)
TAU = 2 * math.pi


# ================================================================ more shapes
def extrude(poly, d: float) -> np.ndarray:
    """A flat outline (star-shaped round its middle) given thickness, with hard edges."""
    p = np.asarray(poly, float)
    c = p.mean(0)
    n, t = len(p), []
    for z in (d / 2, -d / 2):
        for i in range(n):
            a, b = p[i], p[(i + 1) % n]
            t.append([(*c, z), (*a, z), (*b, z)])
    for i in range(n):
        a, b = p[i], p[(i + 1) % n]
        t += [[(*a, d / 2), (*a, -d / 2), (*b, -d / 2)], [(*a, d / 2), (*b, -d / 2), (*b, d / 2)]]
    return G.flat(t)


def gear(teeth: int, r: float, d: float, hole: float = .34) -> np.ndarray:
    out, inn = [], []
    for i in range(teeth):
        for f, k in ((.0, .86), (.18, 1.0), (.42, 1.0), (.60, .86)):
            a = (i + f) / teeth * TAU
            out.append((math.cos(a) * r * k, math.sin(a) * r * k))
            inn.append((math.cos(a) * r * hole, math.sin(a) * r * hole))
    n, t = len(out), []
    for i in range(n):
        j = (i + 1) % n
        for z in (d / 2, -d / 2):
            t += [[(*inn[i], z), (*out[i], z), (*out[j], z)], [(*inn[i], z), (*out[j], z), (*inn[j], z)]]
        for q in (out, inn):
            t += [[(*q[i], d / 2), (*q[i], -d / 2), (*q[j], -d / 2)], [(*q[i], d / 2), (*q[j], -d / 2), (*q[j], d / 2)]]
    return G.flat(t)


def lathe(prof, u: int = 96) -> np.ndarray:
    """A profile [(radius, height)…] turned round the upright axis; soft where it curves gently, sharp at corners."""
    out = []
    a = np.linspace(0, TAU, u + 1)[:, None]
    for (r0, y0), (r1, y1) in zip(prof, prof[1:]):
        n = np.array([y1 - y0, r0 - r1], float)
        n /= np.linalg.norm(n) + 1e-9
        r, y = np.array([[r0, r1]]), np.array([[y0, y1]])
        p = np.stack([np.cos(a) * r, np.broadcast_to(y, (u + 1, 2)), np.sin(a) * r], -1)
        q = np.stack([np.cos(a) * n[0], np.full((u + 1, 1), n[1]), np.sin(a) * n[0]], -1)
        out.append(G._grid(p, np.repeat(q, 2, 1)))
    return np.concatenate(out)


def disc(r: float, h: float, hole: float = 0.0) -> np.ndarray:
    b = min(.02, h / 3)
    return lathe([(hole, -h / 2), (r - b, -h / 2), (r, -h / 2 + b), (r, h / 2 - b), (r - b, h / 2), (hole, h / 2), (hole, -h / 2)])


def shift(m: np.ndarray, x=0.0, y=0.0, z=0.0) -> np.ndarray:
    m = m.copy()
    m[:, :3] += np.array((x, y, z), np.float32)
    return m


NET = [(math.cos(i * 2.39996) * math.sqrt(1 - (1 - 2 * (i + .5) / 22) ** 2), 1 - 2 * (i + .5) / 22,
        math.sin(i * 2.39996) * math.sqrt(1 - (1 - 2 * (i + .5) / 22) ** 2)) for i in range(22)]


def net() -> np.ndarray:
    p = np.array(NET)
    d = np.linalg.norm(p[:, None] - p[None], axis=-1)
    out = [G.sphere(.075, 14, 10, tuple(q)) for q in p]
    for i in range(len(p)):
        for j in np.argsort(d[i])[1:4]:
            if i < j or i not in np.argsort(d[j])[1:4]:
                out.append(G.tube([p[i], (p[i] + p[j]) / 2, p[j]], .017, 6))
    return np.concatenate(out)


BOLT = [(.10, 1.0), (-.52, -.10), (-.08, -.10), (-.22, -1.0), (.52, .22), (.06, .22), (.40, 1.0)]


def bolt() -> np.ndarray:
    """A lightning bolt out of two wedges (each is star-shaped on its own)."""
    return np.concatenate([extrude([(.40, 1.0), (.10, 1.0), (-.52, -.10), (-.08, -.10), (.06, .22)], .26),
                           extrude([(-.08, -.10), (-.22, -1.0), (.52, .22), (.06, .22)], .26)])


def graph() -> np.ndarray:
    n = [(-1.05, .45), (-1.05, -.45), (0, .05), (1.05, .55), (1.05, -.45)]
    out = [G.block(.52, .34, .20, (x, y, 0), .05) for x, y in n]
    for a, b in ((0, 2), (1, 2), (2, 3), (2, 4)):
        p, q = np.array(n[a]) + (.26, 0), np.array(n[b]) - (.26, 0)
        u = np.linspace(0, 1, 18)
        s = u * u * (3 - 2 * u)
        out.append(G.tube(np.stack([p[0] + (q[0] - p[0]) * u, p[1] + (q[1] - p[1]) * s, 0 * u], -1), .030, 8))
        out += [G.sphere(.055, 12, 8, (*p, 0)), G.sphere(.055, 12, 8, (*q, 0))]
    return np.concatenate(out)


def books() -> np.ndarray:
    x, out = -1.0, []
    for w, h, d in ((.24, 1.25, .80), (.18, 1.05, .74), (.30, 1.38, .84), (.16, 1.12, .70), (.26, 1.22, .80), (.20, .98, .72), (.28, 1.30, .82)):
        out.append(G.block(w, h, d, (x + w / 2, h / 2 - .70, 0), .035))
        x += w + .03
    return np.concatenate(out)


def frame(w: float, h: float, t: float = .10, d: float = .09) -> np.ndarray:
    return np.concatenate([G.block(w, t, d, (0, h / 2, 0), .02), G.block(w, t, d, (0, -h / 2, 0), .02),
                           G.block(t, h, d, (-w / 2, 0, 0), .02), G.block(t, h, d, (w / 2, 0, 0), .02)])


def glass(k: float = 1.0) -> np.ndarray:
    """An hourglass outline."""
    y = np.linspace(-1, 1, 25)
    r = .10 + .56 * np.sin(np.abs(y) * math.pi * .5) ** 1.5
    r[np.abs(y) > .92] *= .9
    return lathe(list(zip(r * k, y * .92)))


# ================================================================ the objects: part name → shape, and how each moves
# a scene is a function (t, burst) → [(part, matrix steps, tint, roughness, glow, lift)]; steps are ("r", angle, x, y, z),
# ("t", x, y, z) or ("s", k)
def R(a, x=0, y=1, z=0):
    return "r", a, x, y, z


def T(x, y=0.0, z=0.0):
    return "t", x, y, z


def S(k):
    return "s", k


PARTS = {
    "gem": lambda: G.gem() * np.array([1.75] * 3 + [1] * 3, np.float32), "ring": lambda: G.band(1.36, .07, .07),
    "ringb": lambda: G.beads(24, 1.38, .035), "gearA": lambda: gear(14, .98, .26), "gearB": lambda: gear(9, .64, .26),
    "gearC": lambda: gear(12, .78, .22), "hub": lambda: G.sphere(.17), "face": lambda: G.band(1.25, .11, .08),
    "ticks": lambda: np.concatenate([G.block(.05, .05, .22 if i % 3 == 0 else .12,
                                             (0, 0, 0), .01) @ np.kron(np.eye(2), np.array(
                                                 [[math.cos(a), 0, -math.sin(a)], [0, 1, 0], [math.sin(a), 0, math.cos(a)]])).astype(np.float32)
                                     + np.array([math.sin(a) * 1.02, 0, math.cos(a) * 1.02, 0, 0, 0], np.float32)
                                     for i, a in enumerate(np.linspace(0, TAU, 13)[:-1])]),
    "hand1": lambda: G.block(.05, .05, .88, (0, 0, .36), .015), "hand2": lambda: G.block(.075, .05, .60, (0, 0, .24), .02),
    "frame": lambda: frame(1.35, .86), "pane": lambda: G.block(1.24, .76, .03, (0, 0, 0), .008),
    "scan": lambda: G.block(1.7, .035, .30, (0, 0, 0), .012), "loop": lambda: G.band(1.02, .16, .11),
    "ball": lambda: G.sphere(.40), "cube": lambda: G.block(.64, .64, .64, (0, 0, 0), .06),
    "tray": lambda: np.concatenate([G.block(1.7, .10, 1.2, (0, -.62, 0), .02), G.block(1.7, .86, .08, (0, -.24, .56), .02),
                                    G.block(1.7, .86, .08, (0, -.24, -.56), .02), G.block(.08, .86, 1.2, (-.81, -.24, 0), .02),
                                    G.block(.08, .86, 1.2, (.81, -.24, 0), .02)]),
    "lid": lambda: G.block(1.76, .07, .62, (0, 0, .31), .02), "bit": lambda: G.block(.34, .34, .34, (0, 0, 0), .04),
    "plate": lambda: disc(1.15, .07, .22), "spindle": lambda: disc(.20, 1.15), "arm": lambda: np.concatenate(
        [G.block(.95, .05, .16, (-.44, 0, 0), .015), disc(.13, .12)]),
    "books": books, "graph": graph, "slab": lambda: G.block(1.30, .92, .07, (0, 0, 0), .025), "net": net, "core": lambda: G.sphere(.42),
    "bolt": bolt, "torus": lambda: G.torus(1.22, .035), "blade": lambda: G.block(.40, 1.55, .045, (0, .78, 0), .015),
    "pin": lambda: disc(.11, .55), "drop": lambda: G.sphere(.23), "wheel": lambda: G.torus(.98, .05), "glass": glass,
    "cap": lambda: disc(.68, .10), "post": lambda: disc(.045, 1.84), "sand": lambda: lathe([(0, 0), (.54, 0), (.34, .34), (.03, .70), (0, .70)]),
    "grain": lambda: G.sphere(.035, 10, 8), "bar": lambda: G.block(.30, 1.0, .30, (0, .5, 0), .035), "base": lambda: disc(1.25, .09),
    "bead": lambda: G.sphere(.045, 14, 10), "halo1": lambda: G.torus(2.0, .05), "halo2": lambda: G.torus(1.55, .05),
}


def analyse(t, b):
    y = math.sin(t * .9) * .85
    k = math.sqrt(max(.12, 1 - (y / 1.36) ** 2))
    return [("gem", [R(t * .3)], STEEL, .20, 0, .05), ("ring", [T(0, y), S(k)], GOLD, .18, 0, .12 + b * .3), ("ringb", [T(0, y), S(k)], PEARL, .14, 0, .1)]


def fix(t, b):
    a = t * .5
    return [("gearA", [T(-.48, .10), R(a, 0, 0, 1)], COPPER, .26, 0, .04), ("gearB", [T(.98, .52), R(-a * 14 / 9 + .20, 0, 0, 1)], GOLD, .20, 0, .05),
            ("gearC", [T(.80, -.92), R(-a * 14 / 12 + .14, 0, 0, 1)], SILVER, .24, 0, .02), ("hub", [T(-.48, .10)], PEARL, .15, 0, .1),
            ("hub", [T(.98, .52), S(.7)], PEARL, .15, 0, .1), ("hub", [T(.80, -.92), S(.8)], PEARL, .15, 0, .1)]


def forecast(t, b):
    f = [R(1.2, 1, 0, 0)]
    return [("face", f, GOLD, .20, 0, .05), ("ticks", f, PEARL, .2, 0, .15), ("hand1", f + [R(-t * .9)], SILVER, .18, 0, .15),
            ("hand2", f + [R(-t * .075 - 1)], STEEL, .2, 0, .15), ("hub", f + [S(.6)], GOLD, .15, 0, .2), ("ring", [R(t * .25), R(1.35, 0, 0, 1), S(1.08)], BRONZE, .3, 0, .02)]


def check(t, b):
    out = []
    for i in range(4):
        z = (i - 1.5) * .58
        hit = max(0.0, 1 - abs(((t * .55) % 1.6) * 1.9 - .5 - i * .58) * 2.2)
        out += [("frame", [R(-.55), T(0, 0, z)], GOLD, .20, 0, .03 + hit * .4), ("pane", [R(-.55), T(0, 0, z)], JADE if i != 2 else COPPER, .30, 0, .02 + hit * .55)]
    return out + [("scan", [R(-.55), T(0, -.72, (((t * .55) % 1.6) * 1.9 - .5) - .87)], PEARL, .1, 0, .7)]


def convert(t, b):
    x = math.sin(t * .8) * 1.45
    ball = x < 0
    k = min(1.0, .35 + abs(x) * .9)
    return [("loop", [R(math.pi / 2, 0, 0, 1)], GOLD, .18, 0, .06 + .5 * max(0, 1 - abs(x) * 2)),
            ("ball" if ball else "cube", [T(x), R(t * 1.2, .4, 1, .2), S(k)], VIOLET if ball else COPPER, .20, 0, .10)]


def pack(t, b):
    out = [("tray", [], BRONZE, .32, 0, .05)]
    o = .5 + .5 * math.cos(t * .55)
    for z, s in ((.60, 1), (-.60, -1)):
        out.append(("lid", [T(0, .22, z), *([R(math.pi)] if s > 0 else []), R(-(.25 + 1.75 * o), 1, 0, 0)], GOLD, .22, 0, .05))
    for i, (x, z, c) in enumerate(((-.45, .15, STEEL), (.05, -.2, VIOLET), (.48, .12, JADE))):
        d = max(0.0, min(1.0, o * 1.9 - .35 - i * .22))
        out.append(("bit", [T(x, -.36 + d * (1.25 + i * .16), z), R(t * .8 * d + i)], c, .2, 0, .08))
    return out


def space(t, b):
    out = [("spindle", [], SILVER, .22, 0, .04)]
    for i in range(3):
        out.append(("plate", [T(0, (i - 1) * .36), R(t * 1.4)], (STEEL, SILVER, GOLD)[i], .14, 0, .03))
    return out + [("arm", [T(1.38, .54, .55), R(.55 + .24 * math.sin(t * 2.1))], COPPER, .2, 0, .12)]


def library(t, b):
    return [("books", [R(math.sin(t * .35) * .5 - .3)], JADE, .30, 0, .05), ("base", [T(0, -.78), S(1.02)], GOLD, .22, 0, .03)]


def nodes(t, b):
    p = (t * .5) % 1
    return [("graph", [R(math.sin(t * .4) * .35)], JADE, .24, 0, .06), ("hub", [R(math.sin(t * .4) * .35), T(-.8 + p * 1.6, .05 + .1 * math.sin(p * 6), .16), S(.45)],
                                                                          PEARL, .1, .9, 0)]


def versions(t, b):
    out = []
    for i in range(5):
        u = (i + (t * .22) % 1) / 5
        out.append(("slab", [R(-1.0), T(0, (u - .5) * .30, (u - .5) * 2.3), S(.72 + .34 * u)], GOLD if i % 2 else STEEL, .22, 0, .02 + .15 * u))
    return out


def brain(t, b):
    return [("net", [R(t * .35), S(1.22)], VIOLET, .20, 0, .14 + b * .3), ("core", [S(1 + .07 * math.sin(t * 2.2))], GOLD, .3, .85, 0)]


def doctor(t, b):
    return [("ball", [S(1.7)], PEARL, .22, 0, .03), ("torus", [T(0, math.sin(t * .9) * .5), S(math.sqrt(1 - (math.sin(t * .9) * .5 / 1.3) ** 2) * .82)], GOLD, .16, 0, .3),
            ("torus", [R(math.pi / 2, 1, 0, 0), R(t * .3), S(.98)], VIOLET, .2, 0, .15), ("torus", [R(math.pi / 2, 0, 0, 1), R(t * .2), S(1.08)], SILVER, .2, 0, .06)]


def optimise(t, b):
    return [("bolt", [R(math.sin(t * .6) * .7), S(1.15)], GOLD, .16, 0, .12 + b * .4), ("torus", [R(1.15, 1, 0, 0), R(t * .8)], VIOLET, .2, 0, .15),
            ("hub", [R(1.15, 1, 0, 0), R(t * .8), T(1.22), S(.55)], PEARL, .1, .8, 0)]


FAN = ((.86, .22, .20), (.96, .50, .16), (.95, .78, .24), (.30, .68, .38), (.18, .60, .66), (.22, .36, .80), (.56, .30, .76))


def colour(t, b):
    w = .34 + .06 * math.sin(t * .7) + b * .08
    return [("blade", [T(0, -.85), R(-(i - 3) * w, 0, 0, 1), T(0, .06, (i - 3) * .055)], c, .26, 0, .13) for i, c in enumerate(FAN)] + \
           [("pin", [T(0, -.80), R(math.pi / 2, 1, 0, 0)], GOLD, .16, 0, .1)]


def palettes(t, b):
    out = [("wheel", [R(1.1, 1, 0, 0)], GOLD, .18, 0, .05)]
    for i, c in enumerate(FAN):
        a = i / 7 * TAU + t * .35
        out.append(("drop", [R(1.1, 1, 0, 0), T(math.cos(a) * .98, 0, math.sin(a) * .98), S(1 + .16 * math.sin(t * 1.5 + i))], c, .16, 0, .14))
    return out + [("hub", [S(1.7)], PEARL, .14, 0, .06)]


def insights(t, b):
    out = [("base", [T(0, -.95)], BRONZE, .3, 0, .03)]
    for i in range(5):
        h = .55 + .24 * i + .16 * math.sin(t * .9 + i * 1.1)
        out.append(("bar", [T((i - 2) * .42, -.90), ("v", h)], (STEEL, SILVER, GOLD, COPPER, GOLD)[i], .2, 0, .06))
    return out


def activity(t, b):
    turn = (t % 9) / 9
    flip = math.pi * (max(0.0, min(1.0, (turn - .86) / .14)) ** 2 * (3 - 2 * max(0.0, min(1.0, (turn - .86) / .14))) + int(t // 9))
    k = min(1.0, turn / .84)
    s = [R(flip, 0, 0, 1)]
    up = 1 if int(t // 9) % 2 == 0 else -1
    out = [("cap", s + [T(0, .97)], GOLD, .2, 0, .04), ("cap", s + [T(0, -.97)], GOLD, .2, 0, .04)]
    out += [("post", s + [R(i * TAU / 3), T(.60)], BRONZE, .25, 0, .04) for i in range(3)]
    hold = [R(0 if up > 0 else math.pi, 0, 0, 1)]
    out.append(("sand", s + hold + [T(0, -.90), S(max(.05, k))], COPPER, .5, 0, .16))
    out.append(("sand", s + hold + [T(0, .88 - .0), R(math.pi, 1, 0, 0), S(max(.05, 1 - k) * .98)], COPPER, .5, 0, .16))
    if turn < .84:
        out += [("grain", s + hold + [T(0, .42 - ((t * 1.6 + i / 5) % 1) * 1.15)], PEARL, .3, 0, .3) for i in range(5)]
    return out


def settings(t, b):
    return [("gearA", [R(t * .35, 0, 0, 1), S(1.2)], GOLD, .20, 0, .05), ("loop", [R(math.pi / 2, 1, 0, 0), S(.40)], SILVER, .2, 0, .06), ("hub", [], PEARL, .14, 0, .1),
            ("ring", [R(.9, 1, 0, 0), R(t * .3), S(1.06)], BRONZE, .28, 0, .04)]


ZOOM = {"export check": 1.42, "convert": 1.42, "presets & nodes": 1.55, "versions": 1.5, "activity": 1.12, "library": 1.12, "pack & share": 1.2,
        "smart optimizer": .95, "render forecast": 1.05}
SCENES = {"analyse": analyse, "render forecast": forecast, "fix": fix, "smart optimizer": optimise, "export check": check, "convert": convert,
          "pack & share": pack, "space saver": space, "library": library, "presets & nodes": nodes, "versions": versions, "ai analysis": brain,
          "scene doctor": doctor, "colour assistant": colour, "palettes": palettes, "insights": insights, "activity": activity,
          "settings": settings, "enhance": palettes, "dashboard": insights}
LIGHT = {"analyse": "#4FD3FF", "render forecast": "#4FD3FF", "versions": "#4FD3FF", "ai analysis": "#A06BFF", "scene doctor": "#A06BFF",
         "smart optimizer": "#A06BFF", "library": "#3FE0A5", "presets & nodes": "#3FE0A5"}


def home(t, b):
    """What the home page's gyroscope leaves behind: its rings and heart, as a starting point for particles."""
    return [("halo1", [R(1.2, 1, 0, 0)], GOLD, .2, 0, 0), ("halo2", [R(1.1, 0, 0, 1)], GOLD, .2, 0, 0), ("ball", [S(1.3)], PEARL, .2, 0, 0)]


_POINTS: dict[str, tuple[np.ndarray, np.ndarray]] = {}
N_POINTS = 3400


def _surface(name: str) -> tuple[np.ndarray, np.ndarray]:
    """(triangles, running share of area) of a part, for spreading particles evenly over it."""
    if name not in _POINTS:
        t = np.asarray(PARTS[name](), float)[:, :3].reshape(-1, 3, 3)
        a = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)
        _POINTS[name] = (t, np.cumsum(a))
    return _POINTS[name]


def points(scene, zoom: float, rnd) -> tuple[np.ndarray, np.ndarray]:
    """Particles over a whole object: (positions, colours), sorted from bottom to top so shapes flow into each other."""
    got = []
    for name, steps, tint, *_ in scene:
        t, area = _surface(name)
        m = np.array(matrix(QMatrix4x4(), steps).copyDataTo(), float).reshape(4, 4)
        got.append((t, area, m, tint, area[-1] * abs(np.linalg.det(m[:3, :3])) ** (2 / 3)))
    w = np.array([g[4] for g in got]) ** .75                    # small parts get a fair share
    n = np.maximum(12, (w / w.sum() * N_POINTS).astype(int))
    pos, col = [], []
    for (t, area, m, tint, _a), k in zip(got, n):
        tri = t[np.searchsorted(area, rnd.random(k) * area[-1]).clip(0, len(t) - 1)]
        u, v = rnd.random((2, k, 1))
        s = np.sqrt(u)
        q = tri[:, 0] * (1 - s) + tri[:, 1] * s * (1 - v) + tri[:, 2] * s * v
        pos.append((q @ m[:3, :3].T + m[:3, 3]) * zoom)
        col.append(np.tile(tint, (k, 1)))
    pos, col = np.concatenate(pos), np.concatenate(col)
    i = rnd.permutation(len(pos))
    i = np.resize(i, N_POINTS)
    i = i[np.argsort(pos[i, 1] + rnd.random(N_POINTS) * .5)]
    return pos[i], col[i]


BUSY: dict[int, float] = {}                                     # jobs running with progress: id → 0..1 (widgets.run_bg)


class Actor:
    """The section's object, large, on the stage behind the page: seen clearly between the panels and frosted through them.
    One per window. When the section changes, the old object breaks into particles that form the new one."""
    W, H = 960, 730
    MORPH = 1.25

    def __init__(self):
        self.title = None                                      # None: the home page, which has its own 3D
        self.scene = None
        self.zoom = 1.0
        self.light = QColor("#FFB45A")
        self.at = QPointF(0, 0)
        self.t, self.turn, self.vel, self.burst = 2.0, 0.0, 0.0, 0.0
        self.mx = self.my = self._mx = self._my = 0.0
        self.held = False
        self.k = 1.0
        self.cloud = None
        self.old = None
        self.im = None
        self.busy = 0.0                                        # eases in and out while something is working
        self.share = 0.0
        self.scale, self.cost, self.still = 1.0, [], False
        self.rnd = np.random.default_rng(5)

    @property
    def available(self) -> bool:
        return G.shared() is not None

    @property
    def lively(self) -> bool:
        """Moving enough that a slow picture would show."""
        return self.k < 1 or self.held or abs(self.vel) > .01 or self.burst > .05 or self.busy > .3

    def rect(self) -> QRectF:
        return QRectF(self.at.x() - self.W / 2, self.at.y() - self.H / 2, self.W, self.H)

    def play(self, title: str | None, at: QPointF | None = None):
        title = title.lower() if title else None
        if at is not None:
            self.at = QPointF(at)
        if title == self.title and (title is None or self.scene is not None):
            return
        old_scene, old_zoom, old_t = (self.scene or home), self.zoom, self.t
        first = self.title is None and self.im is None and self.scene is None
        self.title = title
        self.scene = SCENES.get(title) if title else None
        if self.scene is None:
            self.im, self.cloud, self.k = None, None, 1.0
            return
        self.zoom = ZOOM.get(title, 1.0)
        self.light = QColor(LIGHT.get(title, "#FFB45A"))
        self.turn, self.vel, self.burst = 0.0, 0.0, 0.0
        if motion_enabled() and self.available and not self.still:
            self.old = (old_scene, old_zoom, old_t) if not first else (home, 1.0, 0.0)
            pa, ca = points(self.old[0](old_t, 0), old_zoom, self.rnd)
            pb, cb = points(self.scene(self.t + .7, 0), self.zoom, self.rnd)
            self.cloud = np.concatenate([pa, pb, ca, cb, self.rnd.random((N_POINTS, 1))], 1).astype(np.float32)
            self.k = 0.0
        else:
            self.k, self.cloud = 1.0, None

    def advance(self, dt: float) -> bool:
        """One step. True when there's a new picture."""
        g = G.shared()
        if self.scene is None or g is None:
            return False
        if BUSY:
            self.share += (max(BUSY.values()) - self.share) * .15
        self.busy += ((1.0 if BUSY else 0.0) - self.busy) * .10
        if not BUSY and self.busy < .05:
            self.share = 0.0
        if self.still and self.im is not None and not self.held and abs(self.vel) < .002 and self.burst <= 0 and not BUSY:
            return False
        self.t += dt * (1 + 5 * self.burst + 2.6 * self.busy)
        self.burst = max(0.0, self.burst - dt * .8)
        self._mx += (self.mx - self._mx) * .12
        self._my += (self.my - self._my) * .12
        if not self.held:
            self.turn += self.vel
            self.vel *= .95
            if abs(self.vel) < .01:
                self.turn -= self.turn * .010
        if self.k < 1:
            self.k = min(1.0, self.k + dt / self.MORPH)
            if self.k >= 1:
                self.cloud = self.old = None
        k = self.k
        scene, zoom, cut = self.scene(self.t, self.burst), self.zoom, 0.0
        cloud = self.cloud if .04 < k < .985 else None
        if k < .22:                                            # the old one breaks up…
            scene, zoom, cut = self.old[0](self.old[2] + k, 0), self.old[1], k / .22
            if self.old[0] is home:
                cut = 1.0
        elif k < .70:
            cut = 1.0
        elif k < 1:                                            # …and the new one closes up
            cut = 1 - (k - .70) / .30
        size = QSize(int(self.W * self.scale), int(self.H * self.scale))
        t0 = time.perf_counter()
        try:
            self.im = g.relic(size, scene, PARTS, .36 + self.turn + self._mx * .55, .32 + self._my * .30, zoom, cut, cloud, k,
                              self.share if self.busy > .25 else None, self.t)
        except Exception:                                      # noqa: BLE001 — the driver went away
            G.forget()
            self.im = None
            return False
        self.cost.append(time.perf_counter() - t0)
        if len(self.cost) >= 24:
            c, self.cost = sorted(self.cost)[12], []
            if c > .020:
                if self.scale > .55:
                    self.scale *= .8
                elif c > .045:
                    self.still = True                          # a slow PC: it moves only when touched
        return True

    def paint(self, p: QPainter):
        if self.im is None:
            return
        r = self.rect()
        c, rad = r.center(), self.H * .42
        g = QRadialGradient(c, rad)
        for at, a in ((0, .22 + .2 * self.burst + .12 * self.busy), (.45, .08), (1, 0)):
            q = QColor(self.light)
            q.setAlphaF(min(1.0, a))
            g.setColorAt(at, q)
        p.setPen(Qt.NoPen)
        p.fillRect(QRectF(c.x() - rad, c.y() - rad, 2 * rad, 2 * rad), g)
        p.drawImage(r, self.im)


class Relic(QWidget):
    """The place in the page's header where the section's object is grabbed: the object itself is drawn, large, on the stage
    behind (Actor)."""
    W, H = 290, 116
    see_through = True                                         # the stage may redraw under it at full speed

    def __init__(self, title: str):
        super().__init__()
        self.title = title
        self.scene = SCENES.get(title.lower())
        self.setFixedSize(self.W, self.H)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.setAccessibleName(f"{title}, 3D object")
        self._press = self._drag = None

    def actor(self) -> Actor | None:
        w = self.window()
        cw = getattr(w, "centralWidget", None)
        return getattr(cw(), "actor", None) if callable(cw) else None

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.place)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.place()

    def moveEvent(self, e):
        super().moveEvent(e)
        QTimer.singleShot(0, self.place)

    def place(self):
        a = self.actor()
        if a is None or not self.isVisible():
            return
        if not a.available:                                    # no 3D on this PC: nothing to grab, the header closes up
            self.hide()
            return
        c = self.mapTo(self.window().centralWidget(), self.rect().center())
        # it reaches down behind the first panel, and never over the title on a narrow window
        a.play(self.title, QPointF(c.x() - 105, c.y() + 140))

    def mousePressEvent(self, e):
        a = self.actor()
        if e.button() == Qt.LeftButton and a is not None:
            self._press, self._drag = e.position(), e.position().x()
            a.held, a.vel = True, 0.0
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        a = self.actor()
        if a is None:
            return
        if self._press is not None:
            a.vel = (e.position().x() - self._drag) * .010
            a.turn += a.vel
            self._drag = e.position().x()

    def mouseReleaseEvent(self, e):
        a = self.actor()
        if a is None:
            return
        if self._press is not None and (e.position() - self._press).manhattanLength() < 5:
            a.burst = 1.0
        a.held, self._press = False, None
        self.setCursor(Qt.OpenHandCursor)


def matrix(base: QMatrix4x4, steps) -> QMatrix4x4:
    m = base * QMatrix4x4()                                   # a copy
    for s in steps:
        if s[0] == "r":
            m.rotate(math.degrees(s[1]), *s[2:])
        elif s[0] == "t":
            m.translate(*s[1:])
        elif s[0] == "v":
            m.scale(1, s[1], 1)
        else:
            m.scale(s[1])
    return m
