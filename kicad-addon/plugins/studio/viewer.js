// A small STL viewer in plain WebGL: drag to turn, right-drag or shift-drag to move, wheel to zoom.
// No libraries and no network: the STL bytes arrive from Python as base64.
"use strict";

function parseSTL(buf) {
  const dv = new DataView(buf);
  const head = new TextDecoder().decode(new Uint8Array(buf, 0, Math.min(256, buf.byteLength)));
  const declared = buf.byteLength >= 84 ? dv.getUint32(80, true) : 0;
  const fits = buf.byteLength >= 84 && 84 + declared * 50 === buf.byteLength;
  if (fits || !head.trimStart().startsWith("solid")) {
    const n = Math.max(0, Math.min(declared, Math.floor((buf.byteLength - 84) / 50)));   // never read past the end
    const pos = new Float32Array(n * 9), nor = new Float32Array(n * 9);
    for (let i = 0; i < n; i++) {
      const o = 84 + i * 50;
      for (let v = 0; v < 3; v++) for (let k = 0; k < 3; k++) pos[i * 9 + v * 3 + k] = dv.getFloat32(o + 12 + v * 12 + k * 4, true);
    }
    faceNormals(pos, nor);
    return { pos, nor };
  }
  // text STL: one pass into a growing array (no array of arrays); a triangle with a NaN or infinite corner is dropped
  const text = new TextDecoder().decode(new Uint8Array(buf));
  const re = /vertex\s+(\S+)\s+(\S+)\s+(\S+)/g;
  let buf2 = new Float32Array(30000), n = 0, m;
  while ((m = re.exec(text))) {
    if (n + 3 > buf2.length) { const g = new Float32Array(buf2.length * 2); g.set(buf2); buf2 = g; }
    buf2[n++] = +m[1]; buf2[n++] = +m[2]; buf2[n++] = +m[3];
    if (n % 9 === 0 && !buf2.subarray(n - 9, n).every(Number.isFinite)) n -= 9;
  }
  n -= n % 9;
  const pos = buf2.slice(0, n), nor = new Float32Array(n);
  faceNormals(pos, nor);
  return { pos, nor };
}

function faceNormals(p, n) {
  for (let i = 0; i < p.length; i += 9) {
    const ax = p[i + 3] - p[i], ay = p[i + 4] - p[i + 1], az = p[i + 5] - p[i + 2];
    const bx = p[i + 6] - p[i], by = p[i + 7] - p[i + 1], bz = p[i + 8] - p[i + 2];
    let x = ay * bz - az * by, y = az * bx - ax * bz, z = ax * by - ay * bx;
    const l = Math.hypot(x, y, z) || 1; x /= l; y /= l; z /= l;
    for (let v = 0; v < 3; v++) { n[i + v * 3] = x; n[i + v * 3 + 1] = y; n[i + v * 3 + 2] = z; }
  }
}

function b64ToBuf(b64) {
  const s = atob(b64), a = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) a[i] = s.charCodeAt(i);
  return a.buffer;
}

class Viewer {
  constructor(canvas) {
    this.c = canvas;
    this.gl = canvas.getContext("webgl", { antialias: true, alpha: false });
    this.meshes = [];
    this.yaw = -0.6; this.pitch = 0.9; this.dist = 100; this.target = [0, 0, 0]; this.pan = [0, 0];
    if (!this.gl) { this.note("3D needs WebGL, which this view does not have."); return; }
    const gl = this.gl;
    const vs = `attribute vec3 p; attribute vec3 n; uniform mat4 m; uniform vec3 off; varying vec3 vn;
      void main(){ vn = n; gl_Position = m * vec4(p + off, 1.0); }`;
    const fs = `precision mediump float; varying vec3 vn; uniform vec4 col;
      void main(){ vec3 l = normalize(vec3(0.4, 0.3, 1.0)); float d = abs(dot(normalize(vn), l));
        gl_FragColor = vec4(col.rgb * (0.35 + 0.65 * d), col.a); }`;
    const sh = (t, s) => {
      const o = gl.createShader(t); gl.shaderSource(o, s); gl.compileShader(o);
      if (!gl.getShaderParameter(o, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(o) || "shader");
      return o;
    };
    const pr = gl.createProgram();
    try {
      gl.attachShader(pr, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, fs));
      gl.linkProgram(pr);
      if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(pr) || "link");
    } catch (e) { this.gl = null; this.note("3D could not start in this view (" + e.message + ")."); return; }
    gl.useProgram(pr);
    this.pr = pr;
    this.loc = { p: gl.getAttribLocation(pr, "p"), n: gl.getAttribLocation(pr, "n"),
      m: gl.getUniformLocation(pr, "m"), col: gl.getUniformLocation(pr, "col"), off: gl.getUniformLocation(pr, "off") };
    this.bind();
    new ResizeObserver(() => this.draw()).observe(canvas);
  }
  note(text) {              // a line above the canvas: why it is empty
    if (!this.noteEl) {
      this.noteEl = document.createElement("div");
      this.noteEl.style.cssText = "font-size:12px;color:var(--dim);padding:4px 0";
      this.noteEl.setAttribute("role", "status");
      this.c.insertAdjacentElement("beforebegin", this.noteEl);
    }
    this.noteEl.textContent = text || "";
    this.noteEl.style.display = text ? "" : "none";
  }
  bind() {
    let drag = null;
    this.c.addEventListener("mousedown", e => { drag = { x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey }; });
    this.c.addEventListener("contextmenu", e => e.preventDefault());
    window.addEventListener("mouseup", () => { drag = null; });
    window.addEventListener("mousemove", e => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.x = e.clientX; drag.y = e.clientY;
      if (drag.pan) { this.pan[0] += dx * this.dist / 600; this.pan[1] -= dy * this.dist / 600; }
      else { this.yaw += dx * 0.01; this.pitch = Math.max(0.05, Math.min(3.09, this.pitch + dy * 0.01)); }
      this.draw();
    });
    this.c.addEventListener("wheel", e => { e.preventDefault(); this.dist *= e.deltaY > 0 ? 1.12 : 0.89; this.draw(); }, { passive: false });
  }
  clear() {
    const gl = this.gl;
    if (gl) this.meshes.forEach(m => { gl.deleteBuffer(m.pb); gl.deleteBuffer(m.nb); });
    this.meshes = [];
    this.draw();                                          // an old picture must not stay on the canvas
  }
  add(name, buf, color, alpha = 1) {
    if (!this.gl) return;
    const gl = this.gl, { pos, nor } = parseSTL(buf);
    const pb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, pb); gl.bufferData(gl.ARRAY_BUFFER, pos, gl.STATIC_DRAW);
    const nb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, nb); gl.bufferData(gl.ARRAY_BUFFER, nor, gl.STATIC_DRAW);
    let lo = [1e9, 1e9, 1e9], hi = [-1e9, -1e9, -1e9];
    for (let i = 0; i < pos.length; i += 3) for (let k = 0; k < 3; k++) { lo[k] = Math.min(lo[k], pos[i + k]); hi[k] = Math.max(hi[k], pos[i + k]); }
    this.meshes.push({ name, pb, nb, count: pos.length / 3, color, alpha, lo, hi, visible: true, off: [0, 0, 0] });
  }
  fit() {
    const ms = this.meshes.filter(m => m.count);
    if (!ms.length) { this.draw(); return; }
    const lo = [0, 1, 2].map(k => Math.min(...ms.map(m => m.lo[k]))), hi = [0, 1, 2].map(k => Math.max(...ms.map(m => m.hi[k])));
    this.target = lo.map((v, k) => (v + hi[k]) / 2);
    this.dist = Math.hypot(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]) * 1.4 || 100;
    this.pan = [0, 0];
    this.draw();
  }
  set(name, props) { this.meshes.filter(m => m.name.startsWith(name)).forEach(m => Object.assign(m, props)); this.draw(); }
  matrix() {
    const w = this.c.clientWidth || 1, h = this.c.clientHeight || 1, f = 1 / Math.tan(0.4), near = this.dist / 100, far = this.dist * 10;
    const P = [f * h / w, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, 2 * far * near / (near - far), 0];
    const cy = Math.cos(this.yaw), sy = Math.sin(this.yaw), cp = Math.cos(this.pitch), sp = Math.sin(this.pitch);
    const eye = [this.target[0] + this.dist * sp * sy, this.target[1] - this.dist * sp * cy, this.target[2] + this.dist * cp];
    const zf = norm(sub(eye, this.target)), xf = norm(cross([0, 0, 1], zf).map((v, i) => v || (i === 0 ? 1e-6 : 0))), yf = cross(zf, xf);
    const V = [xf[0], yf[0], zf[0], 0, xf[1], yf[1], zf[1], 0, xf[2], yf[2], zf[2], 0,
      -dot(xf, eye) - this.pan[0], -dot(yf, eye) - this.pan[1], -dot(zf, eye), 1];
    return mul(P, V);
  }
  draw() {
    const gl = this.gl; if (!gl) return;
    const c = this.c, dpr = window.devicePixelRatio || 1;
    const w = Math.max(1, Math.floor(c.clientWidth * dpr)), h = Math.max(1, Math.floor(c.clientHeight * dpr));
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
    gl.viewport(0, 0, w, h);
    const dark = matchMedia("(prefers-color-scheme: dark)").matches;
    gl.clearColor(dark ? .06 : .97, dark ? .07 : .97, dark ? .07 : .96, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);
    gl.uniformMatrix4fv(this.loc.m, false, new Float32Array(this.matrix()));
    const order = [...this.meshes].sort((a, b) => b.alpha - a.alpha);    // solid first, see-through last
    for (const m of order) {
      if (!m.visible) continue;
      if (m.alpha < 1) { gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false); }
      else { gl.disable(gl.BLEND); gl.depthMask(true); }
      gl.uniform4f(this.loc.col, m.color[0], m.color[1], m.color[2], m.alpha);
      gl.uniform3f(this.loc.off, m.off[0], m.off[1], m.off[2]);
      gl.bindBuffer(gl.ARRAY_BUFFER, m.pb); gl.enableVertexAttribArray(this.loc.p); gl.vertexAttribPointer(this.loc.p, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, m.nb); gl.enableVertexAttribArray(this.loc.n); gl.vertexAttribPointer(this.loc.n, 3, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLES, 0, m.count);
    }
    gl.depthMask(true);
  }
}
const sub = (a, b) => a.map((v, i) => v - b[i]);
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = a => { const l = Math.hypot(...a) || 1; return a.map(v => v / l); };
function mul(a, b) {          // column-major 4x4
  const o = new Array(16).fill(0);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k];
  return o;
}
