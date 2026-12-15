# -*- coding: utf-8 -*-
"""Motor de geracao de piso tatil (NBR 16537) sobre linhas desenhadas no Revit.

Recebe curvas (linhas/arcos) que representam o eixo do caminho tatil, monta o
grafo de ligacoes, aplica as regras de mudanca de direcao da NBR 16537 e cria
uma placa (Floor) por peca, colada na superficie do piso/topografia existente.
"""
import math

import clr
clr.AddReference("System")
from System.Collections.Generic import List

try:
    from pyrevit import DB
except Exception:
    from Autodesk.Revit import DB


CM = 1.0 / 30.48
TACTILE_PREFIX = u"Piso T\u00e1til"

COLORS = [
    (u"Vermelho", (178, 34, 34)),
    (u"Amarelo", (240, 190, 20)),
    (u"Azul", (30, 80, 170)),
    (u"Cinza", (128, 128, 128)),
    (u"Preto", (30, 30, 30)),
]


class Params(object):
    """Parametros do piso tatil. Medidas em pes (unidade interna do Revit)."""

    def __init__(self):
        self.plate_len = 40 * CM
        self.plate_wid = 40 * CM
        self.lanes = 1
        self.thick = 2.5 * CM
        self.color_name = u"Vermelho"
        self.color = (178, 34, 34)
        self.corner_alert = True
        self.angle_limit = 150.0
        self.junction_alert = True
        self.end_alert = False
        self.corner_factor = 2.0
        self.junction_factor = 3.0
        self.end_factor = 2.0
        self.delete_lines = True

    @property
    def width(self):
        return self.plate_wid * self.lanes

    def size_label(self):
        return u"{}x{}".format(fmt_cm(self.plate_len), fmt_cm(self.plate_wid))


def fmt_cm(v_ft):
    v = round(v_ft / CM, 1)
    if abs(v - round(v)) < 1e-6:
        return u"{}".format(int(round(v)))
    return (u"{:.1f}".format(v)).replace(u".", u",")


def v_add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def v_mul(a, k):
    return (a[0] * k, a[1] * k)


def v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def v_cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def v_len(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1])


def v_norm(a):
    l = v_len(a)
    if l < 1e-12:
        return (0.0, 0.0)
    return (a[0] / l, a[1] / l)


def v_perp(a):
    return (-a[1], a[0])


def poly_area(poly):
    s = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s * 0.5


def poly_centroid(poly):
    n = float(len(poly))
    return (sum(p[0] for p in poly) / n, sum(p[1] for p in poly) / n)


def point_in_poly(p, poly):
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xi > x:
                inside = not inside
    return inside


def dist_to_boundary(p, poly):
    best = None
    n = len(poly)
    for i in range(n):
        a = poly[i]
        b = poly[(i + 1) % n]
        ab = v_sub(b, a)
        l2 = v_dot(ab, ab)
        t = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, v_dot(v_sub(p, a), ab) / l2))
        d = v_len(v_sub(p, v_add(a, v_mul(ab, t))))
        if best is None or d < best:
            best = d
    return best


def interior_grid(poly, step, margin):
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    nx = max(1, int(round((x1 - x0) / step)))
    ny = max(1, int(round((y1 - y0) / step)))
    out = []
    for i in range(1, nx):
        for j in range(1, ny):
            p = (x0 + (x1 - x0) * i / float(nx), y0 + (y1 - y0) * j / float(ny))
            if point_in_poly(p, poly) and dist_to_boundary(p, poly) >= margin:
                out.append(p)
    c = poly_centroid(poly)
    if not out and point_in_poly(c, poly):
        out.append(c)
    return out


def fit_plane(pts):
    n = float(len(pts))
    if n < 3:
        return None
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    mz = sum(p[2] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    syy = sum((p[1] - my) ** 2 for p in pts)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in pts)
    sxz = sum((p[0] - mx) * (p[2] - mz) for p in pts)
    syz = sum((p[1] - my) * (p[2] - mz) for p in pts)
    det = sxx * syy - sxy * sxy
    if abs(det) < 1e-12:
        return None
    a = (sxz * syy - syz * sxy) / det
    b = (syz * sxx - sxz * sxy) / det
    return (a, b, mx, my, mz)


def plane_z(plane, x, y):
    a, b, mx, my, mz = plane
    return mz + a * (x - mx) + b * (y - my)


def clip_halfplane(poly, point, normal):
    """Mantem a parte do poligono convexo com dot(p - point, normal) >= 0."""
    out = []
    n = len(poly)
    if n == 0:
        return out
    for i in range(n):
        cur = poly[i]
        nxt = poly[(i + 1) % n]
        dc = v_dot(v_sub(cur, point), normal)
        dn = v_dot(v_sub(nxt, point), normal)
        if dc >= 0:
            out.append(cur)
        if (dc >= 0) != (dn >= 0):
            t = dc / (dc - dn)
            out.append(v_add(cur, v_mul(v_sub(nxt, cur), t)))
    return out


def clean_poly(poly, tol=0.004):
    pts = []
    for p in poly:
        if not pts or v_len(v_sub(p, pts[-1])) > tol:
            pts.append(p)
    if len(pts) > 1 and v_len(v_sub(pts[0], pts[-1])) <= tol:
        pts.pop()
    changed = True
    while changed and len(pts) >= 3:
        changed = False
        for i in range(len(pts)):
            a = pts[i - 1]
            b = pts[i]
            c = pts[(i + 1) % len(pts)]
            ab = v_sub(b, a)
            bc = v_sub(c, b)
            la = v_len(ab)
            lb = v_len(bc)
            if la < 1e-9 or lb < 1e-9 or abs(v_cross(ab, bc)) / (la * lb) < 1e-4 and v_dot(ab, bc) > 0:
                pts.pop(i)
                changed = True
                break
    if len(pts) < 3:
        return []
    if poly_area(pts) < 0:
        pts.reverse()
    return pts


class AlertSquare(object):
    """Area de alerta retangular definida por origem (canto) e dois eixos."""

    def __init__(self, origin, ax_a, ax_b, size_a, size_b, kind):
        self.origin = origin
        self.ax_a = ax_a
        self.ax_b = ax_b
        self.size_a = size_a
        self.size_b = size_b
        self.kind = kind

    def polygon(self):
        o = self.origin
        a = v_mul(self.ax_a, self.size_a)
        b = v_mul(self.ax_b, self.size_b)
        poly = [o, v_add(o, a), v_add(v_add(o, a), b), v_add(o, b)]
        if poly_area(poly) < 0:
            poly.reverse()
        return poly

    def halfplanes(self):
        o = self.origin
        far = v_add(v_add(o, v_mul(self.ax_a, self.size_a)), v_mul(self.ax_b, self.size_b))
        return [(o, self.ax_a), (o, self.ax_b),
                (far, v_mul(self.ax_a, -1.0)), (far, v_mul(self.ax_b, -1.0))]

    def contains(self, p, tol=1e-6):
        for pt, nm in self.halfplanes():
            if v_dot(v_sub(p, pt), nm) < -tol:
                return False
        return True

    def tiles(self, tile_a, tile_b):
        result = []
        na = int(math.ceil(self.size_a / tile_a - 1e-6))
        nb = int(math.ceil(self.size_b / tile_b - 1e-6))
        for i in range(na):
            a0 = i * tile_a
            a1 = min((i + 1) * tile_a, self.size_a)
            for j in range(nb):
                b0 = j * tile_b
                b1 = min((j + 1) * tile_b, self.size_b)
                pts = []
                for (aa, bb) in ((a0, b0), (a1, b0), (a1, b1), (a0, b1)):
                    pts.append(v_add(self.origin, v_add(v_mul(self.ax_a, aa), v_mul(self.ax_b, bb))))
                result.append(pts)
        return result


class Edge(object):
    def __init__(self, curve):
        self.curve = curve
        self.length = curve.Length
        self.nodes = [None, None]
        self.miter = [None, None]
        self.ext = [0.0, 0.0]
        self._lin = None
        if isinstance(curve, DB.Line):
            p0 = curve.GetEndPoint(0)
            p1 = curve.GetEndPoint(1)
            self._lin = ((p0.X, p0.Y), v_norm((p1.X - p0.X, p1.Y - p0.Y)))

    def _eval(self, s):
        s = max(0.0, min(self.length, s))
        if self._lin is not None:
            p, t = self._lin
            return (p[0] + t[0] * s, p[1] + t[1] * s), t
        u = s / self.length
        p = self.curve.Evaluate(u, True)
        d = self.curve.ComputeDerivatives(u, True).BasisX
        return (p.X, p.Y), v_norm((d.X, d.Y))

    def point(self, s, off):
        if s < 0:
            p, t = self._eval(0.0)
            base = v_add(p, v_mul(t, s))
        elif s > self.length:
            p, t = self._eval(self.length)
            base = v_add(p, v_mul(t, s - self.length))
        else:
            base, t = self._eval(s)
        return v_add(base, v_mul(v_perp(t), off))

    def end_point(self, idx):
        p = self.curve.GetEndPoint(idx)
        return (p.X, p.Y)

    def dir_out(self, idx):
        if idx == 0:
            return self._eval(0.0)[1]
        return v_mul(self._eval(self.length)[1], -1.0)


class Node(object):
    def __init__(self, pos):
        self.pos = pos
        self.ends = []


def flatten_curve(curve, z=0.0):
    """Projeta a curva no plano horizontal. Retorna lista de curvas limitadas."""
    def f(p):
        return DB.XYZ(p.X, p.Y, z)

    out = []
    if isinstance(curve, DB.Line):
        a = f(curve.GetEndPoint(0))
        b = f(curve.GetEndPoint(1))
        if a.DistanceTo(b) > 0.01:
            out.append(DB.Line.CreateBound(a, b))
        return out
    if isinstance(curve, DB.Arc):
        if not curve.IsBound:
            c = curve.Center
            r = curve.Radius
            x = curve.XDirection
            y = curve.YDirection
            pts = []
            for k in range(5):
                ang = k * math.pi / 2.0
                pts.append(DB.XYZ(c.X + r * (x.X * math.cos(ang) + y.X * math.sin(ang)),
                                  c.Y + r * (x.Y * math.cos(ang) + y.Y * math.sin(ang)), z))
            out.append(DB.Arc.Create(pts[0], pts[2], pts[1]))
            out.append(DB.Arc.Create(pts[2], pts[4], pts[3]))
            return out
        a = f(curve.GetEndPoint(0))
        b = f(curve.GetEndPoint(1))
        m = f(curve.Evaluate(0.5, True))
        try:
            out.append(DB.Arc.Create(a, b, m))
        except Exception:
            if a.DistanceTo(b) > 0.01:
                out.append(DB.Line.CreateBound(a, b))
        return out
    pts = [f(p) for p in curve.Tessellate()]
    for i in range(len(pts) - 1):
        if pts[i].DistanceTo(pts[i + 1]) > 0.01:
            out.append(DB.Line.CreateBound(pts[i], pts[i + 1]))
    return out


def _curve_box(c, tol):
    pts = c.Tessellate()
    xs = [p.X for p in pts]
    ys = [p.Y for p in pts]
    return (min(xs) - tol, min(ys) - tol, max(xs) + tol, max(ys) + tol)


def _boxes_touch(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def split_at_intersections(curves, tol):
    params = [[] for _ in curves]
    boxes = [_curve_box(c, tol) for c in curves]
    for i in range(len(curves)):
        for j in range(i + 1, len(curves)):
            if not _boxes_touch(boxes[i], boxes[j]):
                continue
            ci = curves[i]
            cj = curves[j]
            res = clr.Reference[DB.IntersectionResultArray]()
            try:
                r = ci.Intersect(cj, res)
            except Exception:
                continue
            if r != DB.SetComparisonResult.Overlap or res.Value is None:
                continue
            for k in range(res.Value.Size):
                p = res.Value.get_Item(k).XYZPoint
                for idx, c in ((i, ci), (j, cj)):
                    if p.DistanceTo(c.GetEndPoint(0)) > tol and p.DistanceTo(c.GetEndPoint(1)) > tol:
                        pr = c.Project(p)
                        if pr is not None:
                            params[idx].append(pr.Parameter)
    for i in range(len(curves)):
        for j in range(len(curves)):
            if i == j or not _boxes_touch(boxes[i], boxes[j]):
                continue
            for e in (0, 1):
                p = curves[j].GetEndPoint(e)
                c = curves[i]
                if p.DistanceTo(c.GetEndPoint(0)) <= tol or p.DistanceTo(c.GetEndPoint(1)) <= tol:
                    continue
                pr = c.Project(p)
                if pr is not None and pr.Distance <= tol:
                    params[i].append(pr.Parameter)
    out = []
    for c, ps in zip(curves, params):
        if not ps:
            out.append(c)
            continue
        p0 = c.GetEndParameter(0)
        p1 = c.GetEndParameter(1)
        cuts = sorted(set([round(p, 9) for p in ps if p0 < p < p1]))
        bounds = [p0] + cuts + [p1]
        for k in range(len(bounds) - 1):
            a = bounds[k]
            b = bounds[k + 1]
            seg = c.Clone()
            try:
                seg.MakeBound(a, b)
            except Exception:
                continue
            if seg.Length > tol:
                out.append(seg)
    return out


def build_graph(curves, tol):
    edges = [Edge(c) for c in curves]
    nodes = []
    for e in edges:
        for idx in (0, 1):
            p = e.end_point(idx)
            found = None
            for n in nodes:
                if v_len(v_sub(n.pos, p)) <= tol:
                    found = n
                    break
            if found is None:
                found = Node(p)
                nodes.append(found)
            found.ends.append((e, idx))
            e.nodes[idx] = found
    return edges, nodes


def angle_between(d1, d2):
    c = max(-1.0, min(1.0, v_dot(d1, d2)))
    return math.degrees(math.acos(c))


def apply_miter(e, idx, other_dir, width):
    d = e.dir_out(idx)
    node = e.nodes[idx].pos
    s = v_add(d, other_dir)
    if v_len(s) < 1e-9:
        b = v_perp(d)
    else:
        b = v_norm(s)
    m = v_perp(b)
    if v_dot(m, d) < 0:
        m = v_mul(m, -1.0)
    e.miter[idx] = (node, m)
    defl = 180.0 - angle_between(d, other_dir)
    defl = min(defl, 170.0)
    e.ext[idx] = (width / 2.0) * math.tan(math.radians(defl / 2.0)) + 0.05


def plan_layout(curves, prm, tol=0.07):
    """Gera as pecas 2D. Retorna (lista de (kind, poligono)), estatisticas."""
    W = prm.width
    curves = split_at_intersections(curves, tol)
    edges, nodes = build_graph(curves, tol)
    alerts = []
    stats = {"cantos_alerta": 0, "cantos_suaves": 0, "encontros": 0, "pontas": 0}

    for n in nodes:
        deg = len(n.ends)
        if deg == 1:
            e, idx = n.ends[0]
            if prm.end_alert:
                d = e.dir_out(idx)
                S = prm.end_factor * W
                nrm = v_perp(d)
                origin = v_sub(n.pos, v_mul(nrm, S / 2.0))
                alerts.append(AlertSquare(origin, d, nrm, min(S, e.length), S, "ponta"))
                stats["pontas"] += 1
        elif deg == 2:
            (e1, i1), (e2, i2) = n.ends
            d1 = e1.dir_out(i1)
            d2 = e2.dir_out(i2)
            interior = angle_between(d1, d2)
            if interior >= prm.angle_limit - 1e-6 or not prm.corner_alert:
                apply_miter(e1, i1, d2, W)
                apply_miter(e2, i2, d1, W)
                stats["cantos_suaves"] += 1
            else:
                if e2.length > e1.length:
                    e1, i1, e2, i2 = e2, i2, e1, i1
                    d1, d2 = d2, d1
                u = v_mul(d1, -1.0)
                nl = v_perp(u)
                S = prm.corner_factor * W
                left = v_cross(u, d2) > 0
                if left:
                    origin = v_add(n.pos, v_add(v_mul(u, W / 2.0), v_mul(nl, -W / 2.0)))
                    alerts.append(AlertSquare(origin, v_mul(u, -1.0), nl, S, S, "canto"))
                else:
                    origin = v_add(n.pos, v_add(v_mul(u, W / 2.0), v_mul(nl, W / 2.0)))
                    alerts.append(AlertSquare(origin, v_mul(u, -1.0), v_mul(nl, -1.0), S, S, "canto"))
                stats["cantos_alerta"] += 1
        else:
            if prm.junction_alert:
                dirs = [e.dir_out(i) for e, i in n.ends]
                best = None
                for a in range(len(dirs)):
                    for b in range(a + 1, len(dirs)):
                        ang = angle_between(dirs[a], dirs[b])
                        if best is None or ang > best[0]:
                            best = (ang, a)
                u = dirs[best[1]]
                nl = v_perp(u)
                S = prm.junction_factor * W
                origin = v_sub(v_sub(n.pos, v_mul(u, S / 2.0)), v_mul(nl, S / 2.0))
                alerts.append(AlertSquare(origin, u, nl, S, S, "encontro"))
                stats["encontros"] += 1

    pieces = []
    a = prm.plate_len
    b = prm.plate_wid
    for e in edges:
        s_lo = -e.ext[0] if e.miter[0] else 0.0
        s_hi = e.length + e.ext[1] if e.miter[1] else e.length
        k = int(math.floor(s_lo / a))
        while k * a < s_hi - 1e-6:
            sk = k * a
            s0 = max(sk, s_lo)
            s1 = min((k + 1) * a, s_hi)
            k += 1
            if s1 - s0 < 1e-4:
                continue
            for j in range(prm.lanes):
                t0 = -W / 2.0 + j * b
                t1 = t0 + b
                f_org = e.point(sk, t0)
                f_u = v_norm(v_sub(e.point(sk + a, t0), f_org))
                poly = [e.point(s0, t0), e.point(s1, t0), e.point(s1, t1), e.point(s0, t1)]
                if poly_area(poly) < 0:
                    poly.reverse()
                for idx in (0, 1):
                    if e.miter[idx]:
                        poly = clip_halfplane(poly, e.miter[idx][0], e.miter[idx][1])
                        if len(poly) < 3:
                            break
                if len(poly) < 3:
                    continue
                pieces.append(("D", poly, (f_org, f_u)))

    alert_tiles = []
    placed = []
    for sq in alerts:
        for tile in sq.tiles(a, b):
            c = poly_centroid(tile)
            if any(p.contains(c) for p in placed):
                continue
            o = tile[0]
            u = sq.ax_a
            if v_cross(sq.ax_a, sq.ax_b) < 0:
                o = tile[3]
            poly = list(tile)
            if poly_area(poly) < 0:
                poly.reverse()
            alert_tiles.append(("A", poly, (o, u)))
        placed.append(sq)

    return pieces, alert_tiles, alerts, stats


def poly_intersection_area(poly, sq):
    p = list(poly)
    for pt, nm in sq.halfplanes():
        p = clip_halfplane(p, pt, nm)
        if len(p) < 3:
            return 0.0
    return abs(poly_area(p))


def poly_to_loop(poly, z):
    loop = DB.CurveLoop()
    n = len(poly)
    for i in range(n):
        p = poly[i]
        q = poly[(i + 1) % n]
        loop.Append(DB.Line.CreateBound(DB.XYZ(p[0], p[1], z), DB.XYZ(q[0], q[1], z)))
    return loop


def solid_of(poly, z0, h):
    loops = List[DB.CurveLoop]()
    loops.Add(poly_to_loop(poly, z0))
    return DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, DB.XYZ.BasisZ, h)


def subtract_alerts(pieces, alerts, min_area):
    """Recorta as placas direcionais pelas areas de alerta."""
    out = []
    for kind, poly, frame in pieces:
        area = abs(poly_area(poly))
        hits = []
        for sq in alerts:
            ia = poly_intersection_area(poly, sq)
            if ia > 1e-6:
                hits.append((sq, ia))
        if not hits:
            out.append((kind, poly, frame))
            continue
        if any(ia >= area - 1e-5 for _, ia in hits):
            continue
        solid = solid_of(poly, 0.0, 1.0)
        for sq, _ in hits:
            cutter = solid_of(sq.polygon(), -1.0, 3.0)
            try:
                solid = DB.BooleanOperationsUtils.ExecuteBooleanOperation(
                    solid, cutter, DB.BooleanOperationsType.Difference)
            except Exception:
                pass
            if solid is None or solid.Volume < 1e-9:
                solid = None
                break
        if solid is None:
            continue
        for face in solid.Faces:
            if not isinstance(face, DB.PlanarFace):
                continue
            if face.FaceNormal.Z > -0.99:
                continue
            best = None
            for loop in face.GetEdgesAsCurveLoops():
                pts = []
                for c in loop:
                    p = c.GetEndPoint(0)
                    pts.append((p.X, p.Y))
                pts = clean_poly(pts)
                if not pts:
                    continue
                ar = abs(poly_area(pts))
                if best is None or ar > best[0]:
                    best = (ar, pts)
            if best and best[0] >= min_area:
                out.append((kind, best[1], frame))
    return out


MM = 1.0 / 304.8


def _is_demolished(el):
    p = el.get_Parameter(DB.BuiltInParameter.PHASE_DEMOLISHED)
    return p is not None and p.AsElementId() != DB.ElementId.InvalidElementId


def _solids(geom, tr=None):
    out = []
    if geom is None:
        return out
    for g in geom:
        if isinstance(g, DB.Solid):
            if g.Volume > 1e-9:
                out.append(g if tr is None else DB.SolidUtils.CreateTransformed(g, tr))
        elif isinstance(g, DB.GeometryInstance):
            out.extend(_solids(g.GetInstanceGeometry(), tr))
    return out


def _surface_categories():
    cats = List[DB.BuiltInCategory]()
    for name in ("OST_Floors", "OST_Toposolid", "OST_Topography",
                 "OST_StructuralFoundation", "OST_Roads", "OST_Ramps",
                 "OST_Subdivision", "OST_TopographySurface"):
        bic = getattr(DB.BuiltInCategory, name, None)
        if bic is not None:
            cats.Add(bic)
    return cats


def is_tactile(doc, el):
    if isinstance(el, DB.DirectShape):
        return True
    tid = el.GetTypeId()
    if tid == DB.ElementId.InvalidElementId:
        return False
    t = doc.GetElement(tid)
    p = t.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM) if t else None
    return bool(p and (p.AsString() or u"").startswith(TACTILE_PREFIX))


class GroundSampler(object):
    """Cota do topo da superficie (piso, topografia...) abaixo de um ponto XY.

    Usa a geometria dos elementos diretamente (nao depende de vista), ignora
    elementos demolidos e placas de piso tatil ja existentes. Inclui vinculos.
    """

    def __init__(self, doc, line_z, outline=None):
        flt = DB.ElementMulticategoryFilter(_surface_categories())
        if outline is not None:
            flt = DB.LogicalAndFilter(flt, DB.BoundingBoxIntersectsFilter(outline))
        opt = DB.Options()
        opt.ComputeReferences = False
        opt.DetailLevel = DB.ViewDetailLevel.Fine
        self.items = []
        self.owners = []
        top = line_z
        bot = line_z

        def collect(d, tr):
            for el in DB.FilteredElementCollector(d).WherePasses(flt).WhereElementIsNotElementType():
                if is_tactile(d, el) or _is_demolished(el):
                    continue
                sols = _solids(el.get_Geometry(opt), tr)
                if not sols:
                    continue
                xs, ys, zs = [], [], []
                for s in sols:
                    bb = s.GetBoundingBox()
                    for c in (bb.Min, bb.Max):
                        p = bb.Transform.OfPoint(c)
                        xs.append(p.X)
                        ys.append(p.Y)
                        zs.append(p.Z)
                self.items.append((min(xs), min(ys), max(xs), max(ys), sols))
                self.owners.append(el.Id if tr is None else None)
                yield min(zs), max(zs)

        for lo, hi in collect(doc, None):
            top = max(top, hi)
            bot = min(bot, lo)
        for li in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
            ld = li.GetLinkDocument()
            if ld is None:
                continue
            for lo, hi in collect(ld, li.GetTotalTransform()):
                top = max(top, hi)
                bot = min(bot, lo)
        self.top = top + 10.0
        self.bot = bot - 10.0
        self.line_z = line_z
        self.window_lo = line_z - 0.5 / 0.3048
        self.window_hi = line_z + 2.5 / 0.3048
        self.sci = DB.SolidCurveIntersectionOptions()
        self.cache = {}

    def first_hit(self, origin, toward_viewer):
        """Primeiro ponto de superficie atingido por um raio da vista.

        origin: ponto no plano da vista; toward_viewer: ViewDirection da vista.
        Retorna (XYZ, ElementId ou None) ou None.
        """
        far = 20000.0
        line = DB.Line.CreateBound(origin + toward_viewer * far, origin - toward_viewer * far)
        best = None
        for (x0, y0, x1, y1, sols), owner in zip(self.items, self.owners):
            for s in sols:
                try:
                    res = s.IntersectWithCurve(line, self.sci)
                except Exception:
                    continue
                for i in range(res.SegmentCount):
                    seg = res.GetCurveSegment(i)
                    for k in (0, 1):
                        p = seg.GetEndPoint(k)
                        d = (p - origin).DotProduct(toward_viewer)
                        if best is None or d > best[0]:
                            best = (d, p, owner)
        if best is None:
            return None
        return best[1], best[2]

    def tops_at(self, x, y):
        """Lista (z_topo, ElementId ou None se vinculo) de cada superficie na vertical de (x, y)."""
        line = DB.Line.CreateBound(DB.XYZ(x, y, self.top), DB.XYZ(x, y, self.bot))
        out = []
        for (x0, y0, x1, y1, sols), owner in zip(self.items, self.owners):
            if x < x0 - 1e-6 or x > x1 + 1e-6 or y < y0 - 1e-6 or y > y1 + 1e-6:
                continue
            best = None
            for s in sols:
                try:
                    res = s.IntersectWithCurve(line, self.sci)
                except Exception:
                    continue
                for i in range(res.SegmentCount):
                    seg = res.GetCurveSegment(i)
                    z = max(seg.GetEndPoint(0).Z, seg.GetEndPoint(1).Z)
                    if best is None or z > best:
                        best = z
            if best is not None:
                out.append((best, owner))
        return out

    def z_at(self, x, y):
        key = (round(x, 3), round(y, 3))
        if key in self.cache:
            return self.cache[key]
        line = DB.Line.CreateBound(DB.XYZ(x, y, self.top), DB.XYZ(x, y, self.bot))
        tops = []
        for x0, y0, x1, y1, sols in self.items:
            if x < x0 - 1e-6 or x > x1 + 1e-6 or y < y0 - 1e-6 or y > y1 + 1e-6:
                continue
            best = None
            for s in sols:
                try:
                    res = s.IntersectWithCurve(line, self.sci)
                except Exception:
                    continue
                for i in range(res.SegmentCount):
                    seg = res.GetCurveSegment(i)
                    z = max(seg.GetEndPoint(0).Z, seg.GetEndPoint(1).Z)
                    if best is None or z > best:
                        best = z
            if best is not None:
                tops.append(best)
        z = None
        if tops:
            near = [v for v in tops if self.window_lo <= v <= self.window_hi]
            z = max(near) if near else max(tops)
        self.cache[key] = z
        return z


class Relief(object):
    """Geometria das placas (NBR 16537) em coordenadas locais da placa.

    Local: X ao longo do caminho, Y para a esquerda, Z para cima; placa em
    [0, a] x [0, b], base de espessura `thick` e relevo sobre ela.
    """

    DOME_BASE = 25 * MM
    DOME_TOP = 15 * MM
    DOME_H = 4 * MM
    DOME_STEP = 50 * MM
    BAR_BASE = 35 * MM
    BAR_TOP = 25 * MM
    BAR_H = 4 * MM
    BAR_STEP = 80 * MM
    BAR_GAP = 15 * MM

    def __init__(self, prm, mat_id):
        self.a = prm.plate_len
        self.b = prm.plate_wid
        self.t = prm.thick
        self.opts = DB.SolidOptions(mat_id, DB.ElementId.InvalidElementId)
        self.cache = {}

    def prism(self, poly, z0, h):
        loops = List[DB.CurveLoop]()
        loops.Add(poly_to_loop(poly, z0))
        return DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, DB.XYZ.BasisZ, h, self.opts)

    def dome(self, cx, cy):
        rb = self.DOME_BASE / 2.0
        rt = self.DOME_TOP / 2.0
        z = self.t
        pts = [DB.XYZ(cx, cy, z), DB.XYZ(cx + rb, cy, z), DB.XYZ(cx + rt, cy, z + self.DOME_H), DB.XYZ(cx, cy, z + self.DOME_H)]
        loop = DB.CurveLoop()
        for i in range(4):
            loop.Append(DB.Line.CreateBound(pts[i], pts[(i + 1) % 4]))
        fr = DB.Frame(DB.XYZ(cx, cy, z), DB.XYZ.BasisX, DB.XYZ.BasisY, DB.XYZ.BasisZ)
        return DB.GeometryCreationUtilities.CreateRevolvedGeometry(
            fr, List[DB.CurveLoop]([loop]), 0.0, 2.0 * math.pi, self.opts)

    def bar(self, x0, x1, cy):
        wb = self.BAR_BASE / 2.0
        wt = self.BAR_TOP / 2.0
        z = self.t
        pts = [DB.XYZ(x0, cy - wb, z), DB.XYZ(x0, cy - wt, z + self.BAR_H),
               DB.XYZ(x0, cy + wt, z + self.BAR_H), DB.XYZ(x0, cy + wb, z)]
        loop = DB.CurveLoop()
        for i in range(4):
            loop.Append(DB.Line.CreateBound(pts[i], pts[(i + 1) % 4]))
        return DB.GeometryCreationUtilities.CreateExtrusionGeometry(
            List[DB.CurveLoop]([loop]), DB.XYZ.BasisX, x1 - x0, self.opts)

    def dome_centers(self):
        nx = max(1, int(round(self.a / self.DOME_STEP)))
        ny = max(1, int(round(self.b / self.DOME_STEP)))
        sx = self.a / nx
        sy = self.b / ny
        return [(sx * (i + 0.5), sy * (j + 0.5)) for i in range(nx) for j in range(ny)]

    def bar_rows(self):
        n = max(1, int(round(self.b / self.BAR_STEP)))
        s = self.b / n
        return [s * (j + 0.5) for j in range(n)]

    def is_full(self, lpoly):
        if len(lpoly) != 4:
            return False
        corners = [(0.0, 0.0), (self.a, 0.0), (self.a, self.b), (0.0, self.b)]
        tol = 1.0 * MM
        for c in corners:
            if not any(abs(p[0] - c[0]) < tol and abs(p[1] - c[1]) < tol for p in lpoly):
                return False
        return True

    def _union(self, solids):
        acc = solids[0]
        rest = []
        for s in solids[1:]:
            try:
                acc = DB.BooleanOperationsUtils.ExecuteBooleanOperation(acc, s, DB.BooleanOperationsType.Union)
            except Exception:
                rest.append(s)
        return [acc] + rest

    def solids(self, kind, lpoly):
        full = self.is_full(lpoly)
        if full and kind in self.cache:
            return self.cache[kind]
        if full:
            lpoly = [(0.0, 0.0), (self.a, 0.0), (self.a, self.b), (0.0, self.b)]
        out = [self.prism(lpoly, 0.0, self.t)]
        if kind == "A":
            rb = self.DOME_BASE / 2.0 + 1.0 * MM
            for cx, cy in self.dome_centers():
                if full or (point_in_poly((cx, cy), lpoly) and dist_to_boundary((cx, cy), lpoly) >= rb):
                    out.append(self.dome(cx, cy))
        else:
            clip = None if full else self.prism(lpoly, -1.0, 2.0)
            for cy in self.bar_rows():
                bar = self.bar(self.BAR_GAP, self.a - self.BAR_GAP, cy)
                if clip is not None:
                    try:
                        bar = DB.BooleanOperationsUtils.ExecuteBooleanOperation(
                            bar, clip, DB.BooleanOperationsType.Intersect)
                    except Exception:
                        bar = None
                    if bar is None or bar.Volume < (5 * MM) ** 3:
                        continue
                out.append(bar)
        if full:
            out = self._union(out)
            self.cache[kind] = out
        return out


def placement(poly, frame, sampler, line_z):
    """Transform da placa: apoiada no plano medio da superficie, sem penetrar."""
    pts = list(poly) + interior_grid(poly, 10 * CM, 1.0 * CM)
    samples = []
    for x, y in pts:
        z = sampler.z_at(x, y)
        if z is not None:
            samples.append((x, y, z))
    ok = bool(samples)
    if not samples:
        samples = [(x, y, line_z) for x, y in poly]
    plane = fit_plane(samples)
    if plane is None:
        zavg = sum(s[2] for s in samples) / len(samples)
        plane = (0.0, 0.0, 0.0, 0.0, zavg)
    pa, pb = plane[0], plane[1]
    slope_max = 0.5
    if abs(pa) > slope_max or abs(pb) > slope_max:
        zavg = sum(s[2] for s in samples) / len(samples)
        plane = (0.0, 0.0, 0.0, 0.0, zavg)
        pa, pb = 0.0, 0.0
    lift = max(z - plane_z(plane, x, y) for x, y, z in samples)
    o, u = frame
    nz = DB.XYZ(-pa, -pb, 1.0).Normalize()
    bx = DB.XYZ(u[0], u[1], pa * u[0] + pb * u[1]).Normalize()
    by = nz.CrossProduct(bx).Normalize()
    tr = DB.Transform.Identity
    tr.Origin = DB.XYZ(o[0], o[1], plane_z(plane, o[0], o[1]) + lift)
    tr.BasisX = bx
    tr.BasisY = by
    tr.BasisZ = nz
    return tr, ok


def to_local(poly, frame):
    o, u = frame
    n = v_perp(u)
    return [(v_dot(v_sub(p, o), u), v_dot(v_sub(p, o), n)) for p in poly]


class _SwallowWarnings(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, accessor):
        for f in accessor.GetFailureMessages():
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                accessor.DeleteWarning(f)
        return DB.FailureProcessingResult.Continue


def get_or_create_material(doc, name, rgb):
    for m in DB.FilteredElementCollector(doc).OfClass(DB.Material):
        if DB.Element.Name.GetValue(m) == name:
            return m.Id
    mid = DB.Material.Create(doc, name)
    mat = doc.GetElement(mid)
    mat.Color = DB.Color(rgb[0], rgb[1], rgb[2])
    return mid


def get_or_create_ds_type(doc, name, cat_id):
    for t in DB.FilteredElementCollector(doc).OfClass(DB.DirectShapeType):
        if DB.Element.Name.GetValue(t) == name:
            return t.Id
    return DB.DirectShapeType.Create(doc, name, cat_id).Id


def model_curves_geometry(elements):
    curves = []
    z = None
    for el in elements:
        c = el.GeometryCurve
        if c is None:
            continue
        if z is None:
            z = c.GetEndPoint(0).Z
        curves.extend(flatten_curve(c, 0.0))
    return curves, (z if z is not None else 0.0)


def build(doc, view, line_elements, prm, progress=None):
    """Cria o piso tatil. Abre e fecha a propria transacao.

    Retorna um dicionario com contagens para o relatorio ao usuario.
    Lanca RuntimeError se nada puder ser criado.
    """
    curves, line_z = model_curves_geometry(line_elements)
    if not curves:
        raise RuntimeError(u"Nenhuma linha valida foi encontrada.")
    phase_param = view.get_Parameter(DB.BuiltInParameter.VIEW_PHASE)
    phase_id = phase_param.AsElementId() if phase_param else None

    pieces, tiles, alerts, stats = plan_layout(curves, prm)
    min_area = 0.03 * prm.plate_len * prm.plate_wid

    t = DB.Transaction(doc, TACTILE_PREFIX)
    opts = t.GetFailureHandlingOptions()
    opts.SetFailuresPreprocessor(_SwallowWarnings())
    t.SetFailureHandlingOptions(opts)
    t.Start()
    try:
        pieces = subtract_alerts(pieces, alerts, min_area)
        all_pieces = [p for p in pieces if abs(poly_area(p[1])) >= min_area] + tiles

        label = prm.size_label()
        thick_lbl = fmt_cm(prm.thick)
        cat_id = DB.ElementId(DB.BuiltInCategory.OST_Floors)
        mat_id = get_or_create_material(doc, u"{} - {}".format(TACTILE_PREFIX, prm.color_name), prm.color)
        type_ids = {
            "D": get_or_create_ds_type(doc, u"{} Direcional {} (e={} cm) - {}".format(
                TACTILE_PREFIX, label, thick_lbl, prm.color_name), cat_id),
            "A": get_or_create_ds_type(doc, u"{} Alerta {} (e={} cm) - {}".format(
                TACTILE_PREFIX, label, thick_lbl, prm.color_name), cat_id),
        }
        relief = Relief(prm, mat_id)
        sampler = GroundSampler(doc, line_z)

        total = len(all_pieces)
        created = {"D": 0, "A": 0}
        no_ground = 0
        failed = 0
        for i, (kind, poly, frame) in enumerate(all_pieces):
            try:
                tr, ok = placement(poly, frame, sampler, line_z)
                if not ok:
                    no_ground += 1
                local = relief.solids(kind, to_local(poly, frame))
                shape = List[DB.GeometryObject]()
                for s in local:
                    shape.Add(DB.SolidUtils.CreateTransformed(s, tr))
                ds = DB.DirectShape.CreateElement(doc, cat_id)
                ds.ApplicationId = "PisoTatil"
                ds.ApplicationDataId = kind
                ds.SetShape(shape)
                ds.SetTypeId(type_ids[kind])
                ds.SetName(u"{} {}".format(TACTILE_PREFIX, u"Direcional" if kind == "D" else u"Alerta"))
                cm_p = ds.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
                if cm_p and not cm_p.IsReadOnly:
                    cm_p.Set(u"{} - {}".format(TACTILE_PREFIX, u"Direcional" if kind == "D" else u"Alerta"))
                if phase_id is not None:
                    pc = ds.get_Parameter(DB.BuiltInParameter.PHASE_CREATED)
                    if pc and not pc.IsReadOnly:
                        pc.Set(phase_id)
                created[kind] += 1
            except Exception:
                failed += 1
            if progress and i % 10 == 0:
                progress(i, total)

        if prm.delete_lines:
            ids = List[DB.ElementId]([el.Id for el in line_elements if el.IsValidObject])
            if ids.Count:
                doc.Delete(ids)
        if created["D"] + created["A"] == 0:
            raise RuntimeError(u"Nenhuma placa pode ser criada.")
        t.Commit()
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise

    stats.update({
        "direcional": created["D"],
        "alerta": created["A"],
        "sem_piso": no_ground,
        "falhas": failed,
    })
    return stats
