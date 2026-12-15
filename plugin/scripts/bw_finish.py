"""Finishing pass of the routing engine: joins what the big routers left open (run in KiCad's Python by engine.py).

    python bw_finish.py <board> <out board> <request.json>
    request: {"nets": [...], "frozen": [...], "planes": {layer: net}, "via_in_pad": false, "sizes_file": "",
              "seconds": 600, "rip": true}
    Prints one JSON line: {"ok", "before", "after", "failed", "rounds", "seconds"}. The input board
    is never changed.

Each open connection is searched on a fine grid (0.05 mm) in a window around its gap, with the real distance to
every other copper item, so one search knows where a full-width track, a necked-down track or a via fits:
- a track may start from, or end on, anything the net already has: pads, tracks, vias, its filled pours;
- a net with an inner plane is joined by a via to the plane next to the pad;
- a pad narrower than the net class's track gets one straight stub as wide as the pad, at most 2 mm long (the
  project's neck-down rule, engine_kicad.neck_down); everything else keeps the class width;
- what is still open may then rip up unlocked copper of other nets of the run, at a price, and those nets are joined
  again. Such a trade is kept only if fewer connections are open after it (negotiated rip-up).
Clearances are never reduced. The caller checks the result with KiCad's DRC, like any router's.
"""
from __future__ import annotations

import heapq
import json
import math
import sys
import time

try:
    import numpy as np
except ImportError:                                      # Linux: KiCad uses the system's Python, which may lack it
    sys.exit("KiCad's Python has no numpy, which the finishing pass needs. On Debian or Ubuntu: sudo apt install python3-numpy")

P = 0.05                               # grid pitch, mm
EPS = 0.004                            # safety margin on every distance, mm
NECK_MM = 1.95                         # longest necked-down stub (the rule allows 2.0)
SOFT = 70                              # price of a grid cell through copper that may be ripped up (a plain one: 10)
VIA_COST = 240
TRIES = ((2.5, 1), (8.0, 1), (25.0, 2), (400.0, 2))      # window margin around the gap in mm, step in grid cells
MAX_POPS = 700_000
MAX_TIGHT = 24                         # pads of one part of a net looked at for a stub
MAX_ROUNDS = 3
MAX_TURNS = 40                         # nets joined again in one trade
JOIN_CELLS = 8_000_000                  # the same, while nothing is moved yet
JOIN_SHARE = 0.4                       # of a round's time, for what fits without moving anything
MAX_CELLS = 40_000_000                 # window cells times routing layers
PATCH_CELLS = 40_000_000               # distance patches kept in memory
DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]


def seg_dist(X, Y, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    n = dx * dx + dy * dy
    if n < 1e-12:
        return np.hypot(X - x1, Y - y1)
    u = np.clip(((X - x1) * dx + (Y - y1) * dy) / n, 0.0, 1.0)
    return np.hypot(X - (x1 + u * dx), Y - (y1 + u * dy))


def in_poly(X, Y, pts):
    """Even-odd test of every (X, Y) against one closed outline."""
    inside = np.zeros(X.shape, bool)
    x1, y1 = pts[-1]
    for x2, y2 in pts:
        if y1 != y2:
            inside ^= ((y1 > Y) != (y2 > Y)) & (X < (x2 - x1) * (Y - y1) / (y2 - y1) + x1)
        x1, y1 = x2, y2
    return inside


def poly_hits(xs, ys, pts):
    """in_poly for a few points: the loop runs over the points, not over the outline's corners."""
    a = np.asarray(pts, float)
    b = np.roll(a, -1, axis=0)
    out = []
    for x, y in zip(xs, ys):
        e = (a[:, 1] > y) != (b[:, 1] > y)
        p, q = a[e], b[e]
        out.append(bool(np.count_nonzero(x < (q[:, 0] - p[:, 0]) * (y - p[:, 1]) / (q[:, 1] - p[:, 1]) + p[:, 0]) & 1))
    return out


def raster(poly, xs, ys):
    """Even-odd mask of one outline over the grid xs by ys (row by row, quick for outlines with many corners)."""
    h, w = len(ys), len(xs)
    flips = np.zeros((h, w + 1), np.int32)
    a = np.asarray(poly, float)
    b = np.roll(a, -1, axis=0)
    step = xs[1] - xs[0] if w > 1 else 1.0
    ylo, yhi = np.minimum(a[:, 1], b[:, 1]), np.maximum(a[:, 1], b[:, 1])
    for i in np.nonzero((yhi > ys[0]) & (ylo <= ys[-1]) & (ylo != yhi))[0]:
        r0, r1 = np.searchsorted(ys, (ylo[i], yhi[i]), "left")       # rows with ylo <= y < yhi
        if r1 <= r0:
            continue
        y = ys[r0:r1]
        xc = (b[i, 0] - a[i, 0]) * (y - a[i, 1]) / (b[i, 1] - a[i, 1]) + a[i, 0]
        col = np.clip(np.ceil((xc - xs[0]) / step), 0, w).astype(int)          # the cells left of the crossing flip
        rows = np.arange(r0, r1)
        flips[rows, 0] += 1
        flips[rows, col] += 1
    return (np.cumsum(flips, axis=1)[:, :w] & 1).astype(bool)


class Item:
    """One piece of copper, or an obstacle: pad, trk, via, hole, gfx, area or edge. Lengths in mm."""
    __slots__ = ("kind", "net", "lay", "x1", "y1", "x2", "y2", "r", "poly", "drill", "hard", "ref", "clr", "bb",
                 "patch", "short", "smd", "key", "novia", "notrk", "isl")

    def __init__(self, kind, net, lay, **k):
        self.kind, self.net, self.lay = kind, net, frozenset(lay)
        self.poly = self.ref = self.patch = self.clr = self.key = None
        self.drill = self.r = self.short = 0.0
        self.x1 = self.y1 = self.x2 = self.y2 = 0.0
        self.hard = self.novia = self.notrk = True
        self.smd = False
        self.isl = None                # the filled islands of its net it touches
        for a, v in k.items():
            setattr(self, a, v)
        if self.poly is not None:
            xs, ys = [p[0] for p in self.poly], [p[1] for p in self.poly]
            self.bb = (min(xs), min(ys), max(xs), max(ys))
        else:
            self.bb = (min(self.x1, self.x2) - self.r, min(self.y1, self.y2) - self.r,
                       max(self.x1, self.x2) + self.r, max(self.y1, self.y2) + self.r)

    def dist(self, X, Y):
        """Signed distance to the copper (negative inside)."""
        if self.poly is None:
            return seg_dist(X, Y, self.x1, self.y1, self.x2, self.y2) - self.r
        d, a = None, self.poly[-1]
        for b in self.poly:
            s = seg_dist(X, Y, a[0], a[1], b[0], b[1])
            d = s if d is None else np.minimum(d, s)
            a = b
        return np.where(in_poly(X, Y, self.poly), -d, d)

    def has(self, x, y, depth=0.001):
        return self.bb[0] <= x <= self.bb[2] and self.bb[1] <= y <= self.bb[3] and \
            float(self.dist(np.array([x]), np.array([y]))[0]) <= -depth


def overlap(a, b, gap=0.0):
    return a[0] - gap <= b[2] and a[2] + gap >= b[0] and a[1] - gap <= b[3] and a[3] + gap >= b[1]


class Finisher:
    def __init__(self, path, req):
        import engine_kicad
        self.pcbnew, self.b = pcbnew, b = engine_kicad.load(path)      # its loader: no message box that waits
        self.req = req
        self.nets = list(req["nets"])
        self.frozen = set(req.get("frozen") or [])
        self.max_cells = MAX_CELLS
        self.vip = bool(req.get("via_in_pad"))
        self.ds = ds = b.GetDesignSettings()
        self.ns = ds.m_NetSettings
        self.mm = mm = pcbnew.ToMM
        self.lids = list(b.GetEnabledLayers().CuStack())
        planes = set(req.get("planes") or {})
        self.rl = [i for i, l in enumerate(self.lids)
                   if b.GetLayerName(l) not in planes and b.GetStandardLayerName(l) not in planes]
        self.h2h = mm(ds.m_HoleToHoleMin)
        self.holeclr = mm(getattr(ds, "m_HoleClearance", 0) or 0)
        self.edgeclr = mm(ds.m_CopperEdgeClearance)
        self.minw = mm(ds.m_TrackMinWidth)
        self.sizes = engine_kicad.load_sizes({"sizes_file": req.get("sizes_file") or ""})
        self.rules = {}
        bb = b.GetBoardEdgesBoundingBox()
        self.x0, self.y0 = mm(bb.GetLeft()) - 0.5, mm(bb.GetTop()) - 0.5
        self.W = int((mm(bb.GetWidth()) + 1.0) / P) + 2
        self.H = int((mm(bb.GetHeight()) + 1.0) / P) + 2
        self.items, self.by_net, self.buckets = {}, {}, {}
        self.nid = 0
        self.patched = 0
        self.islands = {}              # net -> [(layer index, outline, its box, keys of the items it touches)]
        self.stiff = {}                # net -> joined parts as KiCad told, for the nets our geometry cannot follow
        self.joined = {}               # net -> joined parts, until its copper changes
        self.deadline = time.monotonic() + 3600
        self.load_items()

    # ---------------------------------------------------------------- rules
    def rule(self, net):
        if net not in self.rules:
            nc, ds, mm = self.ns.GetEffectiveNetClass(net), self.ds, self.mm
            w, vd, vh = mm(nc.GetTrackWidth()), mm(nc.GetViaDiameter()), mm(nc.GetViaDrill())
            got = [v for v in (self.sizes.get(net) or {}).values() if v]
            if got:                                   # the project's custom rules, resolved by the engine
                w = max([w] + [v[0] for v in got if v[0]])
                vd = max([vd] + [v[1] for v in got if len(v) > 1 and v[1]])
                vh = max([vh] + [v[2] for v in got if len(v) > 2 and v[2]])
            self.rules[net] = {"w": max(w, self.minw), "c": mm(max(nc.GetClearance(), ds.m_MinClearance)),
                               "v": max(vd, mm(ds.m_ViasMinSize)), "d": max(vh, mm(ds.m_MinThroughDrill))}
        return self.rules[net]

    # ---------------------------------------------------------------- items
    @staticmethod
    def squares(bb, g=2.0):
        for i in range(int(bb[0] // g), int(bb[2] // g) + 1):
            for j in range(int(bb[1] // g), int(bb[3] // g) + 1):
                yield i, j

    def put(self, it):
        self.items[it.key] = it
        self.joined.pop(it.net, None)
        if it.net:
            self.by_net.setdefault(it.net, set()).add(it.key)
        for c in self.squares(it.bb):
            self.buckets.setdefault(c, set()).add(it.key)

    def add(self, it):
        self.nid += 1
        it.key = self.nid
        self.put(it)
        return it

    def drop(self, it):
        self.items.pop(it.key, None)
        self.joined.pop(it.net, None)
        self.by_net.get(it.net, set()).discard(it.key)
        for c in self.squares(it.bb):
            self.buckets.get(c, set()).discard(it.key)

    def near(self, bb):
        out = set()
        for c in self.squares(bb):
            out |= self.buckets.get(c, set())
        return [self.items[k] for k in sorted(out) if overlap(self.items[k].bb, bb)]

    # ---------------------------------------------------------------- the board read once
    def polys(self, ps):
        mm, out = self.mm, []
        for i in range(ps.OutlineCount()):
            o = ps.Outline(i)
            pts = [(mm(o.CPoint(k).x), mm(o.CPoint(k).y)) for k in range(o.PointCount())]
            if len(pts) > 2:
                out.append(pts)
        return out

    def shape(self, item, lid):
        ps = self.pcbnew.SHAPE_POLY_SET()
        item.TransformShapeToPolygon(ps, lid, 0, 5000, self.pcbnew.ERROR_OUTSIDE)
        return self.polys(ps)

    def load_items(self):
        b, mm, pcbnew = self.b, self.mm, self.pcbnew
        every = range(len(self.lids))
        can_rip = set(self.nets) - self.frozen - set(self.req.get("add_only") or [])
        self.zone_nets = {z.GetNetname() for z in b.Zones() if not z.GetIsRuleArea() and z.GetNetname()}
        uid = {}
        for fp in b.GetFootprints():
            for p in fp.Pads():
                c, dr = p.GetPosition(), p.GetDrillSize()
                x, y, drill = mm(c.x), mm(c.y), mm(max(dr.x, dr.y))
                lay = [i for i in every if p.IsOnLayer(self.lids[i])]
                npth = p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH
                if lay and not npth:
                    for k, poly in enumerate(self.shape(p, self.lids[lay[0]])):
                        it = self.add(Item("pad", p.GetNetname(), lay, poly=poly, x1=x, y1=y, x2=x, y2=y, ref=p,
                                           drill=drill if k == 0 else 0.0, smd=drill == 0,
                                           short=mm(min(p.GetSize().x, p.GetSize().y))))
                        uid.setdefault(p.m_Uuid.AsString(), it.key)
                elif lay:                             # copper around an unplated hole belongs to no net
                    for lid in lay:
                        for poly in self.shape(p, self.lids[lid]):
                            self.add(Item("area", "", [lid], poly=poly))
                if drill:                             # the hole cuts every layer
                    self.add(Item("hole", "" if npth else p.GetNetname(), every, x1=x, y1=y, x2=x, y2=y,
                                  r=drill / 2, drill=drill if npth else 0.0, clr=self.holeclr))
            for g in fp.GraphicalItems():
                self.graphic(g)
        for g in b.GetDrawings():
            self.graphic(g)
        for t in b.GetTracks():
            n = t.GetNetname()
            it = self.add(self.track_item(t, t.IsLocked() or n not in can_rip))
            uid[t.m_Uuid.AsString()] = it.key
        o = pcbnew.SHAPE_POLY_SET()
        b.GetBoardPolygonOutlines(o, True)
        for i in range(o.OutlineCount()):
            for line in [o.Outline(i)] + [o.Hole(i, k) for k in range(o.HoleCount(i))]:
                pts = [(mm(line.CPoint(k).x), mm(line.CPoint(k).y)) for k in range(line.PointCount())]
                for p, q in zip(pts, pts[1:] + pts[:1]):
                    self.add(Item("edge", "", every, x1=p[0], y1=p[1], x2=q[0], y2=q[1], clr=self.edgeclr))
        for z in list(b.Zones()) + [z for fp in b.GetFootprints() for z in fp.Zones()]:
            lay = [i for i in every if z.IsOnLayer(self.lids[i])]
            if z.GetIsRuleArea():
                if z.GetDoNotAllowTracks() or z.GetDoNotAllowVias():
                    for poly in self.polys(z.Outline()):
                        self.add(Item("area", "", lay, poly=poly, clr=0.0, novia=z.GetDoNotAllowVias(),
                                      notrk=z.GetDoNotAllowTracks()))
                continue
            if z.GetNetname():
                for i in lay:
                    for poly in self.polys(z.GetFilledPolysList(self.lids[i])):
                        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
                        box = (min(xs), min(ys), max(xs), max(ys))
                        self.islands.setdefault(z.GetNetname(), []).append((i, poly, box))
        for n in self.zone_nets:
            its = [self.items[k] for k in sorted(self.by_net.get(n, ())) if self.items[k].kind != "hole"]
            for it in its:
                it.isl = set()
            for idx, (l, poly, box) in enumerate(self.islands.get(n, [])):
                on = [it for it in its if l in it.lay and overlap(it.bb, box)]
                pts = [(it, x, y) for it in on for x, y in self.probes(it)]
                if pts:
                    ok = in_poly(np.array([p[1] for p in pts]), np.array([p[2] for p in pts]), poly)
                    for (it, _x, _y), yes in zip(pts, ok):
                        if yes:
                            it.isl.add(idx)
        # what is joined already: worked out from the geometry, and compared with KiCad's own connectivity for the
        # nets with pours. Where the two differ KiCad's answer is used, and that net's copper is never ripped up.
        b.BuildConnectivity()
        conn = b.GetConnectivity()
        for n in self.zone_nets & set(self.by_net):
            uf = {k: k for k in self.by_net[n] if self.items[k].ref is not None}
            done = set()
            for k in sorted(uf):
                if k in done:
                    continue
                for c in conn.GetConnectedItems(self.items[k].ref):
                    j = uid.get(c.m_Uuid.AsString())
                    if j in uf:
                        self.join(uf, k, j)
                        done.add(j)

            def parts(u):
                got = {}
                for k in u:
                    if k in self.items and self.items[k].kind == "pad":
                        got.setdefault(self.find(u, k), set()).add(k)
                return {frozenset(v) for v in got.values()}
            if parts(uf) != parts(self.unions(n)):
                self.stiff[n] = uf
                for k in self.by_net[n]:
                    self.items[k].hard = True

    def graphic(self, g):
        # an opening drawn in the solder mask (a logo) bares the copper under it: no other net's copper goes there
        for mask, i in ((self.pcbnew.F_Mask, 0), (self.pcbnew.B_Mask, len(self.lids) - 1)):
            if g.IsOnLayer(mask):
                try:
                    for poly in self.shape(g, mask):
                        self.add(Item("area", "", [i], poly=poly, clr=0.01))
                except Exception:
                    pass
        lay = [i for i, l in enumerate(self.lids) if g.IsOnLayer(l)]
        if not lay:
            return
        try:
            for poly in self.shape(g, self.lids[lay[0]]):
                self.add(Item("gfx", "", lay, poly=poly))
        except Exception:
            pass                                      # no copper shape to be had; the DRC after this sees it

    def track_item(self, t, hard):
        mm, pcbnew = self.mm, self.pcbnew
        if t.Type() == pcbnew.PCB_VIA_T:
            c = t.GetPosition()
            return Item("via", t.GetNetname(), [i for i, l in enumerate(self.lids) if t.IsOnLayer(l)], x1=mm(c.x),
                        y1=mm(c.y), x2=mm(c.x), y2=mm(c.y), r=mm(t.GetWidth(t.TopLayer())) / 2,
                        drill=mm(t.GetDrillValue()), hard=hard, ref=t)
        s, e, lay = t.GetStart(), t.GetEnd(), [self.lids.index(t.GetLayer())]
        ends = {"x1": mm(s.x), "y1": mm(s.y), "x2": mm(e.x), "y2": mm(e.y)}
        if t.Type() == pcbnew.PCB_ARC_T:
            poly = max(self.shape(t, t.GetLayer()), key=len)
            return Item("trk", t.GetNetname(), lay, poly=poly, hard=True, ref=t, **ends)
        return Item("trk", t.GetNetname(), lay, r=mm(t.GetWidth()) / 2, hard=hard, ref=t, **ends)

    @staticmethod
    def probes(it):
        """Points of an item that tell whether a filled pour touches it (a thermal spoke reaches into its pad)."""
        if it.kind != "pad":
            return [(it.x1, it.y1), (it.x2, it.y2)]
        w, h = (it.bb[2] - it.bb[0]) * 0.35, (it.bb[3] - it.bb[1]) * 0.35
        return [(it.x1 + fx * w, it.y1 + fy * h) for fx, fy in (
            (0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (.7, .7), (-.7, .7), (.7, -.7), (-.7, -.7))]

    def find_islands(self, it):
        it.isl = {i for i, (l, poly, bb) in enumerate(self.islands.get(it.net, []))
                  if l in it.lay and overlap(it.bb, bb) and any(poly_hits(*zip(*self.probes(it)), poly))}

    # ---------------------------------------------------------------- what is joined
    @staticmethod
    def find(uf, k):
        while uf[k] != k:
            uf[k] = uf[uf[k]]
            k = uf[k]
        return k

    def join(self, uf, a, b):
        a, b = self.find(uf, a), self.find(uf, b)
        if a != b:
            uf[max(a, b)] = min(a, b)

    @staticmethod
    def touch(a, b):
        """Does the copper of the two overlap on a shared layer? (KiCad joins items whose shapes collide.)"""
        if not a.lay & b.lay or not overlap(a.bb, b.bb):
            return False
        if a.poly is not None and b.poly is None:
            a, b = b, a
        if a.poly is not None:                         # two pads: a corner of one in the other is enough here
            return any(q.has(x, y) for p, q in ((a, b), (b, a)) for x, y in [(p.x1, p.y1)] + list(p.poly))
        n = max(2, int(math.hypot(a.x2 - a.x1, a.y2 - a.y1) / 0.05) + 1)
        return float(b.dist(np.linspace(a.x1, a.x2, n), np.linspace(a.y1, a.y2, n)).min()) < a.r - 0.001

    def unions(self, net):
        """{item key or ("pour", island): its parent} of what the net's copper joins."""
        if net in self.stiff:
            return self.stiff[net]
        if net in self.joined:
            return self.joined[net]
        keys = sorted(k for k in self.by_net.get(net, ()) if self.items[k].kind != "hole")
        uf, pads, pours = {k: k for k in keys}, {}, {}
        for k in keys:                                # the pads of one part with the same number are one node
            it = self.items[k]
            if it.kind == "pad":
                n = (it.ref.GetParentFootprint().GetReference(), it.ref.GetNumber())
                if n in pads:
                    self.join(uf, pads[n], k)
                pads.setdefault(n, k)
            for i in it.isl or ():
                if i in pours:
                    self.join(uf, pours[i], k)
                pours.setdefault(i, k)
        for k in keys:
            a = self.items[k]
            for o in self.near(a.bb):
                if o.key > k and o.key in uf and self.find(uf, k) != self.find(uf, o.key) and self.touch(a, o):
                    self.join(uf, k, o.key)
        self.joined[net] = uf
        return uf

    def clusters(self, net):
        """The net's separate parts that hold a pad, as lists of items, smallest first."""
        uf, groups = self.unions(net), {}
        for k in uf:
            if k in self.items:
                groups.setdefault(self.find(uf, k), []).append(self.items[k])
        return sorted((g for g in groups.values() if any(i.kind == "pad" for i in g)),
                      key=lambda g: (len(g), min(i.key for i in g)))

    def opens(self, net):
        return max(0, len(self.clusters(net)) - 1)

    # ---------------------------------------------------------------- one search
    def patch(self, it, R):
        """(column, row, distances) around an item on the board grid; kept for the next search."""
        if it.patch is None or it.patch[3] < R:
            ix0, iy0 = max(0, int((it.bb[0] - R - self.x0) / P)), max(0, int((it.bb[1] - R - self.y0) / P))
            ix1 = min(self.W, int((it.bb[2] + R - self.x0) / P) + 2)
            iy1 = min(self.H, int((it.bb[3] + R - self.y0) / P) + 2)
            if ix1 <= ix0 or iy1 <= iy0:
                it.patch = (0, 0, np.zeros((0, 0), np.float32), R)
            else:
                X, Y = np.meshgrid(self.x0 + np.arange(ix0, ix1) * P, self.y0 + np.arange(iy0, iy1) * P)
                it.patch = (ix0, iy0, it.dist(X, Y).astype(np.float32), R)
            self.patched += it.patch[2].size
            if self.patched > PATCH_CELLS:
                for o in self.items.values():
                    if o is not it:
                        o.patch = None
                self.patched = it.patch[2].size
        return it.patch[:3]

    @staticmethod
    def lower(arr, win, patch, minus):
        """arr = min(arr, patch - minus) where the patch overlaps the window."""
        px, py, d = patch
        a0, b0 = max(px, win[0]), max(py, win[1])
        a1, b1 = min(px + d.shape[1], win[2]), min(py + d.shape[0], win[3])
        if a1 > a0 and b1 > b0:
            v = arr[b0 - win[1]:b1 - win[1], a0 - win[0]:a1 - win[0]]
            np.minimum(v, d[b0 - py:b1 - py, a0 - px:a1 - px] - minus, out=v)

    def drill_patch(self, it, win):
        R = it.drill / 2 + 1.5
        ix0, iy0 = max(win[0], int((it.x1 - R - self.x0) / P)), max(win[1], int((it.y1 - R - self.y0) / P))
        ix1 = min(win[2], int((it.x1 + R - self.x0) / P) + 2)
        iy1 = min(win[3], int((it.y1 + R - self.y0) / P) + 2)
        if ix1 <= ix0 or iy1 <= iy0:
            return 0, 0, np.zeros((0, 0), np.float32)
        X, Y = np.meshgrid(self.x0 + np.arange(ix0, ix1) * P, self.y0 + np.arange(iy0, iy1) * P)
        return ix0, iy0, (np.hypot(X - it.x1, Y - it.y1) - it.drill / 2).astype(np.float32)

    def fields(self, net, win, rip):
        """The room around every grid cell, clearance already taken off: per routing layer (copper that stays, and
        copper that may be ripped up) and for a via's centre (the same two)."""
        r = self.rule(net)
        shape = (win[3] - win[1], win[2] - win[0])
        near_c = max([r["c"], self.edgeclr, self.holeclr] + [v["c"] for v in self.rules.values()])
        need = max(r["w"], r["v"]) / 2
        R, far = near_c + need + 3 * P, need + 2 * P
        hard = {l: np.full(shape, far, np.float32) for l in self.rl}
        soft = {l: np.full(shape, far, np.float32) for l in self.rl} if rip else None
        vhard = np.full(shape, far, np.float32)
        vsoft = np.full(shape, far, np.float32) if rip else None
        bb = (self.x0 + win[0] * P - R, self.y0 + win[1] * P - R, self.x0 + win[2] * P + R, self.y0 + win[3] * P + R)
        for it in self.near(bb):
            own = bool(it.net) and it.net == net
            may = rip and not it.hard and not own
            if it.drill:                              # hole to hole, also on the own net
                self.lower(vsoft if may else vhard, win, self.drill_patch(it, win), self.h2h + r["d"] / 2 - r["v"] / 2)
            if own:
                if it.kind == "pad" and it.smd and not self.vip:
                    self.lower(vhard, win, self.patch(it, R), 0.0)        # no via in the own pad
                continue
            c = it.clr if it.clr is not None else max(r["c"], self.rule(it.net)["c"] if it.net else 0.0)
            p = self.patch(it, R)
            if it.notrk:
                for l in it.lay:
                    if l in hard:
                        self.lower(soft[l] if may else hard[l], win, p, c)
            if it.novia:
                self.lower(vsoft if may else vhard, win, p, c)
        return hard, soft, vhard, vsoft

    def ends(self, net, items, win, free, viaok, rip):
        """Where a track may begin on these items: {(routing layer index, column, row): None or a stub (start x, y,
        end x, y, width, length, rips)} in mm: a straight piece from inside a pad, off the grid."""
        w, h = win[2] - win[0], win[3] - win[1]
        box = (self.x0 + win[0] * P, self.y0 + win[1] * P, self.x0 + win[2] * P, self.y0 + win[3] * P)
        out, stubs, tight = {}, {}, []
        for it in items:
            lays = [l for l in it.lay if l in self.rl]
            if not lays or not overlap(it.bb, box):
                continue
            px, py, d = self.patch(it, 0.3)
            rows, cols = np.nonzero(d <= -0.02)
            rows, cols = rows + py - win[1], cols + px - win[0]
            ok = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
            rows, cols = rows[ok], cols[ok]
            got = 0
            for l in lays:
                li = self.rl.index(l)
                good = free[li][rows, cols]
                got += int(good.sum())
                for cx, cy in zip(cols[good].tolist(), rows[good].tolist()):
                    out[(li, cx, cy)] = None
            if it.kind == "pad" and not got:
                tight.append(it)
        mid = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        tight.sort(key=lambda i: math.hypot(i.x1 - mid[0], i.y1 - mid[1]))
        for it in tight[:MAX_TIGHT]:
            for l in it.lay:
                if l in self.rl:
                    self.stubs(net, it, l, win, free, viaok, rip, stubs)
        for k, v in stubs.items():
            out.setdefault(k, v)
        return out

    def stubs(self, net, pad, l, win, free, viaok, rip, out):
        """Straight ways out of a pad too tight for the grid: exactly along the pad's middle, as wide as the net
        class asks or as the pad is (then at most 2 mm long, engine_kicad.neck_down)."""
        r, li = self.rule(net), self.rl.index(l)
        width = min(r["w"], pad.short)
        if width < self.minw - 1e-6:
            return
        n = int(NECK_MM / P) + 1
        t = np.arange(n) * P
        dirs = np.array([(dx / math.hypot(dx, dy), dy / math.hypot(dx, dy)) for dx, dy in DIRS])
        X, Y = pad.x1 + dirs[:, :1] * t, pad.y1 + dirs[:, 1:] * t
        room, soft = np.full(X.shape, 9.0), np.full(X.shape, 9.0)
        far = NECK_MM + 1.0
        for o in self.near((pad.x1 - far, pad.y1 - far, pad.x1 + far, pad.y1 + far)):
            if l not in o.lay or not o.notrk or (o.net and o.net == net):
                continue
            c = o.clr if o.clr is not None else max(r["c"], self.rule(o.net)["c"] if o.net else 0.0)
            v = soft if rip and not o.hard else room
            np.minimum(v, o.dist(X, Y) - c, out=v)
        inside = pad.dist(X, Y) <= -0.01
        w, h = win[2] - win[0], win[3] - win[1]
        for i in range(len(DIRS)):
            start = 0
            while start + 2 < n and inside[i, start + 2]:
                start += 1
            rips = False
            for k in range(start, n):
                if room[i, k] < width / 2 - 0.0004:
                    break
                rips |= soft[i, k] < width / 2 - 0.0004
                x, y = float(X[i, k]), float(Y[i, k])
                cx, cy = int(round((x - self.x0) / P)) - win[0], int(round((y - self.y0) / P)) - win[1]
                if not (0 <= cx < w and 0 <= cy < h) or not (
                        viaok[cy, cx] or (free[li][cy, cx] and room[i, k] >= r["w"] / 2 - 0.0004)):
                    continue
                size = (k - start) * P + (2.0 if rips else 0.0)
                if (li, cx, cy) not in out or out[(li, cx, cy)][5] > size:
                    out[(li, cx, cy)] = (float(X[i, start]), float(Y[i, start]), x, y, width, size)

    def plane_masks(self, net, win, skip):
        """{layer index: cells inside one of the net's filled pours that is not part of the cluster SKIP yet}."""
        have, out = set().union(*[i.isl or () for i in skip]), {}
        others = {i for k in self.by_net.get(net, ()) for i in self.items[k].isl or ()} - have
        # an inner plane counts from the start: its first via joins nothing yet, the second one joins both
        others |= {i for i, isl in enumerate(self.islands.get(net, [])) if isl[0] not in self.rl} - have
        xs, ys = self.x0 + np.arange(win[0], win[2]) * P, self.y0 + np.arange(win[1], win[3]) * P
        for i, (l, poly, bb) in enumerate(self.islands.get(net, [])):
            if i in others and overlap(bb, (xs[0], ys[0], xs[-1], ys[-1])):
                m = raster(poly, xs, ys)
                out[l] = out[l] | m if l in out else m
        return out

    @staticmethod
    def gap(a, b):
        """The box between the closest items of two clusters."""
        A = np.array([[(i.bb[0] + i.bb[2]) / 2, (i.bb[1] + i.bb[3]) / 2] for i in a])
        B = np.array([[(i.bb[0] + i.bb[2]) / 2, (i.bb[1] + i.bb[3]) / 2] for i in b])
        best, at = 1e18, (0, 0)
        for i, p in enumerate(A):
            d = ((B - p) ** 2).sum(1)
            j = int(d.argmin())
            if d[j] < best:
                best, at = d[j], (i, j)
        p, q = A[at[0]], B[at[1]]
        return min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])

    def route(self, net, src, dst, rip, history=None):
        """One connection from the cluster SRC to anything in DST: (path, "") or (None, why not)."""
        g, why, last = self.gap(src, dst), "no path", None
        for m, step in TRIES:
            if time.monotonic() > self.deadline:
                return None, "time"
            win = (max(0, int((g[0] - m - self.x0) / P)), max(0, int((g[1] - m - self.y0) / P)),
                   min(self.W, int((g[2] + m - self.x0) / P) + 2), min(self.H, int((g[3] + m - self.y0) / P) + 2))
            if (win, step) == last:
                break
            last = (win, step)
            if (win[2] - win[0]) * (win[3] - win[1]) * len(self.rl) > self.max_cells:
                return None, "window too big"
            got, why = self.search(net, src, dst, win, rip, history, step)
            if got or why == "time":
                return got, why
        return None, why

    def search(self, net, src, dst, win, rip, history, step=1):
        r, rl, nl = self.rule(net), self.rl, len(self.rl)
        hard, soft, vhard, vsoft = self.fields(net, win, rip)
        W, H, half = win[2] - win[0], win[3] - win[1], r["w"] / 2 + EPS
        N = W * H
        free = [hard[l] >= half for l in rl]
        viaok = vhard >= r["v"] / 2 + EPS
        S = self.ends(net, src, win, free, viaok, rip)
        if not S:
            return None, "no way out of the pad"
        G = self.ends(net, dst, win, free, viaok, rip)
        masks = self.plane_masks(net, win, src)
        into = np.zeros((H, W), bool)                  # cells where a via lands in the net's own plane or pour
        for l, m in masks.items():
            into |= m
            if l in hard:                              # a pour on a routing layer is reached by a track as well
                li = rl.index(l)
                for cy, cx in np.argwhere(m & free[li]).tolist():
                    G.setdefault((li, cx, cy), None)
        into &= viaok
        has_plane = bool(into.any())
        if not G and not has_plane:
            return None, "no path"
        okb = bytearray(b"".join(f.astype(np.uint8).tobytes() for f in free))
        pen = vpen = None
        if rip:
            pa = np.concatenate([np.where(soft[l] >= half, 0, SOFT).ravel() for l in rl]).astype(np.int32)
            for (gl, gx, gy), v in (history or {}).items():
                if gl in rl and win[0] <= gx < win[2] and win[1] <= gy < win[3]:
                    pa[rl.index(gl) * N + (gy - win[1]) * W + gx - win[0]] += v
            pen = bytearray(np.minimum(pa, 255).astype(np.uint8).tobytes())
            vpen = bytearray(np.where(vsoft >= r["v"] / 2 + EPS, 0, 1).astype(np.uint8).tobytes())
        vok, pl = bytearray(viaok.astype(np.uint8).tobytes()), bytearray(into.astype(np.uint8).tobytes())
        goal = {li * N + cy * W + cx: st for (li, cx, cy), st in G.items()}
        bx0, bx1, by0, by1 = 0, W, 0, H
        if not has_plane:
            gx, gy = [k % N % W for k in goal], [k % N // W for k in goal]
            bx0, bx1, by0, by1 = min(gx), max(gx), min(gy), max(gy)

        def hh(x, y):
            dx = bx0 - x if x < bx0 else (x - bx1 if x > bx1 else 0)
            dy = by0 - y if y < by0 else (y - by1 if y > by1 else 0)
            return (13 * dx + 5 * dy) if dx > dy else (13 * dy + 5 * dx)        # a little greedy: quicker
        best, came, q = {}, {}, []
        for (li, cx, cy), st in S.items():
            if step > 1 and (cx % step or cy % step):      # every other cell only: four times fewer to look at
                continue
            k, c = li * N + cy * W + cx, 0 if st is None else int(st[5] / P * 11) + 5
            best[k] = c
            q.append((c + hh(cx, cy), c, k, 8))
        heapq.heapify(q)
        steps = [(dx * step, dy * step, dy * W + dx, 14 if dx and dy else 10) for dx, dy in DIRS]
        pops, end, down = 0, None, False
        while q:
            _f, c, k, d = heapq.heappop(q)
            if k < 0:                                  # a via into the plane
                end, down = -1 - k, True
                break
            if c > best.get(k, 1 << 60):
                continue
            if k in goal:
                end = k
                break
            pops += 1
            if pops > MAX_POPS * (3 if step > 1 else 1):
                return None, "limit"
            if not pops & 0x3FFF and time.monotonic() > self.deadline:
                return None, "time"
            li, rem = divmod(k, N)
            y, x = divmod(rem, W)
            if okb[k]:
                for nd, (dx, dy, off, cost) in enumerate(steps):
                    if d != 8 and 2 < (nd - d) % 8 < 6:            # never sharper than a right angle
                        continue
                    nx, ny = x + dx, y + dy
                    if not (0 <= nx < W and 0 <= ny < H):
                        continue
                    j = k + off
                    if not okb[j]:
                        continue
                    nc = c + cost + (0 if d == 8 or nd == d else 3) + (pen[j] if pen else 0)
                    if step > 1:
                        j += off
                        if not okb[j]:
                            continue
                        nc += cost + (pen[j] if pen else 0)
                    if nc < best.get(j, 1 << 60):
                        best[j] = nc
                        came[j] = k
                        heapq.heappush(q, (nc + hh(nx, ny), nc, j, nd))
            if vok[rem]:
                nc = c + VIA_COST + (SOFT * 12 if vpen and vpen[rem] else 0)
                if pl[rem]:
                    heapq.heappush(q, (nc, nc, -1 - k, 8))
                for lj in range(nl):
                    j = lj * N + rem
                    if lj != li and (okb[j] or j in goal) and nc < best.get(j, 1 << 60):
                        best[j] = nc
                        came[j] = k
                        heapq.heappush(q, (nc + hh(x, y), nc, j, 8))
        if end is None:
            return None, "no path"
        cells = [end]
        while cells[-1] in came:
            cells.append(came[cells[-1]])
        cells.reverse()
        pts = [(k // N, k % N % W, k % N // W) for k in cells]
        res = {"pts": [(rl[a], bx + win[0], by + win[1]) for a, bx, by in pts], "down": down, "stubs": []}
        for st, (a, bx, by) in ((S.get(pts[0]), pts[0]), (None if down else goal.get(end), pts[-1])):
            if st is not None:
                res["stubs"].append((rl[a], st, (bx + win[0], by + win[1])))
        return res, ""

    # ---------------------------------------------------------------- copper of a path
    def lay_path(self, net, path):
        """Adds the path's tracks and vias; returns them."""
        r, out, pts = self.rule(net), [], path["pts"]

        def line(l, x1, y1, x2, y2, w):
            if math.hypot(x2 - x1, y2 - y1) > 1e-5:
                out.append(self.add(Item("trk", net, [l], x1=x1, y1=y1, x2=x2, y2=y2, r=w / 2,
                                         hard=net in self.stiff)))

        def trk(l, a, b, w):
            line(l, self.x0 + a[0] * P, self.y0 + a[1] * P, self.x0 + b[0] * P, self.y0 + b[1] * P, w)

        def via(p):
            x, y = self.x0 + p[0] * P, self.y0 + p[1] * P
            out.append(self.add(Item("via", net, range(len(self.lids)), x1=x, y1=y, x2=x, y2=y, r=r["v"] / 2,
                                     drill=r["d"], hard=net in self.stiff)))
        for l, (ax, ay, bx, by, w, _len), cell in path["stubs"]:
            line(l, ax, ay, bx, by, w)
            # the last hundredths from the stub's end to the grid (inside the via when the path goes on with one)
            line(l, bx, by, self.x0 + cell[0] * P, self.y0 + cell[1] * P, r["w"])
        start = 0
        for i in range(1, len(pts) + 1):
            if i < len(pts) and pts[i][0] == pts[start][0]:
                continue
            run = [p[1:] for p in pts[start:i]]
            a = run[0]
            for j in range(1, len(run)):
                if j == len(run) - 1 or (run[j + 1][0] - run[j][0], run[j + 1][1] - run[j][1]) != \
                        (run[j][0] - run[j - 1][0], run[j][1] - run[j - 1][1]):
                    trk(pts[start][0], a, run[j], r["w"])
                    a = run[j]
            if i < len(pts):
                via(pts[i][1:])
            start = i
        if path["down"]:
            via(pts[-1][1:])
        if net in self.islands:
            for it in out:
                self.find_islands(it)
        return out

    def clashes(self, net, new):
        """Other nets' copper that may be ripped up and lies closer to the new copper than the clearance."""
        bad = {}
        for a in new:
            for it in self.near((a.bb[0] - 1, a.bb[1] - 1, a.bb[2] + 1, a.bb[3] + 1)):
                if it.net == net or it.hard or not it.lay & a.lay:
                    continue
                c = max(self.rule(net)["c"], self.rule(it.net)["c"])
                n = max(2, int(math.hypot(a.x2 - a.x1, a.y2 - a.y1) / P) + 1)
                d = float(it.dist(np.linspace(a.x1, a.x2, n), np.linspace(a.y1, a.y2, n)).min()) - a.r
                holes = a.drill and it.drill and \
                    math.hypot(a.x1 - it.x1, a.y1 - it.y1) < a.drill / 2 + it.drill / 2 + self.h2h
                if d < c - 1e-4 or holes:
                    bad[it.key] = it
        return list(bad.values())

    def prune(self, net):
        """Removes what a rip-up left dangling: tracks with a loose end, vias with fewer than two joins."""
        gone = []
        while True:
            its = [self.items[k] for k in self.by_net.get(net, ()) if self.items[k].kind in ("trk", "via", "pad")]
            cut = []
            for a in its:
                if a.kind == "pad" or a.hard:
                    continue
                for x, y in {(a.x1, a.y1), (a.x2, a.y2)}:
                    end = np.array([x]), np.array([y])
                    n = sum(1 for o in its if o is not a and o.lay & a.lay and overlap(o.bb, a.bb) and
                            float(o.dist(*end)[0]) < a.r - 0.001)
                    n += len(a.isl or ())
                    if n < (1 if a.kind == "trk" else 2):
                        cut.append(a)
                        break
            if not cut:
                return gone
            for a in cut:
                self.drop(a)
            gone += cut

    # ---------------------------------------------------------------- the passes
    def connect(self, net, rip, log, history=None, only=None):
        """Joins this net's parts, one connection at a time (ONLY: just the part holding that item). Returns why
        each part still open is open. LOG collects ("add" | "del", item)."""
        left, skip = [], set()
        while True:
            groups = self.clusters(net)
            if len(groups) < 2:
                return left
            todo = [g for g in (groups[:-1] if only is None else groups) if not skip & {i.key for i in g}
                    and (only is None or any(i.key == only for i in g))]
            if not todo:
                return left
            src = todo[0]
            path, why = self.route(net, src, [i for g in groups if g is not src for i in g], rip, history)
            if path is None:
                skip |= {i.key for i in src}
                left.append(why)
                if why == "time":
                    return left
                continue
            new = self.lay_path(net, path)
            log.extend(("add", i) for i in new)
            if rip:
                for it in self.clashes(net, new):
                    self.drop(it)
                    log.append(("del", it))
                if history is not None and len(history) < 50_000:
                    for p in path["pts"][::2]:
                        history[p] = min(60, history.get(p, 0) + 8)
            if net in self.stiff:
                self.join_new(net, src, groups, new)
            if only is not None:
                return left
            if len(self.clusters(net)) >= len(groups):      # the copper is there but joins nothing: never loop on it
                skip |= {i.key for i in src}
                left.append("down to the plane, nothing else is on it yet" if path["down"] else
                            "the new copper did not join")

    def join_new(self, net, src, groups, new):
        """A stiff net: the new copper joins every part it touches, and the parts its pour belongs to."""
        uf = self.stiff[net]
        for a in new:
            uf[a.key] = a.key
            self.join(uf, src[0].key, a.key)
        for g in groups:
            if g is not src and any(self.touch(a, o) or (a.isl or set()) & (o.isl or set()) for a in new for o in g):
                self.join(uf, src[0].key, g[0].key)

    def undo(self, log):
        for op, it in reversed(log):
            if op == "del":
                self.put(it)
            elif it.key in self.items:
                self.drop(it)

    def span(self, net):
        g = self.clusters(net)
        if len(g) < 2:
            return 0.0
        x = self.gap(g[0], [i for o in g[1:] for i in o])
        return (x[2] - x[0]) + (x[3] - x[1])

    def run(self):
        t0 = time.monotonic()
        stop = t0 + float(self.req.get("seconds", 600))
        todo = [n for n in self.nets if n not in self.frozen and self.by_net.get(n)]
        before = {n: self.opens(n) for n in todo}
        todo = sorted((n for n in todo if before[n]), key=lambda n: (self.span(n), n))
        why, full, trades = {}, [], 0
        # First what fits without moving anything, in windows that are quick to search and for part of the time only:
        # on a full board nearly every long search ends with no path, and moving a track is what helps there.
        rip = self.req.get("rip", True)
        half = t0 + (stop - t0) * (JOIN_SHARE if rip else 1.0)
        self.max_cells = JOIN_CELLS if rip else MAX_CELLS
        for n in todo:
            self.deadline = min(half, time.monotonic() + 60)
            left = self.connect(n, False, full) if time.monotonic() < half else ["time"]
            if left:
                why[n] = left
        first = sum(self.opens(n) for n in todo)
        self.max_cells = MAX_CELLS
        if rip:
            history = {}
            for _round in range(int(self.req.get("rounds", 4))):
                gained = 0
                for n in sorted(why, key=lambda n: (self.span(n), n)):
                    if time.monotonic() > stop:
                        break
                    if not self.opens(n):
                        why.pop(n, None)
                        continue
                    for g in self.clusters(n)[:-1]:
                        pad = min(i.key for i in g if i.kind == "pad")
                        if self.opens(n) and time.monotonic() < stop and self.trade(n, pad, history, stop, full, why):
                            gained += 1
                trades += gained
                if not gained or time.monotonic() > stop:
                    break
        self.save(full)
        touched = set(todo) | set(why)
        return {"ok": True, "before": sum(before.values()), "after_join": first,
                "after": sum(self.opens(n) for n in touched),
                "failed": {n: w for n, w in why.items() if self.opens(n)}, "trades": trades, "changed": bool(full),
                "seconds": round(time.monotonic() - t0, 1)}

    def trade(self, net, pad, history, stop, full, why):
        """Rip-up for the part of NET that holds PAD: its copper goes through others', those are joined again, and so on for a few turns.
        Kept only when the nets touched have fewer open connections in total than before."""
        kept = {n: dict(u) for n, u in self.stiff.items()}
        touched, log, queue, turns = {net: self.opens(net)}, [], [net], 0
        end = min(stop, time.monotonic() + float(self.req.get("trade_seconds", 90)))
        while queue and turns < MAX_TURNS and time.monotonic() < end:
            n = queue.pop(0)
            turns += 1
            self.deadline, mark = end, len(log)
            if turns == 1:
                self.connect(n, True, log, history, pad)
            elif self.connect(n, False, log):          # a displaced net goes around when it can, rips when it cannot
                self.connect(n, True, log, history)
            for o in sorted({it.net for op, it in log[mark:] if op == "del"} - {n}):
                if o not in touched:                   # count it as it was before its copper went
                    back = [it for op, it in log if op == "del" and it.net == o]
                    for it in back:
                        self.put(it)
                    touched[o] = self.opens(o)
                    for it in back:
                        self.drop(it)
                log.extend(("del", it) for it in self.prune(o))
                if o not in queue:
                    queue.append(o)
        if sum(self.opens(n) for n in touched) < sum(touched.values()):
            full += log
            for n in touched:
                if self.opens(n):
                    why.setdefault(n, ["open after a rip-up"])
            return True
        if self.req.get("debug"):
            print("trade lost", net, touched, {n: self.opens(n) for n in touched}, "turns", turns, "queue", queue,
                  round(end - time.monotonic()), flush=True)
        self.undo(log)
        self.stiff.update(kept)
        return False

    def save(self, log):
        """Writes what survived onto the board."""
        pcbnew, b = self.pcbnew, self.b

        def at(x, y):
            return pcbnew.VECTOR2I(int(round(x * 1e6)), int(round(y * 1e6)))
        gone = {it.key: it.ref for op, it in log if op == "del" and it.ref is not None and it.key not in self.items}
        new = {it.key: it for op, it in log if op == "add" and it.key in self.items}
        self.kept_refs = list(gone.values())           # removed items stay referenced (KiCad 10's SWIG)
        for t in self.kept_refs:
            b.Remove(t)
        for it in new.values():
            if it.kind == "via":
                t = pcbnew.PCB_VIA(b)
                t.SetPosition(at(it.x1, it.y1))
                t.SetWidth(int(round(it.r * 2e6)))
                t.SetDrill(int(round(it.drill * 1e6)))
            else:
                t = pcbnew.PCB_TRACK(b)
                t.SetStart(at(it.x1, it.y1))
                t.SetEnd(at(it.x2, it.y2))
                t.SetWidth(int(round(it.r * 2e6)))
                t.SetLayer(self.lids[min(it.lay)])
            t.SetNet(b.FindNet(it.net))
            b.Add(t)


def main(argv):
    import os
    import shutil
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import engine_kicad
    with open(argv[2], encoding="utf-8") as f:
        req = json.load(f)
    for ext in (".kicad_pro", ".kicad_dru"):           # the later rounds read the out board: it needs the rules too
        if os.path.isfile(os.path.splitext(argv[0])[0] + ext):
            shutil.copyfile(os.path.splitext(argv[0])[0] + ext, os.path.splitext(argv[1])[0] + "_round" + ext)
    t0, rounds, src = time.monotonic(), [], argv[0]
    total = float(req.get("seconds", 600))
    best, work = None, os.path.splitext(argv[1])[0] + "_round.kicad_pcb"
    while True:
        # A new track can cut a pour on its layer in two. So the pours are refilled after each round, KiCad counts
        # what is open then, and the next round starts from there. The best round's board is the one kept.
        left = total - (time.monotonic() - t0)
        fin = Finisher(src, dict(req, seconds=left * (0.6 if len(rounds) < MAX_ROUNDS - 1 else 1.0)))
        if best is None:
            best = first = sum(engine_kicad.open_nets(fin.b, fin.pcbnew).values())
            fin.b.Save(argv[1])
        res = fin.run()
        fin.pcbnew.ZONE_FILLER(fin.b).Fill(fin.b.Zones())
        fin.b.Save(work)
        fin.b.BuildConnectivity()
        now = sum(engine_kicad.open_nets(fin.b, fin.pcbnew).values())
        rounds.append({"open": now, **{k: res[k] for k in ("before", "after_join", "after", "trades", "seconds")}})
        if now < best:
            best, failed = now, res["failed"]
            shutil.copyfile(work, argv[1])
        src = work
        if not now or len(rounds) >= MAX_ROUNDS or total - (time.monotonic() - t0) < 10 or not res["changed"]:
            break
    print(json.dumps({"ok": True, "before": first, "after": best, "failed": failed if best < first else res["failed"],
                      "rounds": rounds, "seconds": round(time.monotonic() - t0, 1)}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
