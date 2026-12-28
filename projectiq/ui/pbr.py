"""Physically based materials and procedural modelling for the app's live 3D (gyro3d draws with these).

Every material is computed in the shader, no image files: brushed and polished metals with fine scratches and smudges,
cast metal, lacquer with a clear coat, leather, paper, wood, stone, sand, glass, crystal and lit screens. Light comes from a
photo studio made of soft boxes (mirrored in everything), one key light that throws soft shadows, and contact shade where
parts meet. Shapes are built from code with rounded edges, because real edges always catch some light."""
from __future__ import annotations

import math

import numpy as np

TAU = 2 * math.pi
# material kinds (the number is what the shader reads)
POLISHED, BRUSHED, TURNED_Y, TURNED_Z, CAST, LACQUER, LEATHER, PAPER, WOOD, GLASS, STONE, SCREEN, PLASTIC, SAND, GLOW, MIRROR, CRYSTAL = range(17)

VERT = """#version 130
in vec3 pos; in vec3 nrm; in vec4 col; uniform mat4 M, VP; out vec3 P, N, L, LN; flat out vec4 K;
void main(){ vec4 w = M * vec4(pos, 1.0); mat3 m = mat3(M);
  P = w.xyz; L = pos; LN = nrm; K = col;
  N = nrm.x * cross(m[1], m[2]) + nrm.y * cross(m[2], m[0]) + nrm.z * cross(m[0], m[1]);
  gl_Position = VP * w; }"""

DEPTH_VERT = """#version 130
in vec3 pos; uniform mat4 M, VP; out float W; uniform float ortho;
void main(){ gl_Position = VP * (M * vec4(pos, 1.0)); W = ortho > .5 ? gl_Position.z * .5 + .5 : gl_Position.w; }"""
DEPTH_FRAG = """#version 130
in float W; out vec4 o; void main(){ o = vec4(W, 0.0, 0.0, 1.0); }"""

FRAG = """#version 130
in vec3 P, N, L, LN; flat in vec4 K; out vec4 o;
uniform mat4 M, VP, SM; uniform vec3 eye, heart, tint, room; uniform vec4 mat;      // kind, glow, power of the heart's light, quality
uniform sampler2D shade, seen; uniform float now;
const vec3 KEY = vec3(.500, .701, .509);
float ramp(float a, float b, float x){ float t = clamp((x - a) / (b - a), 0.0, 1.0); return t * t * (3.0 - 2.0 * t); }
vec2 ramp(vec2 a, vec2 b, vec2 x){ vec2 t = clamp((x - a) / (b - a), 0.0, 1.0); return t * t * (3.0 - 2.0 * t); }
float h1(vec3 p){ p = fract(p * .1031); p += dot(p, p.zyx + 31.32); return fract((p.x + p.y) * p.z); }
float noise(vec3 p){ vec3 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(h1(i), h1(i + vec3(1,0,0)), f.x), mix(h1(i + vec3(0,1,0)), h1(i + vec3(1,1,0)), f.x), f.y),
             mix(mix(h1(i + vec3(0,0,1)), h1(i + vec3(1,0,1)), f.x), mix(h1(i + vec3(0,1,1)), h1(i + vec3(1,1,1)), f.x), f.y), f.z); }
float fbm(vec3 p){ return noise(p) * .53 + noise(p * 2.03 + 7.1) * .27 + noise(p * 4.1 + 3.7) * .14 + noise(p * 8.3) * .06; }
float box(vec3 d, vec3 c, vec3 up, vec2 size, float s){                               // a rectangular soft box in direction c
  c = normalize(c); float a = dot(d, c); if (a <= .02) return 0.0;
  vec3 r = normalize(cross(up, c)), u = cross(c, r); vec2 q = abs(vec2(dot(d, r), dot(d, u)) / a);
  vec2 e = ramp(size + s, max(size - s, vec2(0.0)), q);
  return e.x * e.y * (size.x * size.y) / ((size.x + s * .45) * (size.y + s * .45)); }
vec3 studio(vec3 d, float r, float key){                                              // the studio, as seen in a surface this rough
  float s = .035 + r * 1.15;
  vec3 c = mix(vec3(.022, .017, .014), vec3(.105, .092, .082), ramp(-.7 - r, .9 + r, d.y));
  c += room * .10 * (1.0 - ramp(-.9, .35 + r, d.y));                            // the section's light bounces off the floor
  c += vec3(1.0, .93, .82) * 3.1 * key * box(d, KEY, vec3(0,1,0), vec2(.62, .46), s);
  c += vec3(.80, .90, 1.0) * 1.5 * box(d, vec3(-.96, .18, .42), vec3(0,1,0), vec2(.15, .95), s);
  c += room * .95 * box(d, vec3(.92, -.18, -.10), vec3(0,1,0), vec2(.20, .80), s);
  c += vec3(.62, .57, .52) * .62 * ramp(.25 - r * .5, 1.0, d.y);
  c += vec3(1.0, .84, .66) * 1.3 * box(d, vec3(-.25, .92, -.45), vec3(0,0,1), vec2(1.0, .20), s);
  c += vec3(1.0, .78, .55) * .55 * box(d, vec3(.05, -.55, .85), vec3(0,1,0), vec2(1.3, .10), s);
  return c; }
float ggx(float nh, float a){ float a2 = a * a, d = nh * nh * (a2 - 1.0) + 1.0; return a2 / (3.14159 * d * d); }
float height(int k, vec3 p){                                                          // the relief of each material
  if (k == 4) return fbm(p * 24.0); if (k == 5) return noise(p * 11.0); if (k == 10) return fbm(p * 9.0); if (k == 13) return noise(p * 230.0);
  if (k == 6){ float h = 1.0 - abs(noise(p * 38.0) * 2.0 - 1.0); return h * .55 + fbm(p * 22.0) * .6; }
  if (k == 12) return noise(p * 60.0); return fbm(p * 4.0); }
vec3 relief(vec3 n, int k, float amount, float e, float h){                          // slope of the relief → tilted normal
  vec3 g = vec3(height(k, L + vec3(e,0,0)), height(k, L + vec3(0,e,0)), height(k, L + vec3(0,0,e))) - h; g = mat3(M) * g / (e * length(M[0].xyz));
  return normalize(n - (g - n * dot(g, n)) * amount); }
float grain(){ return fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(.06711056, .00583715)))); }
float shadow(vec3 n){
  vec4 q = SM * vec4(P + n * .022, 1.0); vec3 s = q.xyz * .5 + .5; if (s.x < 0.0 || s.y < 0.0 || s.x > 1.0 || s.y > 1.0) return 1.0;
  float a = grain() * 6.2832, lit = 0.0;
  for (int i = 0; i < 14; i++){ float r = sqrt((float(i) + .5) / 14.0) * .0085, t = a + float(i) * 2.39996;
    float z = texture(shade, s.xy + vec2(cos(t), sin(t)) * r).r; lit += (z <= 0.0 || z > s.z - .0035) ? 1.0 : 0.0; }
  return lit / 14.0; }
float contact(vec3 n){                                                                // how closed in this point is
  float a = grain() * 6.2832, occ = 0.0; vec3 t = normalize(abs(n.y) < .9 ? cross(n, vec3(0,1,0)) : cross(n, vec3(1,0,0))), b = cross(n, t);
  for (int i = 0; i < 12; i++){ float u = (float(i) + .5) / 12.0, r = sqrt(u) * .94, f = a + float(i) * 2.39996, len = .05 + .33 * fract(u * 5.0 + .13);
    vec3 s = P + n * .015 + (t * cos(f) * r + b * sin(f) * r + n * sqrt(1.0 - r * r)) * len; vec4 q = VP * vec4(s, 1.0);
    float z = texture(seen, q.xy / q.w * .5 + .5).r; if (z > 0.0) occ += step(z, q.w - .012) * ramp(.75, .20, q.w - z); }
  return pow(1.0 - occ / 12.0, 1.25); }
void main(){
  vec3 n = normalize(N + vec3(1e-6)), v = normalize(eye - P); if (dot(n, v) < 0.0) n = -n;
  int k = int((K.a >= 0.0 ? K.a : mat.x) + .5); vec3 c0 = K.r >= 0.0 ? K.rgb : tint; mat3 m3 = mat3(M);
  float metal = 1.0, r = .12, coat = 0.0, sheen = 0.0, glow = mat.y, alpha = 1.0; vec3 lit = vec3(0.0);
  float px = length(fwidth(L)), fine = clamp(1.0 - px * 55.0, 0.0, 1.0);              // fine detail fades before it can flicker
  float smudge = fbm(L * 3.1 + 4.0);
  if (k == 0){ r = .085 + smudge * smudge * .30; n = relief(n, k, .006, .02, height(k, L)); c0 *= .93 + .10 * smudge; }
  else if (k == 1){ float s = noise(vec3(L.x * 3.0, L.y * 95.0, L.z * 95.0)) - .5; n = normalize(n + normalize(m3 * vec3(.02, LN.z, -LN.y) + 1e-5) * s * .20 * fine);
    r = .24 + smudge * .12; c0 *= .95 + s * .12 * fine; }
  else if (k == 2 || k == 3){ vec2 q = k == 2 ? L.xz : L.xy; float d = length(q), s = noise(vec3(d * 120.0, 3.0, 1.0)) - .5; vec3 a = k == 2 ? vec3(q.x, 0, q.y) : vec3(q, 0);
    float face = k == 2 ? abs(LN.y) : abs(LN.z); vec3 across = mix(k == 2 ? vec3(0,1,0) : vec3(0,0,1), a / max(d, .001), face);
    if (face < .5) s = noise(vec3((k == 2 ? L.y : L.z) * 130.0, 5.0, 2.0)) - .5;
    n = normalize(n + normalize(m3 * across) * s * .22 * fine); r = .20 + smudge * .12; c0 *= .95 + s * .12 * fine; }
  else if (k == 4){ float h = height(k, L); n = relief(n, k, .022 * fine, .006, h); r = .38 + h * .22; c0 *= .72 + .40 * fbm(L * 7.0); }
  else if (k == 5){ metal = 0.0; coat = 1.0; r = .42; n = relief(n, k, .0022, .02, height(k, L)); c0 *= .92 + .12 * smudge; }
  else if (k == 6){ metal = 0.0; float h = height(k, L); n = relief(n, k, .013 * fine, .004, h); r = .50 - h * .12; c0 *= .66 + .42 * h; sheen = .25; }
  else if (k == 7){ metal = 0.0; float s = noise(vec3(L.x * 260.0, L.y * 1.5, L.z * 1.5)); s = mix(.6, s, fine); c0 *= .74 + .34 * s; r = .85; }
  else if (k == 8){ metal = 0.0; coat = .35; vec3 q = L * vec3(1.1, 7.0, 7.0) + K.r * 40.0; float w = fbm(q + fbm(q * .6) * 1.6), g = fract(w * 7.0); g = ramp(0.0, .55, g) * ramp(1.0, .8, g);
    float pore = noise(L * vec3(9.0, 170.0, 170.0)); c0 *= (.52 + .55 * g) * (.86 + .22 * mix(.5, pore, fine)); r = .50 - g * .1; }
  else if (k == 9){ metal = 0.0; r = .02; }
  else if (k == 10){ metal = 0.0; float h = height(k, L); n = relief(n, k, .065, .012, h); r = .82; c0 *= .45 + .95 * h; float snow = ramp(.55, .80, n.y + h * .25) * ramp(.10, .34, L.y); c0 = mix(c0, vec3(.95), snow * .85); }
  else if (k == 11){ metal = 0.0; coat = 1.0; r = .5; vec2 q = L.xy * .5 / max(.38, .001) ; float hill = .02 + .30 * fbm(vec3(q.x * 2.2 + K.r * 9.0, 2.0, 0.0)), hill2 = -.22 + .30 * fbm(vec3(q.x * 3.4 + K.g * 7.0 + 4.0, 5.0, 0.0));
    float y = q.y; vec3 sky = mix(vec3(1.0, .52, .22), vec3(.10, .16, .34), ramp(-.35, .85, y)); sky = mix(sky, c0, .38);
    sky += vec3(1.0, .75, .40) * (.9 * ramp(.17, .15, length(q - vec2(.32, .22))) + .35 * exp(-6.0 * length(q - vec2(.32, .22))));
    vec3 im = y < hill2 - .15 ? c0 * .06 : y < hill - .25 ? c0 * .22 + vec3(.03, .02, .03) : sky; lit = abs(LN.z) > .9 ? im * im * 1.15 : vec3(0.0); c0 = vec3(.012); }
  else if (k == 12){ metal = 0.0; r = .46; n = relief(n, k, .0012 * fine, .004, height(k, L)); }
  else if (k == 13){ metal = 0.0; float g = height(k, L); n = relief(n, k, .0022 * fine, .001, g); r = .9; c0 *= .88 + .20 * mix(.5, g, fine); }
  else if (k == 14){ glow = 1.0; }
  else if (k == 15){ r = .030 + .02 * smudge; float d = length(L.xz), s = noise(vec3(d * 160.0, 1.0, 1.0)) - .5; n = normalize(n + normalize(m3 * vec3(L.x, 0, L.z) + 1e-5) * s * .008 * fine); }
  else if (k == 16){ metal = 0.0; coat = 1.0; r = .03; }
  if (metal < .5) c0 = pow(max(c0, 0.0), vec3(1.7));                                  // paints and dyes are given as they look; light works on this
  r = clamp(r + length(fwidth(n)) * .22, .03, 1.0);                                   // tight curves seen from afar: broader glints, no sparkle
  float sh = 1.0, ao = 1.0; if (mat.w > .5){ sh = shadow(normalize(N) * sign(dot(N, v))); ao = contact(normalize(N) * sign(dot(N, v))); }
  float nv = max(dot(n, v), .02), nl = max(dot(n, KEY), 0.0); vec3 R = reflect(-v, n), H = normalize(KEY + v);
  vec3 F0 = mix(vec3(.04), c0, metal), F = F0 + (max(vec3(1.0 - r), F0) - F0) * pow(1.0 - nv, 5.0);
  vec4 q = r * vec4(-1.0, -.0275, -.572, .022) + vec4(1.0, .0425, 1.04, -.04); float a4 = min(q.x * q.x, exp2(-9.28 * nv)) * q.x + q.y; vec2 ab = vec2(-1.04, 1.04) * a4 + q.zw;
  float so = clamp(pow(nv + ao, exp2(-16.0 * r - 1.0)) - 1.0 + ao, 0.0, 1.0), ks = mix(1.0, sh, .75);
  vec3 c = studio(R, r, ks) * (F0 * ab.x + ab.y) * mix(so, 1.0, .12);
  c += F0 * ggx(max(dot(n, H), 0.0), max(r * r, .02)) * .25 / max(.25, nv) * nl * sh * .55;
  vec3 sky = mix(vec3(.085, .062, .050) + room * .13, vec3(.27, .25, .23), n.y * .5 + .5);
  vec3 dif = c0 * (1.0 - metal);
  c += dif * (sky * ao + vec3(1.0, .93, .82) * nl * sh * 1.05 + vec3(.55, .66, .80) * .16 * max(dot(n, normalize(vec3(-.9, .1, .5))), 0.0) * ao);
  if (sheen > 0.0) c += c0 * sheen * pow(1.0 - nv, 3.0) * ao;
  if (coat > 0.0){ float f = (.04 + .96 * pow(1.0 - nv, 5.0)) * coat; vec3 g = normalize(N); if (dot(g, v) < 0.0) g = -g;
    c = c * (1.0 - f) + studio(reflect(-v, g), .05, ks) * f * mix(so, 1.0, .2) + ggx(max(dot(g, H), 0.0), .02) * .010 * sh * coat; }
  if (mat.z > 0.0){ vec3 h = heart - P; float d2 = dot(h, h); vec3 l = h / sqrt(d2); float near = mat.z / (1.0 + d2 * .9);     // the glowing heart lights what's round it
    c += vec3(1.0, .70, .34) * near * (F0 * (pow(max(dot(R, l), 0.0), mix(90.0, 5.0, r)) * 2.0 + max(dot(n, l), 0.0) * .30) + dif * max(dot(n, l), 0.0) * .8) * mix(ao, 1.0, .3); }
  if (k == 16){                                                                       // a cut stone: light goes in, bounces, comes out coloured
    vec3 acc = vec3(0.0), g = normalize(N); if (dot(g, v) < 0.0) g = -g; mat3 back = transpose(m3) ;
    for (int i = 0; i < 3; i++){ vec3 d = refract(-v, g, 1.0 / (1.52 + .040 * float(i))), at = L; float seenlight = 0.0, keep = 1.0;
      for (int b = 0; b < 3; b++){ vec3 e = at + normalize(back * d) * .62, f = normalize(floor(normalize(e) * 2.2 + float(b) * .37) + .5); f = normalize(m3 * f);   // the facet it meets inside
        if (dot(f, d) < 0.0) f = -f; float out1 = pow(1.0 - max(dot(f, d), 0.0), 3.0); vec3 t = studio(normalize(d + f * .35), .05, 1.0); seenlight += keep * (1.0 - out1) * .55 * t[i] * t[i]; keep *= .72 * out1 + .22; d = reflect(d, f); at = e * .8; }
      acc[i] = seenlight; }
    c = c * 1.1 + acc * mix(c0, vec3(1.0), .10) * 1.5 + c0 * c0 * .03; }
  c += lit;
  if (k == 9){ float f = .04 + .96 * pow(1.0 - nv, 4.0); c = studio(R, .02, 1.0) * f * 1.25 + c0 * .015; alpha = clamp(f * .75 + .035, 0.0, 1.0); }
  if (glow > 0.0){ float w = fbm(L * 5.0 + vec3(0.0, now * .20, now * .13)), z = fbm(L * 11.0 - w * 2.0 + now * .1);      // a slow, molten glow
    vec3 hot = mix(vec3(.62, .13, .015), vec3(1.75, .98, .36), clamp(pow(nv, 1.1) * (.10 + 1.45 * w) + (z - .5) * .9, 0.0, 1.0)); c = mix(c, hot, min(1.0, glow)); }
  if (!(c.r >= 0.0 && c.g >= 0.0 && c.b >= 0.0)) c = vec3(0.0);
  c *= 1.10; c = clamp((c * (2.51 * c + .03)) / (c * (2.43 * c + .59) + .14), 0.0, 1.0);
  c = pow(c, vec3(1.0 / 2.2)); if (k == 9) alpha = max(alpha, max(c.r, max(c.g, c.b))); o = vec4(c, alpha); }"""


# some drivers refuse anything but plain ASCII, even in comments: they get the code alone
FRAG = "\n".join(line.split("//")[0].rstrip() for line in FRAG.split("\n"))


# ================================================================ meshes: (n, 10) = position, normal, colour (−1: the scene's), kind (−1: the scene's)
def full(m: np.ndarray) -> np.ndarray:
    """A plain (n, 6) shape with room for its own material."""
    m = np.asarray(m, np.float32)
    return m if m.shape[1] == 10 else np.concatenate([m, np.full((len(m), 4), -1, np.float32)], 1)


def paint(m, colour=None, kind=None) -> np.ndarray:
    m = full(m).copy()
    if colour is not None:
        m[:, 6:9] = colour
    if kind is not None:
        m[:, 9] = kind
    return m


def join(*ms) -> np.ndarray:
    return np.concatenate([full(m) for m in ms])


def move(m, x=0.0, y=0.0, z=0.0, rx=0.0, ry=0.0, rz=0.0, k=1.0) -> np.ndarray:
    """Turned (about x, then y, then z), scaled and moved."""
    m = full(m).copy()
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    r = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]]) @ np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]]) @ np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    m[:, :3] = m[:, :3] @ r.T * k + (x, y, z)
    m[:, 3:6] = m[:, 3:6] @ r.T
    return m


def around(m, n: int, axis: str = "z", start: float = 0.0) -> np.ndarray:
    """Copies in a circle round an axis."""
    return join(*[move(m, **{"r" + axis: start + i / n * TAU}) for i in range(n)])


def grid(p: np.ndarray, n: np.ndarray) -> np.ndarray:
    v = np.concatenate([p, n], -1).astype(np.float32)
    a, b, c, d = v[:-1, :-1], v[1:, :-1], v[1:, 1:], v[:-1, 1:]
    return np.stack([a, b, c, a, c, d], 2).reshape(-1, 6)


def rbox(w: float, h: float, d: float, r: float = .04, at=(0, 0, 0), seg: int = 4) -> np.ndarray:
    """A box with truly rounded edges and corners."""
    half = np.array((w, h, d)) / 2
    r = min(r, half.min() * .98)
    arc = np.tan(np.linspace(-math.pi / 4, 0, seg + 1)) * r                       # even steps round the corner
    out = []
    for ax in range(3):
        u, v = (ax + 1) % 3, (ax + 2) % 3

        def line(i):
            return np.concatenate([-half[i] + r + arc, half[i] - r - arc[::-1]])
        a, b = np.meshgrid(line(u), line(v), indexing="ij")
        for s in (-1, 1):
            q = np.zeros((*a.shape, 3))
            q[..., ax], q[..., u], q[..., v] = s * half[ax], a, b
            core = np.clip(q, -(half - r), half - r)
            n = q - core
            n /= np.linalg.norm(n, axis=-1, keepdims=True)
            out.append(grid(core + n * r + np.array(at), n))
    return np.concatenate(out)


def slab(outline, d: float, b: float = .03, hole=None, seg: int = 4, soft: float = 40.0) -> np.ndarray:
    """A flat outline (anticlockwise, star-shaped round its middle, or a ring with `hole`, the same number of points) given
    thickness, its edges rounded over by b. Outline corners sharper than `soft` degrees stay sharp."""
    rings = [(np.asarray(outline, float), 1)] + ([(np.asarray(hole, float), -1)] if hole is not None else [])
    out, caps = [], []
    for p, sign in rings:
        e = np.roll(p, -1, 0) - p
        e /= np.linalg.norm(e, axis=1, keepdims=True) + 1e-9
        ns = np.stack([e[:, 1], -e[:, 0]], 1) * sign                              # each side's outward normal
        prev = np.roll(ns, 1, 0)
        cos = (ns * prev).sum(1)
        avg = ns + prev
        avg /= np.linalg.norm(avg, axis=1, keepdims=True) + 1e-9
        inset = avg / np.maximum(.45, np.sqrt((1 + cos) / 2))[:, None]            # keeps the edge's width round a corner
        smooth = cos > math.cos(math.radians(soft))
        n0 = np.where(smooth[:, None], avg, ns)
        n1 = np.roll(np.where(smooth[:, None], avg, prev), -1, 0)
        prof = [(b * (1 - math.cos(a)), d / 2 - b + math.sin(a) * b, math.cos(a), math.sin(a)) for a in np.linspace(math.pi / 2, 0, seg + 1)]
        prof += [(i, -z, c, -s) for i, z, c, s in reversed(prof)]
        for (i0, z0, c0, s0), (i1, z1, c1, s1) in zip(prof, prof[1:]):
            quad = []
            for ins, z, c, s in ((i0, z0, c0, s0), (i1, z1, c1, s1)):
                a = p - inset * ins
                bb = np.roll(a, -1, 0)
                quad.append((np.column_stack([a, np.full(len(p), z), n0 * c, np.full(len(p), s)]),
                             np.column_stack([bb, np.full(len(p), z), n1 * c, np.full(len(p), s)])))
            (a, e2), (c, f) = quad
            out.append(np.stack([a, c, f, a, f, e2], 1).reshape(-1, 6))
        caps.append(p - inset * b)
    a = caps[0]
    c = caps[1] if hole is not None else np.repeat(a.mean(0)[None], len(a), 0)
    for s in (1, -1):
        def row(q):
            return np.column_stack([q, np.full(len(q), s * d / 2), np.zeros((len(q), 2)), np.full(len(q), s)])
        A, B, C2, D = row(a), row(np.roll(a, -1, 0)), row(np.roll(c, -1, 0)), row(c)
        out.append(np.stack([A, B, C2, A, C2, D], 1).reshape(-1, 6))
    return np.concatenate(out).astype(np.float32)


def circle(r: float, n: int = 72) -> np.ndarray:
    a = np.linspace(0, TAU, n, endpoint=False)
    return np.stack([np.cos(a) * r, np.sin(a) * r], 1)


def rrect(w: float, h: float, r: float, n: int = 8) -> np.ndarray:
    out = []
    for cx, cy, a0 in ((w / 2 - r, h / 2 - r, 0), (-w / 2 + r, h / 2 - r, 90), (-w / 2 + r, -h / 2 + r, 180), (w / 2 - r, -h / 2 + r, 270)):
        for k in range(n + 1):
            a = math.radians(a0 + 90 * k / n)
            out.append((cx + math.cos(a) * r, cy + math.sin(a) * r))
    return np.array(out)


def lathe(prof, u: int = 96, b: float = .0, soft: float = 32.0) -> np.ndarray:
    """A profile [(radius, height)…] turned round the upright axis. Corners are rounded over by b first; normals run on
    smoothly where the profile bends gently."""
    p = np.array(prof, float)
    if b > 0:
        q = [p[0]]
        for i in range(1, len(p) - 1):
            a, m, c = p[i - 1], p[i], p[i + 1]
            la, lc = np.linalg.norm(a - m), np.linalg.norm(c - m)
            k = min(b, la * .45, lc * .45)
            s, e = m + (a - m) / (la + 1e-9) * k, m + (c - m) / (lc + 1e-9) * k
            q += [(1 - t) ** 2 * s + 2 * t * (1 - t) * m + t * t * e for t in np.linspace(0, 1, 5)]
        p = np.array(q + [p[-1]])
    d = np.diff(p, axis=0)
    keep = np.r_[True, np.linalg.norm(d, axis=1) > 1e-7]
    p = p[keep]
    d = np.diff(p, axis=0)
    n = np.stack([d[:, 1], -d[:, 0]], 1)
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-9
    n0, n1 = n.copy(), n.copy()
    for i in range(1, len(n)):
        if (n[i] * n[i - 1]).sum() > math.cos(math.radians(soft)):
            m = n[i] + n[i - 1]
            m /= np.linalg.norm(m)
            n0[i] = n1[i - 1] = m
    a = np.linspace(0, TAU, u + 1)[:, None]
    out = []
    for i in range(len(d)):
        r, y, nx, ny = p[i:i + 2, 0], p[i:i + 2, 1], np.array([n0[i, 0], n1[i, 0]]), np.array([n0[i, 1], n1[i, 1]])
        out.append(grid(np.stack([np.cos(a) * r, np.broadcast_to(y, (u + 1, 2)), np.sin(a) * r], -1),
                        np.stack([np.cos(a) * nx, np.broadcast_to(ny, (u + 1, 2)), np.sin(a) * nx], -1)))
    return np.concatenate(out)


def disc(r: float, h: float, hole: float = 0.0, b: float = .02, u: int = 96) -> np.ndarray:
    """A round plate, lying flat. Its edges are rounded."""
    if hole:
        return lathe([(hole, 0), (hole, h / 2), (r, h / 2), (r, -h / 2), (hole, -h / 2), (hole, 0)], u, b) * _flip
    return lathe([(0, h / 2), (r, h / 2), (r, -h / 2), (0, -h / 2)], u, b) * _flip


_flip = np.array([1, 1, 1, -1, -1, -1], np.float32)                               # profiles above run downwards


def bolt_head(r: float = .07, h: float = .05) -> np.ndarray:
    """A hexagon-socket screw, its head towards z."""
    hexa = np.repeat(np.array([(math.cos(i / 6 * TAU) * r * .5, math.sin(i / 6 * TAU) * r * .5) for i in range(6)]), 4, 0)
    nxt = np.roll(hexa, -4, 0)
    hexa = hexa + (nxt - hexa) * (np.arange(24) % 4 / 4)[:, None]
    return join(slab(circle(r, 24), h, h * .28, hexa, 3), paint(slab(circle(r * .6, 12), h * .3, .002), (.03, .03, .03), PLASTIC))
