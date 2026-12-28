"""What each section's object is made of and how it moves: machined gears, a chronometer, a hard drive, bound books… All of it is
modelled in code from rounded blocks, bevelled outlines and turned profiles (pbr.py); nothing is loaded from a file.

PARTS: name → shape. A scene is a function (t, burst) → [(part, steps, colour, material, glow)]; steps are R(angle, axis),
T(x, y, z), S(k) and ("v", k), a stretch upwards. Parts can bring their own colours and materials."""
from __future__ import annotations

import math

import numpy as np

from . import gyro3d as G
from . import pbr as B
from .pbr import around, disc, join, lathe, move, paint, rbox, rrect, slab

TAU = 2 * math.pi
GOLD, BRONZE, PEARL = (1.0, .70, .33), (.52, .30, .14), (.93, .90, .84)
SILVER, STEEL, COPPER, DARK = (.90, .90, .91), (.56, .60, .65), (.95, .52, .36), (.045, .042, .042)
JADE, VIOLET, IVORY = (.05, .36, .23), (.26, .12, .62), (.86, .80, .68)
FAN = ((.70, .06, .05), (.88, .27, .04), (.90, .56, .06), (.10, .42, .16), (.03, .36, .42), (.04, .13, .56), (.30, .08, .50))


def R(a, x=0, y=1, z=0):
    return "r", a, x, y, z


def T(x, y=0.0, z=0.0):
    return "t", x, y, z


def S(k):
    return "s", k


def dense(p, k: int = 4) -> np.ndarray:
    """More points along an outline."""
    p = np.asarray(p, float)
    q = np.roll(p, -1, 0)
    return (p[:, None] + (q - p)[:, None] * (np.arange(k) / k)[None, :, None]).reshape(-1, 2)


# ================================================================ parts
def gear(teeth: int, r: float, d: float, spokes: int = 5) -> np.ndarray:
    """A machined gear: curved teeth, rounded edges, a toothed rim on cast spokes, a hub with six screws and a shaft."""
    out = []
    for i in range(teeth):
        for u in np.linspace(0, 1, 16, endpoint=False):       # a tooth with rounded flanks
            f = .5 - .5 * math.cos(u * TAU)
            h = min(1.0, max(0.0, (f - .22) / .50))
            h = h * h * (3 - 2 * h)
            a = (i + u) / teeth * TAU
            out.append((math.cos(a) * r * (.855 + .145 * h), math.sin(a) * r * (.855 + .145 * h)))
    out = np.array(out)
    a = np.arctan2(out[:, 1], out[:, 0])
    rim = slab(out, d, .022, np.stack([np.cos(a), np.sin(a)], 1) * r * .69, soft=50)
    step = slab(B.circle(r * .775, 120), d * 1.10, .012, B.circle(r * .715, 120))
    hub = slab(B.circle(r * .27, 72), d * 1.18, .025, B.circle(r * .13, 72))
    spoke = np.array([(r * .20, -r * .085), (r * .72, -r * .055), (r * .72, r * .055), (r * .20, r * .085)])
    sp = around(slab(dense(spoke, 6), d * .52, .03), spokes)
    screws = around(move(B.bolt_head(r * .045, .03), r * .20, 0, d * .60), 6)
    return join(paint(rim, None, B.TURNED_Z), paint(step, None, B.POLISHED), paint(sp, None, B.CAST), paint(hub, None, B.TURNED_Z), paint(screws, STEEL, B.POLISHED),
                paint(move(disc(r * .13, d * 1.34, 0, .02, 48), rx=math.pi / 2), STEEL, B.TURNED_Y))


def dial() -> np.ndarray:
    """A chronometer: knurled case, enamel dial, sixty marks, raised hour batons and a small seconds dial. Faces y."""
    case = lathe([(1.12, .13), (1.20, .15), (1.30, .10), (1.34, .02), (1.34, -.08), (1.26, -.15), (0, -.16)], 160, .022) * B._flip
    knurl = around(rbox(.030, .085, .020, .008, (0, -.03, 1.342), 2), 150, "y")
    face = paint(disc(1.13, .05, 0, .004, 120), (.030, .035, .050), B.LACQUER)
    rim = paint(lathe([(1.02, .026), (1.02, .040), (1.12, .062), (1.13, .026)], 160, .006) * B._flip, (.10, .11, .13), B.TURNED_Y)
    marks = around(paint(rbox(.010, .012, .055, .003, (0, .030, .955), 2), IVORY, B.PLASTIC), 60, "y")
    batons = around(join(paint(rbox(.050, .040, .20, .014, (0, .040, .845)), GOLD, B.POLISHED), paint(rbox(.018, .012, .14, .004, (0, .060, .845), 2), IVORY, B.PLASTIC)), 12, "y")
    sub = join(paint(disc(.27, .012, 0, .003, 60), (.10, .11, .13), B.TURNED_Y), paint(lathe([(.265, 0), (.265, .02), (.295, .02), (.295, 0)], 80, .006) * B._flip, GOLD, B.POLISHED),
               around(paint(rbox(.007, .008, .035, .002, (0, .008, .225), 2), IVORY, B.PLASTIC), 20, "y"))
    crown = move(join(disc(.11, .16, 0, .02, 48), around(rbox(.014, .13, .012, .004, (0, 0, .11), 2), 28, "y")), 1.45, -.04, 0, rz=math.pi / 2)
    return join(paint(case, None, B.POLISHED), paint(knurl, None, B.POLISHED), move(face, y=0), rim, marks, batons, move(sub, 0, .028, .46), paint(crown, None, B.POLISHED))


def hand(length: float, w: float) -> np.ndarray:
    """A faceted hand, lying flat, pointing to z."""
    o = [(-w * .5, -.16), (w * .5, -.16), (w * .38, 0), (w * .62, length * .62), (0, length), (-w * .62, length * .62), (-w * .38, 0)]
    m = move(slab(dense([(x, -y) for x, y in reversed(o)], 5), .026, .011), rx=-math.pi / 2)
    lume = move(slab(dense([(x * .42, -(y * .58 + length * .30)) for x, y in reversed(o)], 4), .006, .002), 0, .014, 0, rx=-math.pi / 2)
    m[:, 2] *= 1
    return join(m, paint(lume, IVORY, B.PLASTIC))


def frame() -> np.ndarray:
    """A picture frame with a stepped moulding, film holes along its top and bottom."""
    def ring(w, h, t, d, b):
        return slab(rrect(w, h, .055, 6), d, b, rrect(w - 2 * t, h - 2 * t, .03, 6))
    hole = paint(rbox(.050, .034, .012, .010, (0, 0, 0), 2), DARK, B.PLASTIC)
    n = 15
    return join(paint(ring(1.52, 1.03, .125, .085, .020), None, B.BRUSHED), paint(ring(1.52, 1.03, .022, .115, .010), None, B.POLISHED),
                paint(ring(1.316, .826, .022, .115, .010), None, B.POLISHED),
                *[move(hole, (i - (n - 1) / 2) * .092, s * .451, z) for i in range(n) for s in (-1, 1) for z in (.041, -.041)])


def crate() -> np.ndarray:
    """A wooden shipping crate: planks with gaps, brass corners and screws, rope handles."""
    rnd = np.random.RandomState(3)
    out = []

    def plank(w, h, d, **k):
        c = .40 + rnd.uniform(-.05, .05)
        return move(paint(rbox(w, h, d, .012), (c, c * .55, c * .27), B.WOOD), **k)
    for i in range(4):
        y = -.55 + i * .222
        out += [plank(1.70, .205, .06, y=y, z=s * .57) for s in (-1, 1)] + [plank(1.08, .205, .06, y=y, x=s * .82, ry=math.pi / 2) for s in (-1, 1)]
    out += [plank(1.68, .235, .05, y=-.66, z=(i - 2) * .235, rx=math.pi / 2) for i in range(5)]
    for sx in (-1, 1):
        for sz in (-1, 1):
            c = join(rbox(.035, .97, .17, .012, (sx * .868, -.215, sz * .525)), rbox(.17, .97, .035, .012, (sx * .795, -.215, sz * .615)))
            out.append(paint(c, GOLD, B.BRUSHED))
            for y in (-.60, -.21, .18):
                out += [paint(move(B.bolt_head(.030, .022), sx * .795, y, sz * .636, ry=0 if sz > 0 else math.pi), STEEL, B.POLISHED),
                        paint(move(B.bolt_head(.030, .022), sx * .890, y, sz * .525, ry=sx * math.pi / 2), STEEL, B.POLISHED)]
    u = np.linspace(-1, 1, 30)
    for s in (-1, 1):
        rope = np.stack([np.full(30, s * .87) + s * .13 * (1 - u ** 2), -.10 - .16 * (1 - u ** 2), u * .22], -1)
        out.append(paint(G.tube(rope, .024, 10), (.50, .36, .18), B.LEATHER))
        out += [paint(G.sphere(.036, 16, 12, (s * .87, -.10, z)), GOLD, B.POLISHED) for z in (-.22, .22)]
    return join(*out)


def lid() -> np.ndarray:
    """Half of the crate's lid, hinged at z = 0."""
    out = [paint(rbox(1.76, .05, .185, .012, (0, 0, .10 + i * .200)), (.40 - .03 * i, .22 - .012 * i, .11), B.WOOD) for i in range(3)]
    for x in (-.62, .62):
        out += [paint(rbox(.10, .022, .60, .008, (x, .034, .30)), GOLD, B.BRUSHED), paint(move(disc(.032, .16, 0, .008, 24), x, .012, 0, rz=math.pi / 2), GOLD, B.POLISHED)]
        out += [paint(move(B.bolt_head(.026, .018), x, .050, z, rx=-math.pi / 2), STEEL, B.POLISHED) for z in (.12, .30, .48)]
    return join(*out)


def parcel() -> np.ndarray:
    """A small case with a metal band."""
    return join(paint(rbox(.36, .36, .36, .045), None, B.LACQUER), paint(rbox(.372, .060, .372, .020), GOLD, B.POLISHED), paint(rbox(.10, .09, .05, .016, (0, 0, .18)), SILVER, B.BRUSHED))


def drive() -> np.ndarray:
    """A hard drive's body, open: cast tray, polished rim, screws, magnet and a ribbon of gold contacts."""
    out = [paint(rbox(3.0, .16, 2.46, .06, (.16, -.62, 0)), STEEL, B.CAST),
           paint(move(slab(rrect(3.0, 2.46, .14), .16, .02, rrect(2.80, 2.26, .10)), .16, -.50, 0, rx=math.pi / 2), STEEL, B.BRUSHED)]
    for x in (-1.24, .16, 1.56):
        out += [paint(move(B.bolt_head(.055, .04), x, -.41, z, rx=-math.pi / 2), SILVER, B.POLISHED) for z in (-1.15, 1.15)]
    out += [paint(rbox(.52, .24, .60, .05, (1.32, -.42, .62)), (.60, .62, .66), B.BRUSHED), paint(rbox(.30, .02, .34, .008, (1.32, -.29, .62)), DARK, B.PLASTIC),
            paint(rbox(.40, .10, .50, .02, (1.34, -.47, -.72)), (.02, .13, .08), B.LACQUER)]
    out += [paint(rbox(.30, .008, .022, .003, (1.34, -.417, -.90 + i * .040), 2), GOLD, B.POLISHED) for i in range(10)]
    return join(*out)


def spindle() -> np.ndarray:
    return join(paint(disc(.30, 1.24, 0, .02, 80), SILVER, B.TURNED_Y), paint(move(disc(.34, .06, 0, .015, 80), y=.62), SILVER, B.TURNED_Y),
                move(around(paint(move(B.bolt_head(.042, .025), .22, .655, 0, rx=-math.pi / 2), STEEL, B.POLISHED), 6, "y"), 0), paint(move(disc(.09, .02, 0, .005, 40), y=.655), DARK, B.PLASTIC))


def arm() -> np.ndarray:
    """The reading arm: a tapered, pierced beam with a head at its tip, on a pivot at the origin; it reaches to −x."""
    o = np.array([(-1.02, -.035), (-.20, -.15), (.18, -.17), (.24, 0), (.18, .17), (-.20, .15), (-1.02, .035)])
    beam = move(slab(dense(o, 8), .055, .014), rx=math.pi / 2)
    out = [paint(beam, None, B.BRUSHED), paint(disc(.15, .20, 0, .02, 60), SILVER, B.TURNED_Y), paint(move(B.bolt_head(.07, .03), y=.11, rx=-math.pi / 2), STEEL, B.POLISHED),
           paint(rbox(.09, .030, .075, .008, (-1.04, -.038, 0)), DARK, B.PLASTIC), paint(rbox(.03, .010, .03, .003, (-1.05, -.058, 0), 2), GOLD, B.POLISHED)]
    out += [paint(move(disc(r, .062, 0, .004, 32), x), DARK, B.PLASTIC) for x, r in ((-.36, .062), (-.55, .046), (-.71, .034))]
    out.append(paint(G.tube([(.05, .04, .10), (-.30, .045, .085), (-.62, .045, .05), (-.98, .02, .02)], .008, 8), COPPER, B.POLISHED))
    return join(*out)


def books() -> np.ndarray:
    """Seven bound books: leather covers round paper, rounded spines with raised bands and gold lines."""
    x, out = -1.05, []
    leather = ((.03, .20, .12), (.26, .05, .04), (.02, .15, .10), (.36, .22, .09), (.03, .11, .20), (.05, .26, .16), (.20, .07, .06))
    for i, (w, h, d) in enumerate(((.26, 1.25, .82), (.20, 1.05, .76), (.32, 1.38, .86), (.18, 1.12, .72), (.28, 1.22, .82), (.22, .98, .74), (.30, 1.30, .84))):
        t, y, cx, c = .022, h / 2 - .72, x + w / 2, leather[i]
        out.append(paint(rbox(w - 2 * t, h - .05, d - .07, .006, (cx, y, -.01), 2), (.86, .79, .64), B.PAPER))
        out += [paint(rbox(t, h, d, .009, (cx + s * (w / 2 - t / 2), y, 0)), c, B.LEATHER) for s in (-1, 1)]
        a = np.linspace(0, math.pi, 25)                         # the spine: a half round, seen from the front
        o = np.concatenate([np.stack([np.cos(a) * w / 2, np.sin(a) * .075], 1), np.stack([-np.cos(a) * (w / 2 - t), np.sin(a) * (.075 - t)], 1)])
        spine = np.column_stack([o[:25], np.zeros(25)])
        ny = np.stack([np.cos(a) * .075, np.sin(a) * w / 2], 1)
        ny /= np.linalg.norm(ny, axis=1, keepdims=True)
        p = np.stack([np.stack([spine[:, 0] + cx, np.full(25, yy), spine[:, 1] + d / 2], -1) for yy in (y - h / 2, y + h / 2)], 1)
        out.append(paint(B.grid(p, np.repeat(np.stack([ny[:, 0], np.zeros(25), ny[:, 1]], -1)[:, None], 2, 1)), c, B.LEATHER))
        cap = np.array([[(cx, yy, d / 2), (*(np.array((spine[k, 0] + cx,))), yy, spine[k, 1] + d / 2), (*(np.array((spine[k + 1, 0] + cx,))), yy, spine[k + 1, 1] + d / 2)]
                        for yy in (y + h / 2 - .004, y - h / 2 + .004) for k in range(24)])
        m = G.flat(cap)
        m[:, 3:] = (0, 1, 0)
        out.append(paint(m, c, B.LEATHER))
        for f, r, gold in ((.30, .017, 0), (.18, .017, 0), (-.20, .017, 0), (-.32, .017, 0), (.44, .006, 1), (.41, .006, 1), (.255, .005, 1), (.02, .005, 1), (-.42, .006, 1), (-.45, .006, 1)):
            q = np.stack([spine[:, 0] * 1.01 + cx, np.full(25, y + f * h), spine[:, 1] * 1.02 + d / 2 + .001], -1)
            out.append(paint(G.tube(q, r, 8), GOLD if gold else c, B.POLISHED if gold else B.LEATHER))
        plate = np.stack([spine[5:20, 0] + cx, np.full(15, y + .10 * h), spine[5:20, 1] * 1.03 + d / 2 + .003], -1)
        p = np.stack([plate - (0, .055, 0), plate + (0, .055, 0)], 1)
        out.append(paint(B.grid(p, np.repeat(np.stack([ny[5:20, 0], np.zeros(15), ny[5:20, 1]], -1)[:, None], 2, 1)), (.72, .50, .22), B.POLISHED))
        x += w + .016
    return join(*out)


def plinth() -> np.ndarray:
    """A turned base: dark wood between two gold rings."""
    return join(paint(lathe([(0, .07), (1.20, .07), (1.24, .03), (1.24, -.03), (1.20, -.07), (0, -.07)], 140, .02) * B._flip, (.22, .11, .055), B.LACQUER),
                paint(lathe([(1.16, .065), (1.16, .092), (1.205, .092), (1.205, .055)], 140, .008) * B._flip, GOLD, B.POLISHED),
                paint(lathe([(1.20, -.045), (1.30, -.050), (1.32, -.075), (1.30, -.10), (0, -.10)], 140, .012) * B._flip, GOLD, B.TURNED_Y))


NODES = [(-1.08, .48, (.70, .30, .05)), (-1.08, -.48, (.05, .32, .40)), (0, .05, (.06, .40, .22)), (1.08, .56, (.34, .12, .60)), (1.08, -.48, (.62, .10, .10))]


def graph() -> np.ndarray:
    """Five nodes: dark bodies with a coloured title bar, sliders, sockets, and woven cables between them."""
    out = []
    for i, (x, y, c) in enumerate(NODES):
        out += [paint(rbox(.60, .46, .16, .045, (x, y, 0)), (.055, .057, .062), B.PLASTIC), paint(rbox(.585, .125, .172, .040, (x, y + .165, 0)), c, B.LACQUER),
                paint(slab(rrect(.625, .485, .06, 6), .10, .010, rrect(.585, .445, .045, 6)) + np.array([x, y, 0, 0, 0, 0], np.float32), GOLD, B.POLISHED)]
        for k in range(3):
            u = .30 + .5 * abs(math.sin(i * 2.3 + k * 1.7))
            yy = y + .045 - k * .085
            out += [paint(rbox(.36, .040, .02, .016, (x, yy, .080), 2), (.018, .018, .020), B.PLASTIC), paint(rbox(.36 * u, .040, .026, .016, (x - .18 * (1 - u), yy, .082), 2), c, B.LACQUER)]
    for a, b in ((0, 2), (1, 2), (2, 3), (2, 4)):
        p, q = np.array(NODES[a][:2]) + (.30, -.02), np.array(NODES[b][:2]) - (.30, .02)
        u = np.linspace(0, 1, 40)
        s = u * u * (3 - 2 * u)
        out.append(paint(G.tube(np.stack([p[0] + (q[0] - p[0]) * u, p[1] + (q[1] - p[1]) * s, .10 * np.sin(u * math.pi)], -1), .030, 14), NODES[a][2], B.LEATHER))
        for e, d in ((p, 1), (q, -1)):
            out += [paint(move(disc(.058, .07, 0, .012, 32), e[0] + d * .02, e[1], 0, rz=math.pi / 2), GOLD, B.TURNED_Y), paint(G.sphere(.050, 24, 16, (*e, 0)), GOLD, B.POLISHED)]
    return join(*out)


def shot() -> np.ndarray:
    """A saved version: a picture in a slim metal frame, with a paper back and a tab."""
    return join(paint(slab(rrect(1.36, .98, .07), .075, .018, rrect(1.24, .86, .04)), None, B.BRUSHED), paint(rbox(1.26, .88, .035, .010), None, B.SCREEN),
                paint(rbox(.26, .10, .05, .018, (.40, .51, 0)), None, B.POLISHED), paint(rbox(1.22, .84, .012, .004, (0, 0, -.022), 2), (.62, .54, .42), B.PAPER))


NET = [(math.cos(i * 2.39996) * math.sqrt(1 - (1 - 2 * (i + .5) / 26) ** 2), 1 - 2 * (i + .5) / 26,
        math.sin(i * 2.39996) * math.sqrt(1 - (1 - 2 * (i + .5) / 26) ** 2)) for i in range(26)]


def net() -> np.ndarray:
    """A mind as a network: lacquered cells in gold collars, joined by steel threads."""
    p = np.array(NET)
    d = np.linalg.norm(p[:, None] - p[None], axis=-1)
    out = []
    for i, q in enumerate(p):
        r = .060 + .035 * ((i * 7) % 5) / 4
        out.append(paint(G.sphere(r, 30, 20, tuple(q)), VIOLET if i % 3 else (.86, .82, .92), B.LACQUER))
        yaw, pitch = math.atan2(q[0], q[2]), math.acos(max(-1, min(1, q[1])))
        out.append(paint(move(G.torus(r * 1.02, .011, 0, 40, 10), *q, rx=pitch, ry=yaw), GOLD, B.POLISHED))
        for j in np.argsort(d[i])[1:4]:
            if i < j or i not in np.argsort(d[j])[1:4]:
                out.append(paint(G.tube([q, (q + p[j]) / 2 * 1.03, p[j]], .013, 10), STEEL, B.POLISHED))
    return join(*out)


def bolt() -> np.ndarray:
    """A lightning bolt: a bevelled gold body with a lacquered inlay on both sides."""
    def piece(k, d, b):
        up = np.array([(.40, 1.0), (.10, 1.0), (-.52, -.10), (-.08, -.10), (.06, .22)]) * k
        lo = np.array([(-.08, -.10), (-.22, -1.0), (.52, .22), (.06, .22)]) * k
        return join(slab(dense(up, 3), d, b), slab(dense(lo, 3), d, b))
    whole = np.array([(.40, 1.0), (.10, 1.0), (-.52, -.10), (-.08, -.10), (-.22, -1.0), (.52, .22), (.06, .22)])
    c = np.array([0, .06])
    out = [paint(piece(1.0, .26, .045), None, B.BRUSHED)]
    for s in (-1, 1):
        q = (whole - c) * .66 + c
        up, lo = q[[0, 1, 2, 3, 6]], q[[3, 4, 5, 6]]
        out.append(move(paint(join(slab(dense(up, 3), .03, .008), slab(dense(lo, 3), .03, .008)), (.92, .60, .20), B.POLISHED), z=s * .132))
    return join(*out)


def orbit(r: float) -> np.ndarray:
    """An engraved measuring ring."""
    ring = lathe([(r - .045, 0), (r - .045, .05), (r + .015, .05), (r + .015, -.05), (r - .045, -.05), (r - .045, 0)], 200, .014)
    ring[:, 3:] *= -1
    marks = join(*[move(paint(rbox(.008, .036 if i % 5 else .066, .008, .002, (0, 0, r + .014), 2), DARK, B.PLASTIC), ry=i / 100 * TAU) for i in range(100)])
    return join(paint(ring, None, B.TURNED_Y), marks)


def chip() -> np.ndarray:
    """A paint swatch: a lacquered card with a white label, printed lines and a brass eyelet."""
    out = [paint(slab(rrect(.46, 1.62, .06), .030, .008) + np.array([0, .80, 0, 0, 0, 0], np.float32), None, B.LACQUER),
           paint(rbox(.462, .34, .034, .010, (0, 1.40, 0), 2), (.90, .88, .83), B.PLASTIC)]
    out += [paint(rbox(w, .018, .037, .003, (-.17 + w / 2, y, 0), 2), DARK, B.PLASTIC) for w, y in ((.24, 1.46), (.16, 1.41), (.20, 1.36))]
    return join(*out)


def rivet() -> np.ndarray:
    return join(paint(disc(.075, .50, 0, .01, 40), GOLD, B.TURNED_Y), *[paint(move(disc(.13, .035, 0, .014, 48), y=s * .245), GOLD, B.TURNED_Y) for s in (-1, 1)],
                *[paint(G.sphere(.072, 32, 20, (0, s * .245, 0)), GOLD, B.POLISHED) for s in (-1, 1)])


def cup() -> np.ndarray:
    """A gold cup holding a drop of paint."""
    return paint(lathe([(.14, .02), (.225, .01), (.245, .03), (.26, .0), (.20, -.12), (.10, -.17), (0, -.17)], 64, .008) * B._flip, GOLD, B.POLISHED)


def bar() -> np.ndarray:
    """A bar of a chart with a polished cap line; one unit high, standing on y = 0."""
    return join(paint(rbox(.31, .97, .31, .030, (0, .485, 0)), None, B.BRUSHED), paint(rbox(.325, .045, .325, .016, (0, .90, 0)), None, B.POLISHED),
                paint(rbox(.325, .030, .325, .012, (0, .05, 0)), None, B.POLISHED))


def stand() -> np.ndarray:
    out = [paint(rbox(2.45, .10, .86, .03), (.20, .10, .05), B.WOOD), paint(rbox(2.52, .035, .93, .014, (0, -.055, 0)), GOLD, B.BRUSHED)]
    out += [paint(rbox(2.30, .006, .008, .002, (0, .052, -.36 + i * .12), 2), GOLD, B.POLISHED) for i in range(7)]
    return join(*out)


def bulb(k: float = 1.0) -> np.ndarray:
    """The hourglass's glass."""
    y = np.linspace(-1, 1, 61)
    r = .055 + .56 * np.sin(np.clip(np.abs(y), 0, 1) * math.pi * .5) ** 1.25
    r = np.where(np.abs(y) > .80, r * (1 - .35 * ((np.abs(y) - .80) / .20) ** 2), r)
    m = lathe(list(zip(r * k, -y * .90)), 90, 0, 60)
    m[:, 3:] *= -1
    return m


def cap() -> np.ndarray:
    return join(paint(lathe([(0, .07), (.62, .07), (.70, .03), (.74, -.01), (.72, -.05), (.60, -.07), (0, -.07)], 110, .02) * B._flip, (.24, .12, .06), B.LACQUER),
                paint(lathe([(.64, .055), (.72, .035), (.752, -.005), (.735, -.045)], 110, .004) * B._flip, GOLD, B.POLISHED),
                paint(lathe([(.42, -.066), (.42, -.10), (.50, -.10), (.50, -.066)], 90, .010) * B._flip, GOLD, B.TURNED_Y))


def post() -> np.ndarray:
    """A turned column."""
    y = np.linspace(-.90, .90, 150)
    a = np.abs(y)                                             # slender, a collar in the middle, a foot at each end
    r = .026 + .010 * np.exp(-(y / .30) ** 2) + .014 * np.exp(-(y / .035) ** 4) + .022 * np.clip((a - .80) / .05, 0, 1) ** 2
    m = lathe(list(zip(r, -y)), 32, 0, 70)
    m[:, 3:] *= -1
    return paint(m, None, B.POLISHED)


def capsule() -> np.ndarray:
    """A lacquered ball with a gold seam and studs."""
    return join(paint(G.sphere(.40, 72, 48), None, B.LACQUER), paint(G.torus(.40, .016, 0, 96, 12), GOLD, B.POLISHED),
                around(paint(G.sphere(.022, 14, 10, (0, 0, .408)), GOLD, B.POLISHED), 12, "y"))


def die() -> np.ndarray:
    """The same thing in its other format: a machined block with inset faces."""
    out = [paint(rbox(.66, .66, .66, .07), None, B.BRUSHED)]
    for a in ({}, {"ry": math.pi / 2}, {"ry": math.pi}, {"ry": -math.pi / 2}, {"rx": math.pi / 2}, {"rx": -math.pi / 2}):
        out.append(move(join(paint(rbox(.44, .44, .02, .008, (0, 0, .333)), (.05, .04, .04), B.LACQUER),
                             paint(slab(rrect(.46, .46, .05), .03, .010, rrect(.42, .42, .035)) + np.array([0, 0, .335, 0, 0, 0], np.float32), GOLD, B.POLISHED),
                             *[paint(move(B.bolt_head(.026, .016), x * .265, y * .265, .336), GOLD, B.POLISHED) for x in (-1, 1) for y in (-1, 1)]), **a))
    return join(*out)


def portal() -> np.ndarray:
    """A thick machined ring lined with a strip of light."""
    ring = lathe([(.90, 0), (.90, .17), (1.06, .17), (1.06, -.17), (.90, -.17), (.90, 0)], 200, .030)
    ring[:, 3:] *= -1
    line = lathe([(.898, .05), (.890, .05), (.890, -.05), (.898, -.05)], 160)
    return join(paint(ring, None, B.TURNED_Y), paint(line, GOLD, B.GLOW), around(paint(move(B.bolt_head(.034, .022), 0, .11, 1.063), STEEL, B.POLISHED), 16, "y"),
                around(paint(move(B.bolt_head(.034, .022), 0, -.11, 1.063), STEEL, B.POLISHED), 16, "y"))


def globe() -> np.ndarray:
    """A porcelain sphere with inlaid gold lines."""
    out = [paint(G.sphere(.66, 96, 64), (.84, .81, .76), B.LACQUER)]
    out += [paint(move(G.torus(.660 * math.cos(a), .0085, .660 * math.sin(a), 120, 8)), GOLD, B.POLISHED) for a in (-.9, -.45, 0, .45, .9)]
    out += [paint(move(G.torus(.660, .0085, 0, 120, 8), rx=math.pi / 2, ry=i * math.pi / 5), GOLD, B.POLISHED) for i in range(5)]
    return join(*out)


def bezel() -> np.ndarray:
    ring = lathe([(1.29, 0), (1.29, .07), (1.37, .07), (1.37, -.07), (1.29, -.07), (1.29, 0)], 220, .018)
    ring[:, 3:] *= -1
    return join(paint(ring, None, B.TURNED_Y), around(paint(rbox(.010, .06, .010, .003, (0, 0, 1.37), 2), DARK, B.PLASTIC), 90, "y"))


PARTS = {
    "gem": lambda: B.move(G.gem(.013), k=1.75), "bezel": bezel, "ringb": lambda: G.beads(24, 1.40, .032), "gearA": lambda: gear(18, .98, .24, 6),
    "gearB": lambda: gear(11, .62, .24, 5), "gearC": lambda: gear(15, .82, .20, 5), "dial": dial, "dome": lambda: lathe([(0, .13), (.5, .118), (.9, .080), (1.12, .03)], 90) * B._flip,
    "hand1": lambda: hand(.92, .050), "hand2": lambda: hand(.62, .075), "knob": lambda: disc(.055, .10, 0, .015, 40), "frame": frame,
    "pane": lambda: rbox(1.30, .81, .03, .008), "scan": lambda: rbox(1.7, .03, .16, .014), "loop": portal, "ball": capsule, "cube": die, "tray": crate, "lid": lid, "bit": parcel,
    "drive": drive, "plate": lambda: join(paint(disc(1.15, .045, .24, .012, 160), None, B.MIRROR), paint(lathe([(.27, .024), (.27, .030), (.33, .030), (.33, .024)], 90) * B._flip, STEEL, B.TURNED_Y)),
    "spindle": spindle, "arm": arm, "books": books, "base": plinth, "graph": graph, "hub": lambda: G.sphere(.17, 40, 28), "slab": shot, "net": net, "core": lambda: G.sphere(.42, 64, 44),
    "bolt": bolt, "torus": lambda: orbit(1.22), "blade": chip, "pin": rivet, "drop": lambda: G.sphere(.205, 48, 32), "cup": cup,
    "wheel": lambda: join(paint(lathe([(.90, 0), (.90, .045), (1.06, .045), (1.06, -.045), (.90, -.045), (.90, 0)], 180, .015) * B._flip, None, B.TURNED_Y),
                          around(paint(rbox(.80, .035, .045, .012, (.52, 0, 0)), None, B.BRUSHED), 7, "y")),
    "glass": bulb, "cap": cap, "post": post,
    "sand": lambda: lathe([(0, .52), (.05, .50), (.16, .36), (.32, .20), (.46, .09), (.53, .02), (.50, 0), (0, 0)], 72, 0, 50) * B._flip, "grain": lambda: G.sphere(.018, 10, 8),
    "bar": bar, "stand": stand, "globe": globe,
}


# ================================================================ how each one moves
def analyse(t, b):
    y = math.sin(t * .9) * .85
    k = math.sqrt(max(.12, 1 - (y / 1.36) ** 2))
    return [("gem", [R(t * .3)], (.30, .62, .86), B.CRYSTAL, 0), ("bezel", [T(0, y), S(k)], GOLD, B.TURNED_Y, 0), ("ringb", [T(0, y), S(k)], PEARL, B.POLISHED, .35 + b * .6)]


def fix(t, b):
    a = t * .5
    return [("gearA", [T(-.50, .10), R(a, 0, 0, 1)], COPPER, B.CAST, 0), ("gearB", [T(.94, .50), R(-a * 18 / 11 + .17, 0, 0, 1)], GOLD, B.CAST, 0),
            ("gearC", [T(.68, -1.06), R(-a * 18 / 15 + .10, 0, 0, 1)], STEEL, B.CAST, 0)]


def forecast(t, b):
    f = [R(1.2, 1, 0, 0)]
    return [("dial", f, GOLD, B.POLISHED, 0), ("hand2", f + [T(0, .052), R(-t * .075 - 1)], SILVER, B.POLISHED, 0), ("hand1", f + [T(0, .082), R(-t * .9)], SILVER, B.POLISHED, 0),
            ("hand1", f + [T(0, .045, .46), S(.22), R(-t * 3)], GOLD, B.POLISHED, 0), ("knob", f + [T(0, .085)], GOLD, B.TURNED_Y, 0), ("dome", f + [T(0, .035)], PEARL, B.GLASS, 0)]


def check(t, b):
    out = []
    for i in range(4):
        z = (i - 1.5) * .62
        hit = max(0.0, 1 - abs(((t * .55) % 1.6) * 1.9 - .5 - i * .62) * 2.2)
        out += [("frame", [R(-.55), T(0, 0, z)], GOLD, B.BRUSHED, 0), ("pane", [R(-.55), T(0, 0, z)], ((.10, .34, .46), (.46, .20, .30), (.62, .26, .10), (.12, .36, .24))[i], B.SCREEN, hit * .22)]
    return out + [("scan", [R(-.55), T(0, -.60, (((t * .55) % 1.6) * 1.9 - .5) - .93)], PEARL, B.GLOW, 1)]


def convert(t, b):
    x = math.sin(t * .8) * 1.45
    ball = x < 0
    k = min(1.0, .35 + abs(x) * .9)
    return [("loop", [R(math.pi / 2, 0, 0, 1)], GOLD, B.TURNED_Y, 0),
            ("ball" if ball else "cube", [T(x), R(t * 1.2, .4, 1, .2), S(k)], VIOLET if ball else COPPER, B.LACQUER, max(0.0, .55 - abs(x) * 1.6))]


def pack(t, b):
    out = [("tray", [], BRONZE, B.WOOD, 0)]
    o = .5 + .5 * math.cos(t * .55)
    for z, s in ((.60, 1), (-.60, -1)):
        out.append(("lid", [T(0, .25, z), *([R(math.pi)] if s > 0 else []), R(-(.04 + 1.95 * o), 1, 0, 0)], BRONZE, B.WOOD, 0))
    for i, (x, z, c) in enumerate(((-.48, .16, (.03, .26, .42)), (.04, -.20, VIOLET), (.50, .12, JADE))):
        d = max(0.0, min(1.0, o * 1.9 - .35 - i * .22))
        out.append(("bit", [T(x, -.42 + d * (1.25 + i * .16), z), R(t * .8 * d + i)], c, B.LACQUER, 0))
    return out


def space(t, b):
    k = [S(.80)]
    out = [("drive", k, STEEL, B.CAST, 0), ("spindle", k + [T(-.12, 0), R(t * 1.4)], SILVER, B.TURNED_Y, 0)]
    out += [("plate", k + [T(-.12, (i - 1) * .34 + .06), R(t * 1.4)], (GOLD, SILVER, SILVER)[i], B.MIRROR, 0) for i in range(3)]
    sw = .30 + .20 * math.sin(t * 2.1) * (.6 + .4 * math.sin(t * .7))
    return out + [("arm", k + [T(1.28, y, .60), R(-sw)], (.86, .78, .66), B.BRUSHED, 0) for y in (.50, .16)]


def library(t, b):
    return [("books", [R(math.sin(t * .35) * .5 - .3)], JADE, B.LEATHER, 0), ("base", [T(0, -.80), S(1.02)], GOLD, B.TURNED_Y, 0)]


def nodes(t, b):
    out = [("graph", [R(math.sin(t * .4) * .35)], JADE, B.PLASTIC, 0)]
    for i, (a, c) in enumerate(((0, 2), (1, 2), (2, 3), (2, 4))):          # pulses of light running down the cables
        u = (t * .5 + (.5 if a == 2 else 0) + i * .13) % 1
        p, q = NODES[a], NODES[c]
        s = u * u * (3 - 2 * u)
        out.append(("hub", [R(math.sin(t * .4) * .35), T(p[0] + .30 + (q[0] - p[0] - .60) * u, p[1] - .02 + (q[1] - p[1]) * s, .10 * math.sin(u * math.pi)), S(.30)], GOLD, B.GLOW, 1))
    return out


def versions(t, b):
    out = []
    for i in range(5):
        u = (i + (t * .22) % 1) / 5
        n = (i - int(t * .22)) % 5
        out.append(("slab", [R(-1.0), T(0, (u - .5) * .30, (u - .5) * 2.3), S(.72 + .34 * u)], ((.16, .34, .50), (.60, .26, .12), (.20, .24, .52), (.62, .42, .14), (.12, .38, .30))[n], B.BRUSHED, 0))
    return out


def brain(t, b):
    return [("net", [R(t * .35), S(1.22)], VIOLET, B.LACQUER, 0), ("core", [S(1 + .05 * math.sin(t * 2.2))], GOLD, B.GLOW, 1)]


def doctor(t, b):
    y = math.sin(t * .9) * .5
    return [("globe", [R(t * .2)], PEARL, B.LACQUER, 0), ("torus", [T(0, y), S(math.sqrt(1 - (y / 1.3) ** 2) * .80)], GOLD, B.TURNED_Y, 0),
            ("torus", [R(math.pi / 2, 1, 0, 0), R(t * .3), S(.98)], STEEL, B.TURNED_Y, 0), ("torus", [R(math.pi / 2, 0, 0, 1), R(t * .2), S(1.12)], COPPER, B.TURNED_Y, 0)]


def optimise(t, b):
    return [("bolt", [R(math.sin(t * .6) * .5 - .25), S(1.15)], GOLD, B.BRUSHED, 0), ("torus", [R(1.15, 1, 0, 0), R(t * .8), S(1.05)], STEEL, B.TURNED_Y, 0),
            ("hub", [R(1.15, 1, 0, 0), R(t * .8), T(1.29), S(.50)], GOLD, B.GLOW, 1)]


def colour(t, b):
    w = .30 + .05 * math.sin(t * .7) + b * .08
    return [("blade", [T(0, -.85), R(-(i - 3) * w, 0, 0, 1), T(0, .0, (i - 3) * .052)], c, B.LACQUER, 0) for i, c in enumerate(FAN)] + \
           [("pin", [T(0, -.85), R(math.pi / 2, 1, 0, 0)], GOLD, B.TURNED_Y, 0)]


def palettes(t, b):
    f = [R(1.0, 1, 0, 0)]
    out = [("wheel", f + [R(-t * .35)], GOLD, B.TURNED_Y, 0), ("cup", f + [T(0, .10), S(1.35)], GOLD, B.POLISHED, 0), ("drop", f + [T(0, .16), S(1.35)], PEARL, B.LACQUER, 0)]
    for i, c in enumerate(FAN):
        a = i / 7 * TAU + t * .35
        s = f + [T(math.cos(a) * .98, .09, math.sin(a) * .98)]
        out += [("cup", s, GOLD, B.POLISHED, 0), ("drop", s + [T(0, .045 + .02 * math.sin(t * 1.5 + i))], c, B.LACQUER, 0)]
    return out


def insights(t, b):
    out = [("stand", [T(0, -.95)], BRONZE, B.WOOD, 0)]
    for i in range(5):
        h = .55 + .24 * i + .16 * math.sin(t * .9 + i * 1.1)
        out.append(("bar", [T((i - 2) * .44, -.90), ("v", h)], (STEEL, SILVER, GOLD, COPPER, GOLD)[i], B.BRUSHED, 0))
    return out


def activity(t, b):
    turn = (t % 27) / 27                                       # it runs for about three quarters of a minute, then turns over once
    u = max(0.0, min(1.0, (turn - .95) / .05))
    s = [R(math.pi * (u ** 2 * (3 - 2 * u) + int(t // 27)), 0, 0, 1)]
    k = min(1.0, turn / .93)
    up = int(t // 27) % 2 == 0
    sand = (.95, .80, .56)
    out = [("cap", s + [T(0, .97)], GOLD, B.POLISHED, 0), ("cap", s + [R(math.pi, 1, 0, 0), T(0, .97)], GOLD, B.POLISHED, 0)]
    out += [("post", s + [R(i * TAU / 3 + .5), T(.63)], GOLD, B.POLISHED, 0) for i in range(3)]
    hold = [R(0 if up else math.pi, 0, 0, 1)]
    out.append(("sand", s + hold + [T(0, -.86), S(max(.05, k) * .92)], sand, B.SAND, 0))
    left = max(.05, 1 - k)
    out.append(("sand", s + hold + [T(0, .07 + .50 * left), R(math.pi, 1, 0, 0), S(left * .92)], sand, B.SAND, 0))
    if turn < .93:
        fall = .82 - .42 * k                                   # a thin stream of single grains
        out += [("grain", s + hold + [T(.010 * math.sin(i * 9.1) * (u + .2), .07 - u * u * fall, .010 * math.cos(i * 5.3) * (u + .2)), S(.36)], sand, B.SAND, 0)
                for i in range(46) for u in [((t * 1.9 + i / 46) % 1)]]
    return out + [("glass", s, PEARL, B.GLASS, 0)]


def settings(t, b):
    return [("gearA", [R(t * .35, 0, 0, 1), S(1.2)], GOLD, B.CAST, 0), ("bezel", [R(.9, 1, 0, 0), R(t * .3), S(1.06)], STEEL, B.TURNED_Y, 0)]


SCENES = {"analyse": analyse, "render forecast": forecast, "fix": fix, "smart optimizer": optimise, "export check": check, "convert": convert,
          "pack & share": pack, "space saver": space, "library": library, "presets & nodes": nodes, "versions": versions, "ai analysis": brain,
          "scene doctor": doctor, "colour assistant": colour, "palettes": palettes, "insights": insights, "activity": activity,
          "settings": settings, "enhance": palettes, "dashboard": insights}
