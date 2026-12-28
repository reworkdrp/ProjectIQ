"""The window's background: light drawn by the graphics card. Every section has its own picture (glowing fibres, curved beams,
orbits, an aurora, a horizon…), all in one style: deep black, one or two colours of light, fine guide lines, dust.

It's one shader, so it costs the processor almost nothing, and it's a layer of its own: a new frame never makes the page above
it redraw. Without a graphics card, or with animations off, it's a still picture (assets/sky, made with this same shader)."""
from __future__ import annotations

import logging
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPixmap, QVector2D, QVector3D
from PySide6.QtWidgets import QWidget

ASSETS = Path(__file__).parent / "assets" / "sky"
# page → (picture, main colour, second colour)
SCENES = {
    "dashboard": (0, "#FFAE45", "#FF6A2B"), "insights": (1, "#FF9B52", "#FFD08A"), "activity": (2, "#FFC46B", "#FF6F61"),
    "analyse": (3, "#35D0FF", "#2B6BFF"), "forecast": (4, "#4BE3E8", "#2F7BFF"), "fix": (5, "#FF6A2E", "#FFC04A"),
    "deliver": (6, "#FF7A59", "#FFD0A0"), "convert": (7, "#FF9A3D", "#FF3D8B"), "pack": (8, "#FF5B3A", "#FFB35C"),
    "space": (9, "#8FB2FF", "#C9D8FF"), "library": (10, "#3FF0A8", "#2AA8C9"), "nodes": (11, "#B8F23A", "#35D6A0"),
    "versions": (12, "#36C6D9", "#3F7BFF"), "ai_analysis": (13, "#A06BFF", "#FF5CC8"), "doctor": (14, "#FF6FA8", "#8C6BFF"),
    "optimizer": (15, "#7E6BFF", "#48C8FF"), "colour": (16, "#FFFFFF", "#FFFFFF"), "palettes": (17, "#FF7AC2", "#5AA8FF"),
    "settings": (18, "#D8C4AE", "#9FB0C8"),
}
FPS = 30
FADE = .75

VERT = """#version 130
in vec2 pos; void main(){ gl_Position = vec4(pos, 0.0, 1.0); }"""

FRAG = """#version 130
out vec4 o; uniform vec2 res, mouse; uniform float t, mixk, light; uniform vec3 a1, a2, b1, b2; uniform int ida, idb;
uniform sampler2D near, far; uniform float bloom; uniform int raw;                     // the glow, at two sizes; raw: only the light, to make the glow from
float px; float asp;
float h1(float n){ return fract(sin(n * 127.1) * 43758.5453); }
float h2(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float ns(vec2 p){ vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(h2(i), h2(i + vec2(1,0)), f.x), mix(h2(i + vec2(0,1)), h2(i + vec2(1,1)), f.x), f.y); }
float ramp(float a, float b, float x){ float k = clamp((x - a) / (b - a), 0.0, 1.0); return k * k * (3.0 - 2.0 * k); }
mat2 rot(float a){ float c = cos(a), s = sin(a); return mat2(c, s, -s, c); }
float beam(float d, float w){ return .62 * exp(-d * d / (w * w)) + .38 * exp(-abs(d) / (w * 1.9)); }
float line(float d, float w){ float k = d / (px * w); return exp(-k * k); }
// a bundle of fine fibres: v across, s along, w its half width here, dv and dw how fast centre and width change
vec2 fibres(float v, float s, float w, float dv, float dw, float n, float seed, float flow){
  vec2 e = vec2(0.0);
  for (int i = 0; i < 44; i++){ if (float(i) >= n) break;
    float h = h1(float(i) + seed * 17.0), g = h1(float(i) * 3.7 + seed * 5.0), u = (float(i) + .5 + (h - .5) * .9) / n * 2.0 - 1.0;
    float c = u * w + sin(s * (2.0 + 3.0 * h) + g * 6.28 + t * .22 * (g + .4)) * w * .13;
    float d = abs(v - c) / sqrt(1.0 + (dv + u * dw) * (dv + u * dw));
    float run = .30 + .95 * pow(.5 + .5 * sin(s * (3.0 + 2.0 * g) - t * flow * (.5 + h) + h * 40.0), 5.0);
    float b = (line(d, .55 + 1.0 * g) * .60 + .0016 / (d + .0035) * .32) * run * (.35 + .9 * h);
    e += (g > .70 ? vec2(0.0, b) : vec2(b, 0.0)); }
  return e; }
float dust(vec2 p, float n, float amount){                                             // stars and sparks
  float e = 0.0; for (int k = 0; k < 2; k++){ vec2 q = p * n * (1.0 + float(k) * .8) + float(k) * 7.3 + vec2(t * .010, t * .006) * float(k + 1), i = floor(q), f = fract(q) - .5;
    float h = h2(i + float(k) * 31.0); if (h > 1.0 - amount){ vec2 o2 = (vec2(h2(i + 3.1), h2(i + 9.7)) - .5) * .7; float d = length(f - o2) / n;
      e += (line(d, .9) + line(d, 2.6) * .22) * (.25 + .75 * h2(i + 5.5)) * (.55 + .45 * sin(t * (.6 + h2(i) * 1.6) + h * 90.0)); } }
  return e; }
float bokeh(vec2 p, float n){ vec2 q = p * n + vec2(t * .020, -t * .012), i = floor(q), f = fract(q) - .5; float h = h2(i + 41.0);
  if (h < .80) return 0.0; float r = .05 + .13 * h2(i + 8.0), d = length(f - (vec2(h2(i + 1.0), h2(i + 2.0)) - .5) * .5); return ramp(r, r * .80, d) * (.35 + .65 * ramp(r * .5, r, d)) * .16 * h2(i + 4.0); }
float guides(vec2 p){                                                                   // thin upright lines, beads sliding on them
  float e = 0.0; for (int k = 0; k < 4; k++){ float x = (float(k) - 1.5) * asp * .235, y = fract(h1(float(k) + 2.0) + t * .006 * (h1(float(k)) - .5) * 2.0) - .5;
    e += line(p.x - x, .6) * .10 + ramp(.0055, .0035, length(p - vec2(x, y))) * .34; }
  return e; }
float dots(vec2 p){ vec2 q = fract(p * 15.0) - .5; float e = ramp(.050, .025, length(q)) * .13;
  vec2 i = floor(p * 3.0 + .5), f = p * 3.0 + .5 - i - .5; if (h2(i + 70.0) > .84) e += (line(f.x / 3.0, .7) * step(abs(f.y), .040) + line(f.y / 3.0, .7) * step(abs(f.x), .040)) * .22; return e; }
vec3 hue(float h){ return clamp(abs(fract(h + vec3(0.0, .6667, .3333)) * 6.0 - 3.0) - 1.0, 0.0, 1.0); }

vec3 scene(int id, vec2 p, vec3 c, vec3 d2){
  vec3 e = vec3(0.0); vec2 f; float deco = 0.0, stars = dust(p, 13.0, .16);
  if (id == 0){                                                                         // fibres swing round through one bright point
    float y = p.y + .10, a = abs(y), x = p.x - .06 - 1.35 * y * y / (a + .22), dx = 1.35 * sign(y) * (a * a + .44 * a) / ((a + .22) * (a + .22)), w = .012 + .62 * pow(a, 1.35);
    f = fibres(x, y, w, -dx, .84 * pow(a + .001, .35), 44.0, 1.0, 1.3); float hot = exp(-dot(vec2(p.x - .07, y), vec2(p.x - .07, y)) * 130.0) + .35 * exp(-dot(vec2(p.x - .10, y), vec2(p.x - .10, y)) * 16.0);
    e = (c * f.x + d2 * f.y * 1.2) * exp(-a * 1.1) * 1.25 + mix(c, vec3(1.0, .93, .78), .55) * hot * .62 + c * beam(x, .10 + w * .7) * .14; deco = dots(p) + bokeh(p, 5.0) * 1.5; }
  else if (id == 1){                                                                    // columns of light, rising and falling
    float n = 58.0, g = (p.x + .95) * n / 1.9, i = floor(g), x = (fract(g) - .5) / n * 1.9, u = i / n, env = ramp(.12, .95, u);
    float H = (.05 + .62 * env * (.35 + .75 * ns(vec2(i * .16 + t * .05, 3.0)) * (.6 + .6 * ns(vec2(i * .9, t * .12))))), y = p.y + .50, k = y / H; vec3 m = mix(c, d2, clamp(k, 0.0, 1.0));
    e = m * line(x, 1.5) * step(y, H) * (.10 + .75 * pow(clamp(k, 0.0, 1.0), 2.5)) + mix(m, vec3(1.0), .45) * exp(-(x * x + (y - H) * (y - H)) * 42000.0) * 1.3 + m * exp(-(x * x + (y - H) * (y - H)) * 2600.0) * .30;
    e += c * exp(-abs(y - H) * 11.0) * .09 * env; deco = guides(p) * .8 + bokeh(p, 5.0); }
  else if (id == 2){                                                                    // orbits, each with its own hand
    vec2 q = (p - vec2(.48, -.02)) * rot(.35); q.y *= 1.42; float r = length(q), a = atan(q.y, q.x);
    for (int i = 0; i < 9; i++){ float k = float(i), R = .10 + k * .075, sp = (h1(k) - .5) * .5 + .12, at = a - t * sp - h1(k + 4.0) * 6.28; at = mod(at, 6.2832); float tail = pow(1.0 - at / 6.2832, 5.0);
      e += mix(c, d2, h1(k + 9.0)) * (line(r - R, .8) * (.15 + 1.35 * tail) + .0022 / (abs(r - R) + .004) * tail * .5);
      vec2 b = vec2(cos(t * sp + h1(k + 4.0) * 6.28), sin(t * sp + h1(k + 4.0) * 6.28)) * R; e += mix(c, vec3(1.0), .5) * (.00010 / (dot(q - b, q - b) + .00006)) * .55; }
    e += c * exp(-r * 7.5) * .75; deco = bokeh(p, 4.0); }
  else if (id == 3){                                                                    // light through a lens
    float x = p.x - .34, a = abs(x), w = .010 + .40 * pow(a, 1.2), cy = -.03 + .05 * sin(x * 2.2 + .6) - x * .16;
    f = fibres(p.y - cy, x, w, .16 - .11 * cos(x * 2.2 + .6), .48 * pow(a + .001, .2), 42.0, 3.0, 1.5); vec2 q = vec2(x, p.y - cy);
    e = (c * f.x + d2 * f.y * 1.5) * (.45 + .75 * exp(-a * 1.6)) + mix(c, vec3(1.0), .6) * exp(-dot(q, q) * 70.0) * .8; float R = length(q * vec2(1.9, 1.0)) - .24;
    e += c * (line(R * .8, .9) * .45 + beam(R, .020) * .10) + c * exp(-abs(p.y - cy) * 26.0) * exp(-a * 2.2) * .22; deco = dots(p); }
  else if (id == 4){                                                                    // arcs of time, a sweeping hand
    vec2 q = p - vec2(.62, -.62); float r = length(q), a = atan(q.x, q.y), w = .10 + .26 * ramp(.7, -1.2, a);
    f = fibres(r - .66, a * .8, w, 0.0, 0.0, 40.0, 5.0, 1.6); e = (c * f.x + d2 * f.y * 1.5) * (.55 + .5 * ramp(-1.6, .2, a));
    float at = -1.05 + mod(t * .055, 1.9), sw = a - at; e += c * ramp(-.75, 0.0, sw) * step(sw, 0.0) * exp(-abs(r - .66) * 3.2) * .26 + mix(c, vec3(1.0), .5) * line(sw * r, 1.2) * exp(-abs(r - .66) * 2.6) * .75;
    float tk = abs(fract(a * 19.0) - .5) / 19.0; e += c * ramp(.0032, .0012, tk * r) * step(abs(r - 1.02), .013) * .55; deco = guides(p) * .8; }
  else if (id == 5){                                                                    // two strands, one braid
    vec2 q = (p - vec2(.36, 0.0)) * rot(-.72); float s = q.x; for (int k = 0; k < 2; k++){ float g = float(k) * 3.1416, cy = .115 * sin(s * 4.6 + g + t * .10), w = .040 + .034 * cos(s * 4.6 + g + 1.2);
      f = fibres(q.y - cy, s + float(k) * 3.0, w, -.529 * cos(s * 4.6 + g + t * .10), 0.0, 24.0, 7.0 + float(k), 1.5); e += (k == 0 ? c * f.x + d2 * f.y : d2 * f.x * .85 + c * f.y) * 1.05 + (k == 0 ? c : d2) * beam(q.y - cy, .10) * .11; }
    e *= .35 + .8 * exp(-s * s * 1.4); deco = bokeh(p, 4.5) * 1.6; stars += dust(p + 3.0, 21.0, .10); }
  else if (id == 6){                                                                    // a launch: everything goes up from one point
    float y = p.y + .60, x = p.x - .36 - .10 * y, w = .012 + .50 * pow(y, 1.7); f = fibres(x, y * 1.4, w, -.10, .85 * pow(y, .7), 44.0, 9.0, 2.6);
    e = (c * f.x + d2 * f.y * 1.2) * exp(-y * .75) * 1.5 + mix(c, vec3(1.0), .5) * exp(-(x * x * 40.0 + y * y * 11.0)) * .75 + c * beam(x, .07 + w * .6) * .22 * exp(-y * .8); deco = guides(p) + bokeh(p, 5.0); }
  else if (id == 7){                                                                    // one form becomes another
    float x = p.x - .16, k = ramp(-.55, .62, x), cy = -.27 + .52 * k, dc = .445 * 6.0 * clamp((x + .55) / 1.17, 0.0, 1.0) * (1.0 - clamp((x + .55) / 1.17, 0.0, 1.0)), w = mix(.17, .055, exp(-x * x * 16.0)) * (.55 + .9 * k);
    f = fibres(p.y - cy, x, w, -dc, 0.0, 44.0, 11.0, 1.8); vec3 m = mix(c, d2, k); e = (m * (f.x + f.y * .6) + vec3(1.0, .9, .8) * f.y * .45) * 1.2 + m * beam((p.y - cy) / sqrt(1.0 + dc * dc), w * 1.1) * .16; deco = dots(p) * .8 + bokeh(p, 6.0); }
  else if (id == 8){                                                                    // drawn into one place
    vec2 q = p - vec2(.44, -.03); q.y *= 1.25; float r = length(q) + .001, a = atan(q.y, q.x), g = a + 2.3 * log(r) + t * .10;
    float arm = pow(.5 + .5 * cos(g * 3.0), 2.0); for (int i = 0; i < 3; i++){ float n = 21.0 + float(i) * 12.0, z = abs(fract(g * n / 6.2832 + h1(float(i))) - .5) * 6.2832 * r / n / 2.51;
      float id2 = floor(g * n / 6.2832 + h1(float(i))); e += mix(c, d2, h1(id2)) * (line(z, .7) * .55 + .0009 / (z + .003) * .40) * (.12 + arm) * (.4 + h1(id2 + 7.0)); }
    e *= exp(-r * 1.5) * 1.5 * ramp(.02, .10, r); e += mix(c, vec3(1.0, .9, .7), .6) * exp(-r * r * 160.0) * 1.2 + c * exp(-r * 6.0) * .32; }
  else if (id == 9){                                                                    // first light on a horizon
    vec2 q = p - vec2(.30, -1.62); float r = length(q) - 1.30, a = atan(q.x, q.y), sun = exp(-pow((a - .10) * 2.6, 2.0));
    e = c * exp(-max(r, 0.0) * 9.0) * step(0.0, r) * (.10 + .60 * sun) + d2 * line(r, 1.6) * (.25 + 1.2 * sun) + d2 * exp(-abs(r) * 70.0) * sun * .55 + vec3(1.0) * exp(-dot(vec2((a - .10) * 1.3, r), vec2((a - .10) * 1.3, r)) * 500.0) * .9;
    e += c * step(r, 0.0) * exp(r * 26.0) * .20 * (.3 + sun); stars = (stars * 1.5 + dust(p + 5.0, 26.0, .22) * .9) * step(0.0, r); deco = 0.0; }
  else if (id == 10){                                                                   // aurora
    for (int k = 0; k < 3; k++){ float g = float(k), x = p.x * (1.0 + g * .15) + g * 1.7, b = -.24 + g * .13 + .10 * sin(x * 2.3 + t * .09 + g) + .05 * sin(x * 5.1 - t * .07), d = p.y - b;
      float rays = .30 + .85 * ns(vec2(x * 16.0 + sin(x * 3.0 + t * .1) * 2.0, t * .12 + g * 5.0)) * (.5 + .9 * ns(vec2(x * 55.0, t * .2 + g))); e += mix(c, d2, g * .42 + ramp(0.0, .5, d) * .4) * exp(-max(d, 0.0) * (5.0 + g * 1.5)) * ramp(-.030, .012, d) * rays * .46 * (.35 + .65 * ramp(-.7, .5, p.x)); }
    stars *= 1.2; deco = guides(p) * .6; }
  else if (id == 11){                                                                   // wires between nodes, with signals running
    for (int i = 0; i < 6; i++){ float k = float(i), y0 = -.40 + k * .155, y1 = -.30 + mod(k * 2.0 + 1.0, 6.0) * .13, u = clamp((p.x + .30) / .95, 0.0, 1.0), cy = mix(y0, y1, u * u * u * (u * (u * 6.0 - 15.0) + 10.0));
      float dc = (y1 - y0) * 30.0 * u * u * (u - 1.0) * (u - 1.0) / .95; f = fibres(p.y - cy, p.x, .010, -dc, 0.0, 6.0, 20.0 + k, 2.0); vec3 m = mix(c, d2, h1(k + 3.0)); float d = abs(p.y - cy) / sqrt(1.0 + dc * dc);
      float s = p.x - (mod(t * (.09 + .05 * h1(k)) + h1(k + 1.0), 1.0) * 2.1 - .9); e += m * (f.x + f.y) * .85 + mix(m, vec3(1.0), .6) * (exp(-(d * d + s * s * .16) * 5200.0) * 1.1 + exp(-(d * d * 6.0 + s * s) * 90.0) * .10) + m * beam(d, .03) * .05; }
    for (int i = 0; i < 6; i++){ vec2 q = p - vec2(.65, -.30 + float(i) * .13); e += c * (ramp(.010, .007, length(q)) * .8 + line(length(q) - .017, .8) * .5); } deco = dots(p) * 1.2; stars *= .3; }
  else if (id == 12){                                                                   // layer over layer
    vec2 q = p * rot(-.42); for (int i = 0; i < 8; i++){ float k = float(i), cy = -.46 + k * .125 + .055 * sin(q.x * (2.0 + k * .12) + k * .8 + t * .08), d = q.y - cy, fade = .25 + .9 * ramp(-.6, .5, q.x + sin(k * 2.0) * .3);
      vec3 m = mix(c, d2, k / 7.0); e += m * (line(d, .9) * .70 + exp(d * 26.0) * step(d, 0.0) * .20 + .0016 / (abs(d) + .005) * .22) * fade; } deco = guides(p) * .7; }
  else if (id == 13){                                                                   // an eye of light
    vec2 q = p - vec2(.47, 0.0); float r = length(q), a = atan(q.y, q.x), R = .235; for (int i = 0; i < 2; i++){ float n = 150.0 + float(i) * 70.0, g = (a + float(i) * .3 + t * .012 * (float(i) * 2.0 - 1.0)) * n / 6.2832, id2 = mod(floor(g), n), h = h1(id2 + float(i) * 300.0), z = abs(fract(g) - .5) * 6.2832 * r / n;
      float len = .06 + .55 * h * h * (.8 + .2 * sin(t * .5 + h * 30.0)); e += mix(c, d2, ramp(-1.0, 1.0, sin(a * 1.0 + .8 + h))) * line(z, .7) * step(R, r) * exp(-(r - R) / len * 1.7) * (.35 + .9 * h) * .95; }
    float d = r - R; e += mix(c, vec3(1.0), .45) * line(d, 1.5) * .9 + c * exp(-abs(d) * 30.0) * .42 + c * exp(-max(d, 0.0) * 5.0) * .16 * step(0.0, d) + d2 * ramp(R, R * .55, r) * 0.0; stars *= step(R, r); deco = bokeh(p, 5.0); }
  else if (id == 14){                                                                   // a heartbeat
    float u = p.x * 2.1 + .3, b = fract(u) - .5, y = -.08 + (.24 * exp(-pow(b * 26.0, 2.0)) - .10 * exp(-pow((b - .055) * 30.0, 2.0)) - .055 * exp(-pow((b + .055) * 34.0, 2.0)) + .040 * exp(-pow((b - .24) * 11.0, 2.0))) * 1.05;
    float sl = (-.24 * 52.0 * 26.0 * b * exp(-pow(b * 26.0, 2.0)) + .10 * 60.0 * 30.0 * (b - .055) * exp(-pow((b - .055) * 30.0, 2.0))) * 2.1; float d = abs(p.y - y) / sqrt(1.0 + sl * sl), s = mod(p.x - t * .16, 1.9) / 1.9, tail = .10 + 1.1 * pow(s, 4.0);
    for (int i = 0; i < 7; i++){ float k = float(i) - 3.0; e += mix(c, d2, abs(k) / 3.0) * line(abs(p.y - y * (1.0 + k * .16) - k * .014) / sqrt(1.0 + sl * sl), .7) * tail * .34 * step(abs(p.y + .08), .30); }
    e += mix(c, vec3(1.0), .4) * line(d, 1.3) * tail + c * .0045 / (d + .012) * tail * .55 * exp(-abs(p.y - y) * 9.0) + d2 * beam(p.y + .08, .22) * .10; vec2 q = abs(fract(p * 9.0) - .5) / 9.0; e += c * (line(.0556 - q.x, .6) + line(.0556 - q.y, .6)) * .045; }
  else if (id == 15){                                                                   // a ribbon of light, turning over
    vec2 q = (p - vec2(.18, -.17)) * rot(-.30); float x = q.x, cy = .07 * sin(x * 2.4 + t * .07), dc = .168 * cos(x * 2.4 + t * .07), a = x * 3.1 + .7 + t * .09, W = .19 * (.75 + .25 * sin(x * 1.3 + 1.0));
    for (int i = 0; i < 40; i++){ float u = (float(i) + .5) / 40.0 * 2.0 - 1.0, a2 = a + u * .55, v = q.y - cy - u * W * cos(a2) - .035 * sin(a2 * 2.0) * u * u, sl = dc - u * W * sin(a2) * 3.1, d = abs(v) / sqrt(1.0 + sl * sl), edge = pow(abs(u), 6.0);
      vec3 m = mix(c, d2, .5 + .5 * sin(a2 + u * .8)); float run = pow(.5 + .5 * sin(x * 3.0 - t * .8 + u * 5.0), 4.0);
      e += m * (line(d, .75 + edge * .8) * (.20 + .55 * run + .9 * edge) + .0007 / (d + .004) * (.25 + edge)) * (.45 + .55 * abs(sin(a2))); }
    e *= .32 + 1.05 * ramp(-.95, .10, x); e += mix(c, d2, .5) * beam(q.y - cy, .16) * .10; deco = guides(p) * .8 + bokeh(p, 5.0); }
  else if (id == 16){                                                                   // a silk of every colour
    float x = p.x - .10, cy = .02 + .15 * sin(x * 2.3 + .4 + t * .06) + x * .20, dc = .345 * cos(x * 2.3 + .4 + t * .06) + .20, w = .045 + .21 * pow(.5 + .5 * sin(x * 1.7 - .5 + t * .04), 1.4), v = p.y - cy;
    for (int i = 0; i < 44; i++){ float h = h1(float(i) + 90.0), u = (float(i) + .5) / 44.0 * 2.0 - 1.0, cc = u * w + sin(x * (2.0 + 2.0 * h) + h * 6.28 + t * .15) * w * .14, d = abs(v - cc) / sqrt(1.0 + dc * dc);
      vec3 m = mix(vec3(1.0), hue(u * .42 + .55 + x * .10), .78); e += m * (line(d, .6 + h) * .58 + .0006 / (d + .0035)) * (.30 + .9 * pow(.5 + .5 * sin(x * (3.0 + 2.0 * h) - t * .9 + h * 40.0), 4.0)); }
    e += hue(v * 2.0 + .55) * beam(v, w * 1.1) * .10; deco = guides(p) * .8 + bokeh(p, 5.0); }
  else if (id == 17){                                                                   // pools of colour
    for (int i = 0; i < 6; i++){ float k = float(i), g = k * 1.047; vec2 q = p - vec2(.42 + .30 * cos(g + t * .05) * (.8 + .3 * h1(k)), .30 * sin(g + t * .06)); float r = length(q), R = .13 + .07 * h1(k + 2.0); vec3 m = mix(mix(c, d2, .5 + .5 * sin(k * 1.3)), hue(.62 + k * .11), .55);
      e += m * (exp(-r * r / (R * R) * 1.3) * .34 + line(r - R, .9) * .55 + exp(-abs(r - R) * 45.0) * .10); } deco = dots(p) * .7; }
  else {                                                                                // two quiet curves of light
    float d = length(p - vec2(-.75, .30)) - 1.05, g = length((p - vec2(1.25, -.95)) * vec2(1.0, 1.1)) - .80; e = c * beam(d, .10) * .46 * (.4 + .6 * ramp(.6, -.5, p.y)) + d2 * beam(g, .13) * .40 + vec3(1.0, .95, .9) * exp(-abs(d) * 90.0) * .10; deco = guides(p) * 1.2; stars *= 1.3; }
  vec3 tone = mix(c, vec3(1.0), .55);
  e *= 1.0 - .62 * ramp(.12, .30, p.y) * ramp(.22, -.12, p.x);                          // quiet behind the heading
  return e * mix(.42, 1.0, ramp(-.85, .10, p.x)) + tone * (stars * .75 + deco); }

void main(){
  asp = res.x / res.y; px = 1.0 / min(res.y, 1100.0); vec2 p = (gl_FragCoord.xy - .5 * res) / res.y; p.x *= 1.65 / max(asp, 1.2); asp = 1.65 * asp / max(asp, 1.2);
  vec2 q = p + mouse * .010; float k = ida == idb ? 1.0 : ramp(0.0, 1.0, mixk * 1.7 - (p.x / asp + .5) * .7); vec3 e = vec3(0.0), base = mix(a1, b1, k);
  if (k < 1.0) e += scene(ida, q + vec2(-.10, 0.0) * k, a1, a2) * (1.0 - k); if (k > 0.0) e += scene(idb, q + vec2(.12, 0.0) * (1.0 - k), b1, b2) * k;
  if (raw == 1){ e = max(e - vec3(.05), vec3(0.0)); float m = max(e.r, max(e.g, e.b)); o = vec4(e * min(1.0, 3.0 / max(m, .001)), 1.0); return; }
  if (bloom > 0.0){ vec2 uv = gl_FragCoord.xy / res; float quiet = 1.0 - .55 * ramp(.12, .30, p.y) * ramp(.22, -.12, p.x); vec3 g = texture(near, uv).rgb * .58 + texture(far, uv).rgb * 1.10;
    e += g * bloom * quiet * mix(1.0, .55, light); }
  float vig = 1.0 - .55 * ramp(.35, 1.05, length(p * vec2(.95, 1.1))); vec3 c;
  if (light < .5){ c = base * (.012 + .030 * ramp(.9, 0.0, length(p - vec2(.45, 0.0)))) + vec3(.006); c += e * vig * .92; c = 1.0 - exp(-c * 1.25); }
  else { vec3 paper = mix(vec3(.962, .950, .936), vec3(1.0), .25); float g = 1.0 - exp(-max(e.r, max(e.g, e.b)) * .95); vec3 h = e / max(max(e.r, max(e.g, e.b)), .001); h = mix(h, h * h, .12);
    c = mix(paper, mix(paper, h * vec3(.88, .84, .84), .92), g * .62) - base * 0.0; c = mix(c, c * (vec3(.985) + .015 * base), 1.0); }
  o = vec4(c + (h2(gl_FragCoord.xy + fract(t)) - .5) / 200.0, 1.0); }"""


BLUR = """#version 130
out vec4 o; uniform sampler2D src; uniform vec2 step1, size;
void main(){ vec2 uv = gl_FragCoord.xy / size; vec3 c = texture(src, uv).rgb * .1330; float w[7];
  w[1] = .1258; w[2] = .1065; w[3] = .0807; w[4] = .0547; w[5] = .0332; w[6] = .0326;
  for (int i = 1; i < 7; i++) c += (texture(src, uv + step1 * float(i)).rgb + texture(src, uv - step1 * float(i)).rgb) * w[i];
  o = vec4(c, 1.0); }"""
BLOOM = 1.0


def _tone(hex_: str) -> QVector3D:
    c = QColor(hex_)
    return QVector3D(*(v ** 1.6 for v in (c.redF(), c.greenF(), c.blueF())))


def look(page: str | None) -> tuple[int, str, str]:
    """The picture of a page. Home and Settings take the colour palette the user chose."""
    i, a, b = SCENES.get(page or "", SCENES["settings"])
    if page == "dashboard":
        from .theme import _ACCENT, GRADIENTS
        if _ACCENT[0] != "Gold":
            a, b = GRADIENTS[_ACCENT[0]][0], GRADIENTS[_ACCENT[0]][1]
    return i, a, b


class Shader:
    """The compiled shader; draws into whatever is bound."""

    def __init__(self):
        from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram, QOpenGLVertexArrayObject
        import numpy as np
        p = self.prog = QOpenGLShaderProgram()
        code = "\n".join(x.split("//")[0].rstrip() for x in FRAG.split("\n"))     # drivers get plain ASCII
        if not (p.addShaderFromSourceCode(QOpenGLShader.Vertex, VERT) and p.addShaderFromSourceCode(QOpenGLShader.Fragment, code)):
            raise RuntimeError(p.log()[:400])
        p.bindAttributeLocation("pos", 0)
        if not p.link():
            raise RuntimeError(p.log()[:400])
        self.loc = {k: p.uniformLocation(k) for k in ("res", "mouse", "t", "mixk", "light", "a1", "a2", "b1", "b2", "ida", "idb", "near", "far", "bloom", "raw")}
        b = self.blur = QOpenGLShaderProgram()
        if not (b.addShaderFromSourceCode(QOpenGLShader.Vertex, VERT) and b.addShaderFromSourceCode(QOpenGLShader.Fragment, BLUR)):
            raise RuntimeError(b.log()[:400])
        b.bindAttributeLocation("pos", 0)
        if not b.link():
            raise RuntimeError(b.log()[:400])
        self.bloc = {k: b.uniformLocation(k) for k in ("src", "step1", "size")}
        self.glow: list | None = None                                # small pictures the glow is made in
        self.can_glow = True
        self.vao, self.vbo = QOpenGLVertexArrayObject(), QOpenGLBuffer()
        self.vao.create()
        self.vao.bind()
        self.vbo.create()
        self.vbo.bind()
        raw = np.array([-1, -1, 3, -1, -1, 3], np.float32).tobytes()
        self.vbo.allocate(raw, len(raw))
        p.enableAttributeArray(0)
        p.setAttributeBuffer(0, 0x1406, 0, 2, 8)
        self.vao.release()

    def _pictures(self, w: int, h: int) -> bool:
        """Two small pairs of pictures: a quarter and a sixteenth of the size."""
        from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
        if not self.can_glow:
            return False
        want = [QSize(max(8, w // 4), max(8, h // 4))] * 2 + [QSize(max(8, w // 14), max(8, h // 14))] * 2
        if self.glow is None or [f.size() for f in self.glow] != want:
            f = QOpenGLFramebufferObjectFormat()
            f.setInternalTextureFormat(0x881A)                       # GL_RGBA16F: light can be brighter than white
            self.glow = [QOpenGLFramebufferObject(q, f) for q in want]
            self.can_glow = all(x.isValid() for x in self.glow)
        return self.can_glow

    def _soften(self, gl, src: int, a, b, reach: float):
        """src → a (sideways) → b (upwards): a soft blur."""
        p, u, q = self.blur, self.bloc, a.size()
        p.bind()
        p.setUniformValue1i(u["src"], 0)
        p.setUniformValue(u["size"], QVector2D(q.width(), q.height()))
        gl.glViewport(0, 0, q.width(), q.height())
        for tex, to, d in ((src, a, QVector2D(reach / q.width(), 0)), (a.texture(), b, QVector2D(0, reach / q.height()))):
            to.bind()
            gl.glActiveTexture(0x84C0)
            gl.glBindTexture(0x0DE1, tex)
            for k, v in ((0x2801, 0x2601), (0x2800, 0x2601), (0x2802, 0x812F), (0x2803, 0x812F)):      # smooth, no wrapping round
                gl.glTexParameteri(0x0DE1, k, v)
            p.setUniformValue(u["step1"], d)
            gl.glDrawArrays(4, 0, 3)
        p.release()

    def _light(self, gl, w, h, t, a, b, k, mouse, light, raw: bool, bloom: float):
        gl.glViewport(0, 0, w, h)
        p, u = self.prog, self.loc
        p.bind()
        p.setUniformValue(u["res"], QVector2D(w, h))
        p.setUniformValue(u["mouse"], QVector2D(mouse.x(), mouse.y()))
        for n, v in (("t", t % 3600), ("mixk", k), ("light", 1.0 if light else 0.0), ("bloom", bloom)):
            p.setUniformValue1f(u[n], float(v))
        for n, (i, c1, c2) in (("a", a), ("b", b)):
            p.setUniformValue(u[n + "1"], _tone(c1))
            p.setUniformValue(u[n + "2"], _tone(c2))
            p.setUniformValue1i(u["id" + n], i)
        p.setUniformValue1i(u["raw"], int(raw))
        p.setUniformValue1i(u["near"], 0)
        p.setUniformValue1i(u["far"], 1)
        gl.glDrawArrays(4, 0, 3)
        p.release()

    def draw(self, gl, w: int, h: int, t: float, a, b, k: float, mouse: QPointF, light: bool, target: int):
        """target: the framebuffer the finished picture goes to."""
        gl.glDisable(0x0B71)
        gl.glDisable(0x0BE2)
        self.vao.bind()
        glow = self._pictures(w, h)
        if glow:                                                     # the light alone, small; softened once for a tight glow, again for a wide one
            n0, n1, f0, f1 = self.glow
            n0.bind()
            self._light(gl, n0.width(), n0.height(), t, a, b, k, mouse, light, True, 0.0)
            self._soften(gl, n0.texture(), n1, n0, 1.15)
            self._soften(gl, n0.texture(), f0, f1, 1.5)
            gl.glBindFramebuffer(0x8D40, target)
            for i, f in enumerate((n0, f1)):
                gl.glActiveTexture(0x84C0 + i)
                gl.glBindTexture(0x0DE1, f.texture())
                for q, v in ((0x2801, 0x2601), (0x2800, 0x2601), (0x2802, 0x812F), (0x2803, 0x812F)):
                    gl.glTexParameteri(0x0DE1, q, v)
            gl.glActiveTexture(0x84C0)
        self._light(gl, w, h, t, a, b, k, mouse, light, False, BLOOM if glow else 0.0)
        self.vao.release()

    def free(self):
        self.vbo.destroy()
        self.vao.destroy()
        self.prog.removeAllShaders()
        self.blur.removeAllShaders()
        self.glow = None


def render(pages, size: QSize, t: float = 20.0, light: bool = False, mixk: float = 1.0, start=None) -> list[QImage]:
    """Pictures off screen, one per page (used to make the still pictures, and by the tests). Raises without OpenGL."""
    from PySide6.QtGui import QOffscreenSurface, QOpenGLContext
    from PySide6.QtOpenGL import QOpenGLFramebufferObject
    ctx, surf = QOpenGLContext(), QOffscreenSurface()
    if not ctx.create():
        raise RuntimeError("no OpenGL")
    surf.setFormat(ctx.format())
    surf.create()
    if not ctx.makeCurrent(surf):
        raise RuntimeError("no OpenGL")
    try:
        gl = ctx.functions()
        gl.initializeOpenGLFunctions()
        sh, fbo, out = Shader(), QOpenGLFramebufferObject(size), []
        for pg in pages:
            fbo.bind()
            sh.draw(gl, size.width(), size.height(), t, look(start or pg), look(pg), mixk, QPointF(0, 0), light, fbo.handle())
            out.append(fbo.toImage().convertToFormat(QImage.Format_RGB32))
            fbo.release()
        sh.free()
        del fbo
        return out
    finally:
        ctx.doneCurrent()


# ================================================================ is there a graphics card?
_READY: bool | None = None
SOFT = ("llvmpipe", "softpipe", "swiftshader", "gdi generic", "basic render", "microsoft")


def gpu_ready() -> bool:
    """True when a real graphics card can draw this. Checked once; a driver that crashed here is not tried again until the next
    version of ProjectIQ."""
    global _READY
    if _READY is None:
        _READY = _check()
    return _READY


def _check() -> bool:
    import os
    from .. import __version__
    from ..core.db import get_db
    db = get_db()
    if os.environ.get("PROJECTIQ_GPU") == "0" or not db.get_setting("appearance.live_background", True):
        return False
    if db.get_setting("sky.trying", "") == __version__:
        logging.info("background: still pictures (the graphics driver stopped last time)")
        return False
    db.set_setting("sky.trying", __version__)
    try:
        from PySide6.QtGui import QGuiApplication, QOffscreenSurface, QOpenGLContext
        if QGuiApplication.platformName() in ("offscreen", "minimal"):
            return False
        ctx, surf = QOpenGLContext(), QOffscreenSurface()
        if not ctx.create():
            return False
        surf.setFormat(ctx.format())
        surf.create()
        if not ctx.makeCurrent(surf):
            return False
        try:
            gl = ctx.functions()
            gl.initializeOpenGLFunctions()
            card, v = str(gl.glGetString(0x1F01) or ""), ctx.format().version()
            ok = tuple(v) >= (3, 0) and (os.environ.get("PROJECTIQ_GPU") == "1" or not any(k in card.lower() for k in SOFT))
            if ok:
                Shader().free()                                      # does it take the shader?
            logging.info("graphics: %s, OpenGL %s.%s: %s background", card or "unknown", *v, "live" if ok else "still")
            return ok
        finally:
            ctx.doneCurrent()
    except Exception as e:                                           # noqa: BLE001 — anything wrong here means: a still picture
        logging.info("background: still pictures (%s)", e)
        return False
    finally:
        db.set_setting("sky.trying", "")


_T0 = time.monotonic() - 20                                          # one clock for every window: a new one carries on where the old one was


class _State:
    """Which picture, and the change from one to the next."""

    def __init__(self):
        self.page = "dashboard"
        self.a = self.b = look("dashboard")
        self.at = -9.0
        self.mouse = QPointF(0, 0)

    @property
    def k(self) -> float:
        return min(1.0, (time.monotonic() - self.at) / FADE)

    def go(self, page: str, fade: bool):
        new = look(page)
        self.page = page
        if new == self.b:
            return
        self.a = self.b if self.k > .5 else self.a
        self.b = new
        self.at = time.monotonic() if fade else -9.0
        if not fade:
            self.a = new


def _live(st: _State):
    """The moving background as a widget (made in a function: machines without a graphics card never load it)."""
    from PySide6.QtOpenGLWidgets import QOpenGLWidget

    class Live(QOpenGLWidget):
        failed = False

        def __init__(self, parent):
            super().__init__(parent)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.sh, self.first = None, True

        def initializeGL(self):
            from .. import __version__
            from ..core.db import get_db
            get_db().set_setting("sky.trying", __version__)
            try:
                self.gl = self.context().functions()
                self.gl.initializeOpenGLFunctions()
                self.sh = Shader()
            except Exception:                                        # noqa: BLE001
                logging.exception("background")
                self.sh, type(self).failed = None, True

        def paintGL(self):
            from .theme import MODE
            if self.sh is None:
                return
            d = self.devicePixelRatioF()
            self.sh.draw(self.gl, round(self.width() * d), round(self.height() * d), time.monotonic() - _T0, st.a, st.b, st.k, st.mouse, MODE == "light",
                         self.defaultFramebufferObject())
            if self.first:
                self.first = False
                self.gl.glFinish()
                from ..core.db import get_db
                get_db().set_setting("sky.trying", "")
    return Live


class Still(QWidget):
    """The background as a picture, fading from one section's to the next."""
    _files: dict = {}

    def __init__(self, parent, st: _State):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.st = st

    def _picture(self, page: str) -> QPixmap:
        from .theme import MODE
        key = (page, MODE, self.width(), self.height(), self.devicePixelRatioF())
        pm = self._files.get(key)
        if pm is None:
            im = QImage(str(ASSETS / f"{page}-{MODE}.webp"))
            d = self.devicePixelRatioF()
            size = QSize(max(1, round(self.width() * d)), max(1, round(self.height() * d)))
            if im.isNull():
                im = QImage(16, 10, QImage.Format_RGB32)
                im.fill(QColor("#080706" if MODE == "dark" else "#F7F4EF"))
            im = im.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            im = im.copy((im.width() - size.width()) // 2, (im.height() - size.height()) // 2, size.width(), size.height())
            pm = QPixmap.fromImage(im)
            pm.setDevicePixelRatio(d)
            while len(self._files) > 3:
                self._files.pop(next(iter(self._files)))
            self._files[key] = pm
        return pm

    def paintEvent(self, _):
        p = QPainter(self)
        p.drawPixmap(0, 0, self._picture(self.st.page if self.st.page in SCENES else "settings"))


class Backdrop(QWidget):
    """The window's central widget: the background, with the sidebar and the pages laid out over it."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Root")
        self.st = _State()
        self._animate = True
        self.live = False
        self.sky: QWidget = None
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._install(gpu_ready())

    def _install(self, live: bool):
        if self.sky is not None:
            self.sky.hide()
            self.sky.deleteLater()
        self.live = live
        self.sky = _live(self.st)(self) if live else Still(self, self.st)
        self.sky.setGeometry(self.rect())
        self.sky.lower()
        self.sky.show()

    # -------------------------------------------------------------- control
    def set_scene(self, page: str):
        self.st.go(page if page in SCENES else "settings", self.live and self._animate and self.isVisible())
        self.sky.update()
        self._sync()

    def set_animated(self, on: bool):
        self._animate = bool(on)
        self.sky.update()
        self._sync()

    def invalidate(self):
        """Colours or light/dark changed."""
        self.st.a = self.st.b = look(self.st.page)
        self.sky.update()

    def _running(self) -> bool:
        w = self.window()
        return self.live and self._animate and self.isVisible() and w.isActiveWindow() and not w.isMinimized()

    def _sync(self):
        if self._running():
            if not self._timer.isActive():
                self._timer.start(1000 // FPS)
        else:
            self._timer.stop()

    def _tick(self):
        if not self._running():
            self._timer.stop()
            return
        if getattr(self.sky, "failed", False):                       # the driver said no after all
            self._install(False)
            self._sync()
            return
        q = self.mapFromGlobal(QCursor.pos())
        want = QPointF(q.x() / max(1, self.width()) - .5, .5 - q.y() / max(1, self.height()))
        m = self.st.mouse
        if abs(want.x()) < .6 and abs(want.y()) < .6:
            self.st.mouse = m + (want - m) * .06
        self._timer.setInterval(16 if self.st.k < 1 else 1000 // FPS)  # smoother while one picture turns into the next
        self.sky.update()                                            # this layer only: the page above isn't drawn again

    # -------------------------------------------------------------- events
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.sky.setGeometry(self.rect())

    def showEvent(self, e):
        super().showEvent(e)
        w = self.window()
        if w is not self:
            w.installEventFilter(self)
        self._sync()

    def eventFilter(self, _obj, e):
        if e.type() in (QEvent.WindowActivate, QEvent.WindowDeactivate, QEvent.WindowStateChange, QEvent.Hide, QEvent.Show):
            QTimer.singleShot(0, self._sync)
        return False
