"""The golden gyroscope, live: real 3D drawn by the graphics card into a picture that the page then paints.

It renders off screen (QOffscreenSurface + framebuffer), so the window itself stays a normal window and nothing else in
the app changes. If the graphics driver can't do it, Gyro.make() returns None and the page shows the ready-made pictures.
A driver that crashes is remembered: the next start doesn't try again.

Four small gold sculptures circle it, one for each kind of work: modelling (a faceted gem), editing (three clips and a
playhead), motion (two keyframes on a curve) and worlds (a mountain island)."""
from __future__ import annotations

import logging
import math

import numpy as np
from PySide6.QtCore import QPointF, QSize
from PySide6.QtGui import (QImage, QMatrix4x4, QOffscreenSurface, QOpenGLContext, QOpenGLFunctions, QSurfaceFormat, QVector3D,
                           QVector4D)

from . import pbr as B
from .pbr import DEPTH_FRAG, DEPTH_VERT, FRAG, VERT

TAU = 2 * math.pi
GOLD, BRONZE, PEARL = (.98, .60, .22), (.46, .25, .10), (1.0, .80, .54)

# ================================================================ shapes: (n, 6) positions and normals, plain triangles
def _grid(p: np.ndarray, n: np.ndarray) -> np.ndarray:
    """A surface given on a grid → triangles."""
    v = np.concatenate([p, n], -1).astype(np.float32)
    a, b, c, d = v[:-1, :-1], v[1:, :-1], v[1:, 1:], v[:-1, 1:]
    return np.stack([a, b, c, a, c, d], 2).reshape(-1, 6)


def sphere(r: float, u: int = 48, w: int = 32, at=(0, 0, 0)) -> np.ndarray:
    a, b = np.meshgrid(np.linspace(0, TAU, u + 1), np.linspace(0, math.pi, w + 1), indexing="ij")
    n = np.stack([np.cos(a) * np.sin(b), np.cos(b), np.sin(a) * np.sin(b)], -1)
    return _grid(n * r + np.array(at), n)


def torus(r: float, t: float, y: float = 0, u: int = 160, w: int = 12) -> np.ndarray:
    a, b = np.meshgrid(np.linspace(0, TAU, u + 1), np.linspace(0, TAU, w + 1), indexing="ij")
    n = np.stack([np.cos(a) * np.cos(b), np.sin(b), np.sin(a) * np.cos(b)], -1)
    c = np.stack([np.cos(a) * r, np.full_like(a, y), np.sin(a) * r], -1)
    return _grid(c + n * t, n)


def band(r: float, w: float, t: float, u: int = 180) -> np.ndarray:
    """A flat ring with rounded edges."""
    b = t * .34
    prof, nor = [], []
    for cx, cy, a0 in ((r - b, w - b, 0), (r - t + b, w - b, 90), (r - t + b, -w + b, 180), (r - b, -w + b, 270)):
        for k in range(6):
            a = math.radians(a0 + k * 18)
            prof.append((cx + math.cos(a) * b, cy + math.sin(a) * b))
            nor.append((math.cos(a), math.sin(a)))
    prof, nor = np.array(prof + prof[:1]), np.array(nor + nor[:1])
    a = np.linspace(0, TAU, u + 1)[:, None]
    p = np.stack([np.cos(a) * prof[:, 0], np.broadcast_to(prof[:, 1], (u + 1, len(prof))), np.sin(a) * prof[:, 0]], -1)
    n = np.stack([np.cos(a) * nor[:, 0], np.broadcast_to(nor[:, 1], (u + 1, len(prof))), np.sin(a) * nor[:, 0]], -1)
    return _grid(p, n)


def beads(n: int, r: float, s: float) -> np.ndarray:
    return np.concatenate([sphere(s, 14, 10, (math.cos(i / n * TAU) * r, 0, math.sin(i / n * TAU) * r)) for i in range(n)])


def flat(tris) -> np.ndarray:
    """Triangles with hard facets."""
    t = np.asarray(tris, np.float32).reshape(-1, 3, 3)
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-9
    return np.concatenate([t, np.repeat(n[:, None], 3, 1)], -1).reshape(-1, 6)


def tube(pts, r: float, w: int = 10) -> np.ndarray:
    p = np.asarray(pts, float)
    d = np.gradient(p, axis=0)
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    up = np.array([0, 0, 1.0]) if abs(d[:, 2]).max() < .9 else np.array([0, 1.0, 0])
    s = np.cross(d, up)
    s /= np.linalg.norm(s, axis=1, keepdims=True)
    q = np.cross(s, d)
    a = np.linspace(0, TAU, w + 1)
    n = s[:, None] * np.cos(a)[None, :, None] + q[:, None] * np.sin(a)[None, :, None]
    return _grid(p[:, None] + n * r, n)


def block(w, h, d, at=(0, 0, 0), b: float = .03) -> np.ndarray:
    """A box with chamfered edges."""
    x, y, z = w / 2, h / 2, d / 2
    out = []
    for ax in range(3):
        for s in (-1, 1):
            u, v = [(1, 2), (2, 0), (0, 1)][ax]
            dim = (x, y, z)
            ring = []
            for inset, off in ((b, 0), (0, b)):
                c = []
                for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                    q = [0.0] * 3
                    q[ax], q[u], q[v] = s * (dim[ax] - off), su * (dim[u] - inset), sv * (dim[v] - inset)
                    c.append(q)
                ring.append(c)
            a, e = ring
            out += [[a[0], a[1], a[2]], [a[0], a[2], a[3]]]
            for k in range(4):
                j = (k + 1) % 4
                out += [[a[k], e[k], e[j]], [a[k], e[j], a[j]]]
    m = flat(out)
    c = m[:, :3].copy()
    m[:, 3:] *= np.sign((m[:, 3:] * c).sum(1, keepdims=True) + 1e-9)
    m[:, :3] += np.array(at, np.float32)
    return m


def gem(rod: float = .013) -> np.ndarray:
    """A cut crystal in a fine steel cage with a ball at every joint, like a mesh being edited."""
    g = (1 + 5 ** .5) / 2
    v = np.array([(-1, g, 0), (1, g, 0), (-1, -g, 0), (1, -g, 0), (0, -1, g), (0, 1, g), (0, -1, -g), (0, 1, -g), (g, 0, -1), (g, 0, 1),
                  (-g, 0, -1), (-g, 0, 1)]) / math.sqrt(1 + g * g)
    f = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8), (3, 9, 4),
         (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    edges = sorted({tuple(sorted((t[i], t[(i + 1) % 3]))) for t in f for i in range(3)})
    cut = {(a, b): v[a] + (v[b] - v[a]) * .30 for a, b in [e for x in edges for e in (x, x[::-1])]}
    tris = []
    for a, b, c in f:                                          # every corner cut off: more, smaller facets, like a real stone
        q = [cut[a, b], cut[b, a], cut[b, c], cut[c, b], cut[c, a], cut[a, c]]
        tris += [[q[0], q[k], q[k + 1]] for k in range(1, 5)]
    for i in range(12):
        ns = [b for a, b in cut if a == i]
        ax = v[i]
        u = np.cross(ax, (0.3, 1, .2))
        u /= np.linalg.norm(u)
        w = np.cross(ax, u)
        ns.sort(key=lambda b: math.atan2(v[b] @ w, v[b] @ u))
        q = [cut[i, b] for b in ns]
        top = np.mean(q, 0)
        tris += [[q[k], q[(k + 1) % 5], top] for k in range(5)]
    parts = [B.paint(flat(np.array(tris) * .44), None, B.CRYSTAL)]
    for a, b in edges:
        parts.append(B.paint(tube([v[a] * .60, (v[a] + v[b]) * .30, v[b] * .60], rod, 10), (.72, .73, .76), B.POLISHED))
    parts += [B.paint(sphere(rod * 2.5, 18, 12, tuple(q * .60)), GOLD, B.POLISHED) for q in v]
    return B.join(*parts)


def clips() -> np.ndarray:
    """Three clips on a timeline, lacquered, with trimmed ends and a playhead of glowing pearl."""
    out = []
    for w, x, y, c in ((.78, -.14, .27, (.10, .34, .62)), (.52, .22, .03, (.72, .20, .14)), (.90, -.04, -.21, (.10, .46, .34))):
        out += [B.paint(B.rbox(w, .17, .22, .035, (x, y, 0)), c, B.LACQUER)]
        out += [B.paint(B.rbox(.035, .185, .235, .014, (x + s * (w / 2 - .045), y, 0)), GOLD, B.POLISHED) for s in (-1, 1)]
        n = int(w / .035)
        out += [B.paint(B.rbox(.012, .03 + .08 * abs(math.sin(i * 2.1) * math.sin(i * .7)), .01, .004, (x - w / 2 + .10 + i * .032, y, .112), 2), (.92, .90, .84),
                        B.PLASTIC) for i in range(n - 5)]
    return B.join(*out, B.paint(B.rbox(.030, .86, .30, .012, (.10, .04, 0)), GOLD, B.POLISHED), B.paint(B.rbox(.14, .11, .32, .03, (.10, .50, 0)), (.93, .90, .84), B.LACQUER))


def keys() -> np.ndarray:
    """Two keyframes on an eased curve with its handles."""
    d = B.slab(np.array([(.20, 0), (0, .20), (-.20, 0), (0, -.20)]), .13, .035)
    x = np.linspace(-1, 1, 60)
    s = np.stack([x * .42, np.tanh(x * 2.6) * .30, np.zeros_like(x)], -1)
    out = [B.paint(tube(s, .026, 16), (.80, .80, .82), B.BRUSHED)]
    for k in (-1, 1):
        out += [B.paint(B.move(d, .46 * k, .30 * k), None, B.LACQUER), B.paint(B.move(d, .46 * k, .30 * k, .02, k=.55), GOLD, B.POLISHED),
                B.paint(tube([(.46 * k, .30 * k, 0), (.30 * k, .30 * k, 0), (.10 * k, .30 * k, 0)], .010, 10), GOLD, B.POLISHED),
                B.paint(sphere(.036, 20, 14, (.10 * k, .30 * k, 0)), GOLD, B.POLISHED)]
    return B.join(*out, B.paint(sphere(.055, 28, 18), (.95, .92, .86), B.LACQUER))


def island() -> np.ndarray:
    """A floating mountain, grown from noise: ridges and snow above, hanging rock below, a still lake and tiny trees."""
    rnd = np.random.RandomState(4)
    n, m = 132, 46
    a, k = np.meshgrid(np.linspace(0, TAU, n + 1), np.linspace(0, 1, m + 1), indexing="ij")
    waves = [(rnd.randint(2, 11), rnd.uniform(0, TAU), rnd.uniform(3, 13), rnd.uniform(0, TAU), rnd.uniform(.4, 1)) for _ in range(16)]

    def rough(a, k):
        return sum(w / f * (1 - 2 * np.abs(np.sin(f * a / 2 * 1.0 + p + np.sin(k * g + q)))) for f, p, g, q, w in waves) / 1.6
    edge = .54 * (1 + .07 * np.sin(3 * a + 1) + .05 * np.sin(5 * a + 2) + .02 * np.sin(11 * a))
    x, z = np.cos(a) * edge * k, np.sin(a) * edge * k
    hill = sum(h * np.exp(-((x - px) ** 2 + (z - pz) ** 2) / (2 * w * w)) for px, pz, h, w in ((-.12, -.06, .78, .13), (.20, .02, .44, .10), (-.02, .24, .16, .09)))
    top = -.10 + hill * (1 + .34 * rough(a * 1.0, k * 3)) + .012 * rough(a * 2, k * 5) * (1 - k ** 6)
    low = -.12 - (1 - k ** 2.2) * (.50 + .30 * rough(a, k * 2)) * (.7 + .3 * np.cos(a * 2))

    def surface(y, up):
        p = np.stack([x, y, z], -1)
        q = np.cross(np.gradient(p, axis=1), np.gradient(p, axis=0))
        q[:, 0] = (0, 1, 0)
        q /= np.linalg.norm(q, axis=-1, keepdims=True) + 1e-9
        q[(q[..., 1] < 0) == up] *= -1
        q[-1] = q[0] = q[0] + q[-1]
        q /= np.linalg.norm(q, axis=-1, keepdims=True) + 1e-9
        return _grid(p, q)
    out = [B.paint(surface(top, True), (.30, .34, .22), B.STONE), B.paint(surface(low, False), (.34, .25, .19), B.STONE),
           B.paint(B.move(B.disc(.12, .02), .28, -.080, .26), (.05, .22, .28), B.LACQUER)]
    for _ in range(26):
        t, d = rnd.uniform(0, TAU), rnd.uniform(.30, .50)
        px, pz, h = math.cos(t) * d, math.sin(t) * d, rnd.uniform(.05, .10)
        if math.hypot(px - .28, pz - .26) < .15 or math.hypot(px - .2, pz - .02) < .17:
            continue
        cone = B.lathe([(h * .34, 0), (h * .20, h * .5), (h * .26, h * .45), (0, h * 1.3)], 10)
        out.append(B.paint(B.move(cone, px, -.09, pz), (.05, .20, .10), B.SAND))
    return B.join(*out)


_SHARED: list = []


def shared():
    """The one live 3D engine of the app (None where it can't run)."""
    if not _SHARED:
        _SHARED.append(Gyro.make())
    return _SHARED[0]


def forget():
    _SHARED[:] = [None]


METAL = [(.95, .46, .30), (.80, .80, .82), (.60, .45, .95), (.26, .70, .50)]      # copper, silver, violet, jade
ORBIT = [("Modelling", 2.62, .30, .3), ("Editing", 2.80, .30, 1.87), ("Motion", 2.62, .30, 3.44), ("Worlds", 2.80, .30, 5.01)]


class Gyro:
    """render(...) → the picture, and where the four sculptures are on it."""

    @staticmethod
    def make():
        from ..core.db import get_db
        try:
            db = get_db()
            if db.get_setting("gyro3d.trying", False):            # the last try never came back: the driver crashed
                return None
            db.set_setting("gyro3d.trying", True)
            try:
                g = Gyro()
                im, _ = g.render(QSize(64, 64), 0, 0, 0, 0)
                if im.isNull() or im.pixelColor(32, 32).alpha() < 200:
                    raise RuntimeError("nothing was drawn")
                g._measure()
                return g
            finally:
                db.set_setting("gyro3d.trying", False)
        except Exception as e:                                    # noqa: BLE001 — the pictures take over
            logging.info("live 3D isn't available (%s): using pictures", e)
            return None

    def __init__(self):
        from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram, QOpenGLVertexArrayObject
        f = QSurfaceFormat()
        f.setDepthBufferSize(24)
        f.setVersion(3, 0)
        self.surface = QOffscreenSurface()
        self.surface.setFormat(f)
        self.surface.create()
        self.ctx = QOpenGLContext()
        self.ctx.setFormat(f)
        if not self.ctx.create() or not self.ctx.makeCurrent(self.surface):
            raise RuntimeError("no OpenGL")
        try:
            self.gl = QOpenGLFunctions(self.ctx)
            self.gl.initializeOpenGLFunctions()
            import sys
            self.card = str(self.gl.glGetString(0x1F01) or "")    # GL_RENDERER
            self.soft = any(k in self.card.lower() for k in ("llvmpipe", "softpipe", "swiftshader", "gdi generic", "basic render"))
            logging.info("graphics: %s", self.card or "unknown")
            if self.soft and sys.platform == "win32":             # Windows' stand-in for a graphics card needs minutes for these materials
                raise RuntimeError("no graphics card")
            self.prog = QOpenGLShaderProgram()
            ok = (self.prog.addShaderFromSourceCode(QOpenGLShader.Vertex, VERT)
                  and self.prog.addShaderFromSourceCode(QOpenGLShader.Fragment, FRAG))
            self.prog.bindAttributeLocation("pos", 0)
            self.prog.bindAttributeLocation("nrm", 1)
            self.prog.bindAttributeLocation("col", 2)
            if not ok or not self.prog.link():
                raise RuntimeError(self.prog.log()[:200])
            self.loc = {k: self.prog.uniformLocation(k) for k in ("M", "VP", "SM", "eye", "heart", "tint", "mat", "room", "now", "shade", "seen")}
            self.deep = QOpenGLShaderProgram()                    # draws distances only: for shadows and contact shade
            self.deep.addShaderFromSourceCode(QOpenGLShader.Vertex, DEPTH_VERT)
            self.deep.addShaderFromSourceCode(QOpenGLShader.Fragment, DEPTH_FRAG)
            self.deep.bindAttributeLocation("pos", 0)
            if not self.deep.link():
                raise RuntimeError(self.deep.log()[:200])
            self.dloc = {k: self.deep.uniformLocation(k) for k in ("M", "VP", "ortho")}
            self.quality = 1                                      # 0: no shadows (slow PCs)
            self.shade = self.seen = None
            self.slow = False
            def ring(r, w, t):
                """A machined ring: rounded edges, a groove down the middle and fine marks, like an instrument."""
                body = B.lathe([(r - t, 0), (r - t, w), (r, w), (r, w * .34), (r - t * .22, w * .30), (r - t * .22, -w * .30), (r, -w * .34), (r, -w), (r - t, -w),
                                (r - t, 0)], 220, t * .22)
                body[:, 3:] *= -1
                tick = B.rbox(.012, .05, .010, .004, (0, 0, r - t * .20), 2)
                return B.join(body, B.paint(B.around(tick, 120, "y"), (.10, .06, .03), B.PLASTIC))
            parts = {"r0": ring(2.06, .105, .09), "b0": beads(36, 2.09, .040), "r1": ring(1.70, .125, .085),
                     "e1": np.concatenate([torus(1.665, .016, .125), torus(1.665, .016, -.125)]), "r2": ring(1.32, .135, .08),
                     "b2": beads(26, 1.35, .038), "core": sphere(.60, 72, 48), "cage": torus(.67, .021), "s0": gem(), "s1": clips(), "s2": keys(),
                     "s3": island()}
            parts = {k: B.full(v) for k, v in parts.items()}
            self.range, at = {}, 0
            for k, v in parts.items():
                self.range[k] = (at, len(v))
                at += len(v)
            data = np.concatenate(list(parts.values())).astype(np.float32).tobytes()
            self.vao = QOpenGLVertexArrayObject()
            self.vao.create()
            self.vao.bind()
            self.vbo = QOpenGLBuffer()
            self.vbo.create()
            self.vbo.bind()
            self.vbo.allocate(data, len(data))
            self.prog.bind()
            for i, n in ((0, 3), (1, 3), (2, 4)):
                self.prog.enableAttributeArray(i)
                self.prog.setAttributeBuffer(i, 0x1406, 12 * i, n, 40)     # GL_FLOAT
            self.vao.release()
            self.fbo = None
            self.extra: dict = {}
        finally:
            self.ctx.doneCurrent()

    def _measure(self):
        """Is there a real graphics card? Without one the processor draws everything: then objects are still pictures without
        shadows, drawn once, and the home page uses its ready-made ones."""
        import os
        import time
        soft = self.soft
        took = 1.0
        for _ in range(1 if soft else 4):                         # the first ones also set things up: the quickest counts
            t = time.perf_counter()
            self.render(QSize(320, 240), 0, 0, 0, 0)
            took = min(took, time.perf_counter() - t)
        self.slow = (soft or took > .08) and os.environ.get("PROJECTIQ_FULL_3D") != "1"
        if self.slow:
            self.quality = 0
        logging.info("live 3D on %s (%.0f ms)%s", self.card or "unknown", took * 1000, ": still pictures" if self.slow else "")

    def _begin(self, size: QSize):
        """Bind a cleared picture of this size. Call with the context current."""
        from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
        if self.fbo is None or self.fbo.size() != size:
            f = QOpenGLFramebufferObjectFormat()
            f.setAttachment(QOpenGLFramebufferObject.Depth)
            f.setSamples(4)
            self.fbo = QOpenGLFramebufferObject(size, f)
            if not self.fbo.isValid():
                raise RuntimeError("no framebuffer")
        self.fbo.bind()
        gl = self.gl
        gl.glViewport(0, 0, size.width(), size.height())
        gl.glEnable(0x0B71)                                       # GL_DEPTH_TEST
        gl.glDisable(0x0B44)                                      # GL_CULL_FACE
        gl.glDisable(0x0BE2)                                      # GL_BLEND
        gl.glClearColor(0, 0, 0, 0)
        gl.glClear(0x4000 | 0x0100)

    def _part(self, name: str, make):
        """A section object's shape, sent to the graphics card the first time it's needed."""
        from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLVertexArrayObject
        if name not in self.extra:
            data = B.full(make())
            vao, vbo = QOpenGLVertexArrayObject(), QOpenGLBuffer()
            vao.create()
            vao.bind()
            vbo.create()
            vbo.bind()
            raw = data.tobytes()
            vbo.allocate(raw, len(raw))
            for i, n in ((0, 3), (1, 3), (2, 4)):
                self.prog.enableAttributeArray(i)
                self.prog.setAttributeBuffer(i, 0x1406, 12 * i, n, 40)
            vao.release()
            self.extra[name] = (vao, vbo, len(data))
        return self.extra[name]

    def _target(self, name: str, size: QSize):
        """A picture of distances (one float per pixel)."""
        from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
        f = getattr(self, name)
        if f is None or f.size() != size:
            q = QOpenGLFramebufferObjectFormat()
            q.setAttachment(QOpenGLFramebufferObject.Depth)
            q.setInternalTextureFormat(0x822E)                    # GL_R32F
            f = QOpenGLFramebufferObject(size, q)
            if not f.isValid():
                raise RuntimeError("no float pictures")
            setattr(self, name, f)
        return f

    def _paint_scene(self, size: QSize, items, vp: QMatrix4x4, eye: QVector3D, heart: QVector3D, power: float, reach: float, room, now: float):
        """items: [(vertex array, first, count, matrix, tint, kind, glow)…]. Distances from the lamp and from the camera first,
        then the picture itself; see-through things last."""
        gl, p = self.gl, self.prog
        solid = [i for i in items if i[5] != B.GLASS]
        sm = QMatrix4x4()
        sm.ortho(-reach, reach, -reach, reach, .1, reach * 4)
        sm.lookAt(QVector3D(.500, .701, .509) * reach * 2, QVector3D(0, 0, 0), QVector3D(0, 1, 0))
        if self.quality:
            try:
                d = self.deep
                for name, sz, m, ortho in (("shade", QSize(1536, 1536), sm, 1.0), ("seen", size, vp, 0.0)):
                    f = self._target(name, sz)
                    f.bind()
                    gl.glViewport(0, 0, sz.width(), sz.height())
                    gl.glEnable(0x0B71)
                    gl.glDisable(0x0BE2)
                    gl.glDepthMask(True)
                    gl.glClearColor(0, 0, 0, 0)
                    gl.glClear(0x4000 | 0x0100)
                    d.bind()
                    d.setUniformValue(self.dloc["VP"], m)
                    d.setUniformValue1f(self.dloc["ortho"], ortho)
                    for vao, at, n, mm, *_ in solid:
                        vao.bind()
                        d.setUniformValue(self.dloc["M"], mm)
                        gl.glDrawArrays(4, at, n)
                        vao.release()
                    d.release()
                    f.release()
            except RuntimeError:
                self.quality = 0
        self._begin(size)
        p.bind()
        if self.quality:
            for i, f in enumerate((self.shade, self.seen)):
                gl.glActiveTexture(0x84C0 + i)
                gl.glBindTexture(0x0DE1, f.texture())
            gl.glActiveTexture(0x84C0)
        p.setUniformValue1i(self.loc["shade"], 0)
        p.setUniformValue1i(self.loc["seen"], 1)
        p.setUniformValue(self.loc["VP"], vp)
        p.setUniformValue(self.loc["SM"], sm)
        p.setUniformValue(self.loc["eye"], eye)
        p.setUniformValue(self.loc["heart"], heart)
        p.setUniformValue(self.loc["room"], QVector3D(*room))
        p.setUniformValue1f(self.loc["now"], float(now % 1000))

        def draw(group):
            for vao, at, n, m, tint, kind, glow in group:
                vao.bind()
                p.setUniformValue(self.loc["M"], m)
                p.setUniformValue(self.loc["tint"], QVector3D(*tint))
                p.setUniformValue(self.loc["mat"], QVector4D(kind, glow, power, self.quality))
                gl.glDrawArrays(4, at, n)
                vao.release()
        draw(solid)
        clear = [i for i in items if i[5] == B.GLASS]
        if clear:
            gl.glEnable(0x0BE2)
            gl.glBlendFunc(1, 0x0303)                             # over, premultiplied
            gl.glDepthMask(False)
            draw(clear)
            gl.glDepthMask(True)
            gl.glDisable(0x0BE2)
        p.release()
        im = self.fbo.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
        self.fbo.release()
        return im

    CAM = 8.6

    def relic(self, size: QSize, scene, parts, yaw: float, pitch: float, zoom: float = 1.0, ring: float | None = None, spin: float = 0.0,
              room=(1.0, .55, .25)) -> QImage:
        """A section's object (relics.py), in the colour of the section's light. ring: beads round it, lit up to this share (work in
        progress)."""
        from .relics import matrix
        if not self.ctx.makeCurrent(self.surface):
            raise RuntimeError("the graphics card went away")
        try:
            eye, vp = QVector3D(0, 0, self.CAM), QMatrix4x4()
            vp.perspective(29, size.width() / size.height(), .1, 40)
            vp.lookAt(eye, QVector3D(0, 0, 0), QVector3D(0, 1, 0))
            base = QMatrix4x4()
            base.rotate(math.degrees(pitch), 1, 0, 0)
            base.rotate(math.degrees(yaw), 0, 1, 0)
            plain = base * QMatrix4x4()
            base.scale(zoom)
            items = []
            for name, steps, tint, kind, glow in scene:
                vao, _b, n = self._part(name, parts[name])
                items.append((vao, 0, n, matrix(base, steps), tint, kind, glow))
            if ring is not None:
                vao, _b, k = self._part("bead", parts["bead"])
                n = 48
                for i in range(n):
                    lit = i / n < ring
                    head = abs(i / n - ring) < 1 / n
                    a = math.pi / 2 - i / n * TAU
                    m = plain * QMatrix4x4()
                    m.rotate(math.degrees(.25 * math.sin(spin * .8)), 1, 0, 0)
                    m.translate(math.cos(a) * 1.42, math.sin(a) * 1.42, 0)
                    m.scale(1.5 if head else 1.0 if lit else .55)
                    items.append((vao, 0, k, m, GOLD, B.POLISHED, 1.0 if head else .8 if lit else 0.0))
            return self._paint_scene(size, items, vp, eye, QVector3D(0, 0, 0), 0.0, 2.4 * max(1.0, zoom), room, spin)
        finally:
            self.ctx.doneCurrent()

    def close(self):
        if self.ctx is not None and self.ctx.makeCurrent(self.surface):
            self.fbo = self.shade = self.seen = None
            for a, b, _n in self.extra.values():
                b.destroy()
                a.destroy()
            self.extra = {}
            self.vbo.destroy()
            self.vao.destroy()
            self.prog.removeAllShaders()
            self.deep.removeAllShaders()
            self.ctx.doneCurrent()
        self.ctx = None

    def render(self, size: QSize, t: float, spin: float, mx: float, my: float, hot: int = -1, lift=(0, 0, 0, 0),
               extra=(0, 0, 0, 0)):
        """t: seconds; spin: turned by hand or scroll (radians); mx, my: the pointer, -1..1. The picture is square-ish; the
        gyroscope sits in its centre."""
        if not self.ctx.makeCurrent(self.surface):
            raise RuntimeError("the graphics card went away")
        try:
            eye = QVector3D(mx * .5, 1.0 - my * .45, 10.6)
            vp = QMatrix4x4()
            asp = size.width() / size.height()
            vp.perspective(26.5, asp, .1, 60)
            vp.lookAt(eye, QVector3D(0, 0, 0), QVector3D(0, 1, 0))
            items = []

            def draw(name, m, tint, kind, glow=0.0):
                items.append((self.vao, *self.range[name], m, tint, kind, glow))

            def turned(*steps):
                m = QMatrix4x4()
                m.rotate(math.degrees(my * .26 + .10), 1, 0, 0)
                m.rotate(math.degrees(spin + t * .16 + mx * .5), 0, 1, 0)
                for a, *ax in steps:
                    m.rotate(math.degrees(a), *ax)
                return m
            outer = turned((1.35, 1, 0, 0), (.18, 0, 0, 1), (t * .22 + spin * .5, 0, 1, 0))
            middle = turned((.35 + t * .30 + spin * .7, 1, 0, 0), (1.2, 0, 0, 1))
            inner = turned((.12, 1, 0, 0), (.1 - t * .26 - spin * .6, 0, 0, 1))
            draw("r0", outer, GOLD, B.TURNED_Y)
            draw("b0", outer, PEARL, B.POLISHED)
            draw("r1", middle, BRONZE, B.TURNED_Y)
            draw("e1", middle, GOLD, B.POLISHED)
            draw("r2", inner, GOLD, B.TURNED_Y)
            draw("b2", inner, PEARL, B.POLISHED)
            draw("core", turned(), GOLD, B.GLOW, 1.0)
            draw("cage", turned((1.1, 1, 0, 0), (t * .5, 0, 0, 1)), GOLD, B.POLISHED)
            spots = []
            for i, (_n, r, v, a0) in enumerate(ORBIT):
                a = a0 + t * v * .55 + spin * .8
                k = lift[i]
                at = QVector3D(math.cos(a) * r, -.10 + math.sin(a) * -.62 + math.sin(t * .9 + i) * .07, math.sin(a) * r * .95)
                m = QMatrix4x4()
                m.translate(at)
                m.rotate(math.degrees(extra[i]), 0, 1, 0)            # faster while its app is running
                m.rotate(math.degrees(t * .55 + i * 1.3) if i in (0, 3) else math.degrees(.55 * math.sin(t * .7 + i)), 0, 1, 0)
                m.rotate(10, 1, 0, 0)
                m.scale(.80 * (1 + .28 * k))
                draw(f"s{i}", m, METAL[i], B.POLISHED)
                q = vp.map(QVector4D(at.x(), at.y(), at.z(), 1))
                spots.append((QPointF((q.x() / q.w() + 1) / 2 * size.width(), (1 - q.y() / q.w()) / 2 * size.height()),
                              .5 * size.height() / (math.tan(math.radians(13.25)) * q.w()) * .52, at.z()))
            im = self._paint_scene(size, items, vp, eye, QVector3D(0, 0, 0), 3.0, 3.5, (1.0, .50, .20), t)
            return im, spots
        finally:
            self.ctx.doneCurrent()
