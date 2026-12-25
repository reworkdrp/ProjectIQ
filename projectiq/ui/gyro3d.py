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

TAU = 2 * math.pi
GOLD, BRONZE, PEARL = (.98, .60, .22), (.46, .25, .10), (1.0, .80, .54)

VERT = """#version 130
in vec3 pos; in vec3 nrm; uniform mat4 M, VP; out vec3 P, N;
void main(){ vec4 w = M * vec4(pos, 1.0); P = w.xyz; N = mat3(M) * nrm; gl_Position = VP * w; }"""
FRAG = """#version 130
in vec3 P, N; out vec4 o; uniform vec3 eye, heart, tint; uniform float cut; uniform vec4 mat;   // rough, glow, power of the heart's light, lift
float lobe(vec3 d, vec3 c, float size, float soft){ return smoothstep(cos(size + soft), cos(max(0.0, size - soft)), dot(d, normalize(c))); }
vec3 studio(vec3 d, float r){                                                  // what the gold reflects: a warm photo studio
  vec3 c = mix(vec3(.030, .016, .009), vec3(.17, .10, .055), smoothstep(-1.0, 1.0, d.y));
  c += vec3(1.0, .88, .68) * 2.9 * lobe(d, vec3(.55, .75, .50), .42, .10 + r * .5);
  c += vec3(1.0, .44, .17) * 1.7 * lobe(d, vec3(-.90, -.15, .25), .34, .10 + r * .6);
  c += vec3(1.0, .80, .55) * 1.2 * lobe(d, vec3(.10, -.35, -1.0), .50, .15 + r * .6);
  c += vec3(1.0, .70, .40) * .75 * exp(-pow((d.y - .12) / (.07 + r * .30), 2.0));
  return c; }
float grain(vec3 p){ p = floor(p * 26.0); return fract(sin(dot(p, vec3(12.9898, 78.233, 37.719))) * 43758.5453); }
void main(){
  if (cut > 0.0 && grain(P) < cut) discard;                                   // breaking up into, or forming from, particles
  vec3 n = normalize(N), v = normalize(eye - P); if (dot(n, v) < 0.0) n = -n;
  float r = mat.x, nv = max(dot(n, v), 0.0); vec3 R = reflect(-v, n);
  vec3 F = tint + (vec3(1.0) - tint) * pow(1.0 - nv, 5.0) * (1.0 - r * .6);
  vec3 h = heart - P; float d2 = dot(h, h); vec3 l = h / sqrt(d2);
  float near = mat.z / (1.0 + d2 * .9);
  vec3 c = F * studio(R, r);
  c += F * vec3(1.0, .74, .38) * near * (pow(max(dot(R, l), 0.0), mix(60.0, 6.0, r)) * 2.2 + max(dot(n, l), 0.0) * .26);
  c += tint * .10 * max(dot(n, normalize(vec3(.5, .8, .6))), 0.0) + tint * mat.w;
  if (mat.y > 0.0) c = mix(vec3(1.10, .52, .17), vec3(1.30, 1.02, .66), pow(nv, .7)) * mat.y;   // the heart glows
  c = clamp((c * (2.51 * c + .03)) / (c * (2.43 * c + .59) + .14), 0.0, 1.0);
  o = vec4(pow(c, vec3(1.0 / 2.2)), 1.0); }"""


PVERT = """#version 130
in vec3 pa; in vec3 pb; in vec3 ca; in vec3 cb; in float seed;
uniform mat4 VP; uniform float k, px; out vec3 C; out float A;
void main(){
  float d = clamp(k * 1.45 - seed * .45, 0.0, 1.0), e = d * d * (3.0 - 2.0 * d), arc = sin(e * 3.14159);
  vec3 p = mix(pa, pb, e);
  float a = seed * 6.2831 * 7.0 + e * 3.2, r = arc * (.35 + .95 * fract(seed * 57.31));
  p += vec3(cos(a) * r * 1.25, sin(a * 1.3) * r * .75 + arc * .25, sin(a) * r);
  vec4 q = VP * vec4(p, 1.0); gl_Position = q;
  gl_PointSize = px * (.55 + .75 * fract(seed * 91.7)) * (1.0 + arc * .55) / q.w;
  C = mix(ca, cb, e) * (1.0 + arc * .9); A = 1.0; }"""
PFRAG = """#version 130
in vec3 C; in float A; out vec4 o;
void main(){
  vec2 u = gl_PointCoord * 2.0 - 1.0; float r = dot(u, u); if (r > 1.0) discard;
  vec3 n = vec3(u.x, -u.y, sqrt(1.0 - r)); float l = max(dot(n, normalize(vec3(.45, .75, .6))), 0.0);
  vec3 c = C * (.22 + .95 * l) + vec3(1.0, .9, .7) * pow(l, 26.0) * .9;
  o = vec4(pow(clamp(c, 0.0, 1.0), vec3(1.0 / 2.2)), A); }"""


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


def gem() -> np.ndarray:
    g = (1 + 5 ** .5) / 2
    v = np.array([(-1, g, 0), (1, g, 0), (-1, -g, 0), (1, -g, 0), (0, -1, g), (0, 1, g), (0, -1, -g), (0, 1, -g), (g, 0, -1), (g, 0, 1),
                  (-g, 0, -1), (-g, 0, 1)]) / math.sqrt(1 + g * g)
    f = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8), (3, 9, 4),
         (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    edges = {tuple(sorted((t[i], t[(i + 1) % 3]))) for t in f for i in range(3)}
    parts = [flat(v[np.array(f)] * .40)]
    for a, b in edges:                                         # a fine wire cage round the solid, like a mesh being edited
        parts.append(tube([v[a] * .60, (v[a] + v[b]) * .30, v[b] * .60], .013, 6))
    parts += [sphere(.032, 10, 8, tuple(q * .60)) for q in v]
    return np.concatenate(parts)


def clips() -> np.ndarray:
    return np.concatenate([block(.78, .17, .22, (-.14, .27, 0)), block(.52, .17, .22, (.22, .03, 0)), block(.90, .17, .22, (-.04, -.21, 0)),
                           block(.028, .86, .30, (.10, .04, 0), .008), block(.13, .10, .32, (.10, .50, 0), .02)])


def keys() -> np.ndarray:
    def diamond(x, y, s):
        o = np.array([(s, 0, 0), (0, s, 0), (-s, 0, 0), (0, -s, 0)])
        t = []
        for z in (s * .55, -s * .55):
            for i in range(4):
                t.append([o[i], o[(i + 1) % 4], (0, 0, z)])
        m = flat(t)
        m[:, 3:] *= np.sign((m[:, 3:] * m[:, :3]).sum(1, keepdims=True) + 1e-9)
        m[:, :3] += np.array((x, y, 0), np.float32)
        return m
    x = np.linspace(-1, 1, 40)
    s = np.stack([x * .42, np.tanh(x * 2.6) * .30, np.zeros_like(x)], -1)
    return np.concatenate([tube(s, .026), diamond(-.46, -.30, .20), diamond(.46, .30, .20), sphere(.05, 16, 12, (0, 0, 0))])


def island() -> np.ndarray:
    n = 14
    a = np.linspace(0, TAU, n + 1)[:-1]
    rnd = np.random.RandomState(4)
    k = .52 * (1 + rnd.uniform(-.10, .10, n))
    rim = np.stack([np.cos(a) * k, np.full(n, -.10), np.sin(a) * k], -1)
    low = rim * [.62, 1, .62] + [0, -.22, 0]
    t = []
    for i in range(n):
        j = (i + 1) % n
        t += [[rim[i], rim[j], (0, -.07, 0)], [rim[i], low[i], low[j]], [rim[i], low[j], rim[j]], [low[i], (0, -.62, 0), low[j]]]
    for px, pz, h, w in ((-.10, -.05, .66, .30), (.20, .06, .42, .22), (-.02, .24, .26, .17)):
        m = 7
        b = np.linspace(0, TAU, m + 1)[:-1] + px
        base = np.stack([px + np.cos(b) * w, np.full(m, -.09), pz + np.sin(b) * w], -1)
        mid = np.stack([px + np.cos(b + .3) * w * .5, -.09 + h * rnd.uniform(.42, .60, m), pz + np.sin(b + .3) * w * .5], -1)
        for i in range(m):
            j = (i + 1) % m
            t += [[base[i], mid[i], base[j]], [base[j], mid[i], mid[j]], [mid[i], (px, h - .09, pz), mid[j]]]
    return flat(t)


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
            self.prog = QOpenGLShaderProgram()
            ok = (self.prog.addShaderFromSourceCode(QOpenGLShader.Vertex, VERT)
                  and self.prog.addShaderFromSourceCode(QOpenGLShader.Fragment, FRAG))
            self.prog.bindAttributeLocation("pos", 0)
            self.prog.bindAttributeLocation("nrm", 1)
            if not ok or not self.prog.link():
                raise RuntimeError(self.prog.log()[:200])
            self.loc = {k: self.prog.uniformLocation(k) for k in ("M", "VP", "eye", "heart", "tint", "mat", "cut")}
            parts = {"r0": band(2.06, .105, .09), "b0": beads(36, 2.09, .040), "r1": band(1.70, .125, .085),
                     "e1": np.concatenate([torus(1.665, .016, .125), torus(1.665, .016, -.125)]), "r2": band(1.32, .135, .08),
                     "b2": beads(26, 1.35, .038), "core": sphere(.60), "cage": torus(.67, .021), "s0": gem(), "s1": clips(), "s2": keys(),
                     "s3": island()}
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
            for i in (0, 1):
                self.prog.enableAttributeArray(i)
                self.prog.setAttributeBuffer(i, 0x1406, 12 * i, 3, 24)     # GL_FLOAT
            self.vao.release()
            self.fbo = None
            self.extra: dict = {}
            self.cloud = None
        finally:
            self.ctx.doneCurrent()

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
            data = make().astype(np.float32)
            vao, vbo = QOpenGLVertexArrayObject(), QOpenGLBuffer()
            vao.create()
            vao.bind()
            vbo.create()
            vbo.bind()
            raw = data.tobytes()
            vbo.allocate(raw, len(raw))
            for i in (0, 1):
                self.prog.enableAttributeArray(i)
                self.prog.setAttributeBuffer(i, 0x1406, 12 * i, 3, 24)
            vao.release()
            self.extra[name] = (vao, vbo, len(data))
        return self.extra[name]

    CAM = 8.6

    def _cloud_program(self):
        from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram, QOpenGLVertexArrayObject
        if self.cloud is None:
            p = QOpenGLShaderProgram()
            ok = p.addShaderFromSourceCode(QOpenGLShader.Vertex, PVERT) and p.addShaderFromSourceCode(QOpenGLShader.Fragment, PFRAG)
            for i, n in enumerate(("pa", "pb", "ca", "cb", "seed")):
                p.bindAttributeLocation(n, i)
            if not ok or not p.link():
                raise RuntimeError(p.log()[:200])
            vao, vbo = QOpenGLVertexArrayObject(), QOpenGLBuffer()
            vao.create()
            vbo.create()
            self.cloud = [p, vao, vbo, None, 0]
        return self.cloud

    def relic(self, size: QSize, scene, parts, yaw: float, pitch: float, zoom: float = 1.0, cut: float = 0.0, cloud=None,
              k: float = 0.0, ring: float | None = None, spin: float = 0.0) -> QImage:
        """A section's object (relics.py). cut: how far it's broken up (0..1). cloud: particles on their way from one object to
        the next, at k (0..1). ring: a ring of beads round it, lit up to this share (work in progress)."""
        from .relics import matrix
        if not self.ctx.makeCurrent(self.surface):
            raise RuntimeError("the graphics card went away")
        try:
            self._begin(size)
            eye, vp = QVector3D(0, 0, self.CAM), QMatrix4x4()
            vp.perspective(29, size.width() / size.height(), .1, 40)
            vp.lookAt(eye, QVector3D(0, 0, 0), QVector3D(0, 1, 0))
            p = self.prog
            p.bind()
            p.setUniformValue(self.loc["VP"], vp)
            p.setUniformValue(self.loc["eye"], eye)
            p.setUniformValue(self.loc["heart"], QVector3D(1.6, 2.2, 3.4))
            p.setUniformValue1f(self.loc["cut"], float(cut))
            base = QMatrix4x4()
            base.rotate(math.degrees(pitch), 1, 0, 0)
            base.rotate(math.degrees(yaw), 0, 1, 0)
            plain = base * QMatrix4x4()
            base.scale(zoom)

            def draw(name, m, tint, rough, glow, lift):
                vao, _b, n = self._part(name, parts[name])
                vao.bind()
                p.setUniformValue(self.loc["M"], m)
                p.setUniformValue(self.loc["tint"], QVector3D(*tint))
                p.setUniformValue(self.loc["mat"], QVector4D(rough, glow, 9.0, lift))
                self.gl.glDrawArrays(4, 0, n)
                vao.release()
            if cut < 1:
                for name, steps, tint, rough, glow, lift in scene:
                    draw(name, matrix(base, steps), tint, rough, glow, lift)
            if ring is not None:
                p.setUniformValue1f(self.loc["cut"], 0.0)
                n = 48
                for i in range(n):
                    lit = i / n < ring
                    head = abs(i / n - ring) < 1 / n
                    a = math.pi / 2 - i / n * TAU
                    m = plain * QMatrix4x4()
                    m.rotate(math.degrees(.25 * math.sin(spin * .8)), 1, 0, 0)
                    m.translate(math.cos(a) * 1.42, math.sin(a) * 1.42, 0)
                    m.scale(1.5 if head else 1.0 if lit else .55)
                    draw("bead", m, PEARL if lit else BRONZE, .16, .9 if head else .55 if lit else 0.0, .10)
            p.release()
            if cloud is not None:
                c = self._cloud_program()
                q, vao, vbo, was, _n = c
                q.bind()
                vao.bind()
                if was is not cloud:
                    vbo.bind()
                    raw = cloud.astype(np.float32).tobytes()
                    vbo.allocate(raw, len(raw))
                    for i, (off, cnt) in enumerate(((0, 3), (12, 3), (24, 3), (36, 3), (48, 1))):
                        q.enableAttributeArray(i)
                        q.setAttributeBuffer(i, 0x1406, off, cnt, 52)
                    c[3], c[4] = cloud, len(cloud)
                m = vp * plain
                q.setUniformValue(q.uniformLocation("VP"), m)
                q.setUniformValue1f(q.uniformLocation("k"), float(k))
                q.setUniformValue1f(q.uniformLocation("px"), size.height() * .165 * min(1.0, max(.02, k / .16), max(.02, (1 - k) / .22)))
                self.gl.glEnable(0x8642)                          # GL_PROGRAM_POINT_SIZE
                self.gl.glEnable(0x8861)                          # GL_POINT_SPRITE (needed before OpenGL 3.2 core)
                self.gl.glDrawArrays(0, 0, c[4])                  # GL_POINTS
                vao.release()
                q.release()
            im = self.fbo.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
            self.fbo.release()
            return im
        finally:
            self.ctx.doneCurrent()

    def close(self):
        if self.ctx is not None and self.ctx.makeCurrent(self.surface):
            self.fbo = None
            for a, b, _n in self.extra.values():
                b.destroy()
                a.destroy()
            self.extra = {}
            if self.cloud is not None:
                self.cloud[2].destroy()
                self.cloud[1].destroy()
                self.cloud = None
            self.vbo.destroy()
            self.vao.destroy()
            self.prog.removeAllShaders()
            self.ctx.doneCurrent()
        self.ctx = None

    def render(self, size: QSize, t: float, spin: float, mx: float, my: float, hot: int = -1, lift=(0, 0, 0, 0),
               extra=(0, 0, 0, 0)):
        """t: seconds; spin: turned by hand or scroll (radians); mx, my: the pointer, -1..1. The picture is square-ish; the
        gyroscope sits in its centre."""
        if not self.ctx.makeCurrent(self.surface):
            raise RuntimeError("the graphics card went away")
        try:
            self._begin(size)
            gl = self.gl
            eye = QVector3D(mx * .5, 1.0 - my * .45, 10.6)
            vp = QMatrix4x4()
            asp = size.width() / size.height()
            vp.perspective(26.5, asp, .1, 60)
            vp.lookAt(eye, QVector3D(0, 0, 0), QVector3D(0, 1, 0))
            p = self.prog
            p.bind()
            self.vao.bind()
            p.setUniformValue(self.loc["VP"], vp)
            p.setUniformValue(self.loc["eye"], eye)
            p.setUniformValue(self.loc["heart"], QVector3D(0, 0, 0))
            p.setUniformValue1f(self.loc["cut"], 0.0)

            def draw(name, m, tint, rough, glow=0.0, heart=3.0, lift=0.0):
                p.setUniformValue(self.loc["M"], m)
                p.setUniformValue(self.loc["tint"], QVector3D(*tint))
                p.setUniformValue(self.loc["mat"], QVector4D(rough, glow, heart, lift))
                a, n = self.range[name]
                gl.glDrawArrays(4, a, n)                          # GL_TRIANGLES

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
            draw("r0", outer, GOLD, .22)
            draw("b0", outer, PEARL, .14)
            draw("r1", middle, BRONZE, .34)
            draw("e1", middle, GOLD, .20)
            draw("r2", inner, GOLD, .24)
            draw("b2", inner, PEARL, .14)
            draw("core", turned(), GOLD, .3, glow=1.0)
            draw("cage", turned((1.1, 1, 0, 0), (t * .5, 0, 0, 1)), GOLD, .2)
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
                draw(f"s{i}", m, METAL[i], .22, heart=5.0, lift=.05 + .16 * k)
                q = vp.map(QVector4D(at.x(), at.y(), at.z(), 1))
                spots.append((QPointF((q.x() / q.w() + 1) / 2 * size.width(), (1 - q.y() / q.w()) / 2 * size.height()),
                              .5 * size.height() / (math.tan(math.radians(13.25)) * q.w()) * .52, at.z()))
            self.vao.release()
            p.release()
            im = self.fbo.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
            self.fbo.release()
            return im, spots
        finally:
            self.ctx.doneCurrent()
