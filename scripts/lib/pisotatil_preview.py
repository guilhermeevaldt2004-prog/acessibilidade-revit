# -*- coding: utf-8 -*-
"""Pre-visualizacao temporaria (DirectContext3D) das placas de piso tatil.

Desenha em planta as placas como ficarao modeladas: contorno de cada placa,
barras do piso direcional e relevos do piso de alerta, com os mesmos recortes
do resultado final. Placas inteiras usam um molde desenhado pela placa de
video com transformacao por placa; so as pecas recortadas tem geometria
propria. Nao altera o modelo e funciona mesmo com uma ferramenta de desenho
ativa no Revit. Registrar/remover o servidor exige contexto da API.
"""
import math

import clr
clr.AddReference("System")
from System import Guid

try:
    from pyrevit import DB
except Exception:
    from Autodesk.Revit import DB

from Autodesk.Revit.DB.DirectContext3D import (
    IDirectContext3DServer, DrawContext, VertexBuffer, IndexBuffer, VertexFormat,
    VertexFormatBits, EffectInstance, PrimitiveType, VertexPositionColored,
    IndexTriangle, IndexLine)
from Autodesk.Revit.DB.ExternalService import ExternalServiceRegistry, ExternalServices

import pisotatil_core as core

FILL_COLOR = (215, 215, 215)
FILL_TRANSPARENCY = 215
EDGE_COLOR = (165, 165, 165)
RELIEF_COLOR = (190, 190, 190)
CIRCLE_SEGMENTS = 8
MAX_VERTS = 60000
EPS = 1e-4


def preview_z(doc, view):
    try:
        vr = view.GetViewRange()
        lid = vr.GetLevelId(DB.PlanViewPlane.CutPlane)
        lvl = doc.GetElement(lid)
        if lvl is not None:
            return lvl.ProjectElevation + vr.GetOffset(DB.PlanViewPlane.CutPlane) - 1.0
    except Exception:
        pass
    return view.Origin.Z


def _chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _ccw(poly):
    poly = list(poly)
    if core.poly_area(poly) < 0:
        poly.reverse()
    return poly


def convex_clip(subject, clip):
    out = list(subject)
    n = len(clip)
    for i in range(n):
        a = clip[i]
        b = clip[(i + 1) % n]
        e = core.v_sub(b, a)
        out = core.clip_halfplane(out, a, (-e[1], e[0]))
        if len(out) < 3:
            return []
    return out


def convex_diff(p, q):
    parts = []
    rest = list(p)
    n = len(q)
    for i in range(n):
        a = q[i]
        b = q[(i + 1) % n]
        e = core.v_sub(b, a)
        outside = core.clip_halfplane(rest, a, (e[1], -e[0]))
        if len(outside) >= 3 and abs(core.poly_area(outside)) > 1e-7:
            parts.append(outside)
        rest = core.clip_halfplane(rest, a, (-e[1], e[0]))
        if len(rest) < 3:
            break
    return parts


def _seg_dist(p, a, b):
    ab = core.v_sub(b, a)
    l2 = core.v_dot(ab, ab)
    t = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, core.v_dot(core.v_sub(p, a), ab) / l2))
    return core.v_len(core.v_sub(p, core.v_add(a, core.v_mul(ab, t))))


def _edges(poly):
    n = len(poly)
    return [(poly[i], poly[(i + 1) % n]) for i in range(n)]


def _kept_edges(poly, boundary):
    out = []
    for a, b in _edges(poly):
        m = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        for s0, s1 in boundary:
            if _seg_dist(m, s0, s1) < EPS * 10:
                out.append((a, b))
                break
    return out


class Frame(object):
    def __init__(self, frame):
        self.o, self.u = frame
        self.n = core.v_perp(self.u)

    def world(self, lx, ly):
        return core.v_add(self.o, core.v_add(core.v_mul(self.u, lx), core.v_mul(self.n, ly)))

    def local(self, p):
        d = core.v_sub(p, self.o)
        return (core.v_dot(d, self.u), core.v_dot(d, self.n))


def _bar_rects(a, b):
    R = core.Relief
    n = max(1, int(round(b / R.BAR_STEP)))
    s = b / n
    out = []
    for j in range(n):
        cy = s * (j + 0.5)
        for w in (R.BAR_BASE, R.BAR_TOP):
            out.append([(R.BAR_GAP, cy - w / 2.0), (a - R.BAR_GAP, cy - w / 2.0),
                        (a - R.BAR_GAP, cy + w / 2.0), (R.BAR_GAP, cy + w / 2.0)])
    return out


def _dome_centers(a, b):
    R = core.Relief
    nx = max(1, int(round(a / R.DOME_STEP)))
    ny = max(1, int(round(b / R.DOME_STEP)))
    sx = a / nx
    sy = b / ny
    return [(sx * (i + 0.5), sy * (j + 0.5)) for i in range(nx) for j in range(ny)]


def _circle(c, r):
    pts = []
    for k in range(CIRCLE_SEGMENTS):
        ang = 2.0 * math.pi * k / CIRCLE_SEGMENTS
        pts.append((c[0] + r * math.cos(ang), c[1] + r * math.sin(ang)))
    return _edges(pts)


def _box(poly):
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return (min(xs), min(ys), max(xs), max(ys))


def _box_overlap(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _is_full_local(lpoly, a, b):
    if len(lpoly) != 4:
        return False
    tol = 0.001 / 0.3048
    for c in ((0.0, 0.0), (a, 0.0), (a, b), (0.0, b)):
        if not any(abs(p[0] - c[0]) < tol and abs(p[1] - c[1]) < tol for p in lpoly):
            return False
    return True


def template_graphics(kind, a, b):
    """Geometria local (preench., contorno, relevo) de uma placa inteira a x b."""
    rect = [(0.0, 0.0), (a, 0.0), (a, b), (0.0, b)]
    relief = []
    if kind == "D":
        for r in _bar_rects(a, b):
            relief.extend(_edges(r))
    else:
        rb = core.Relief.DOME_BASE / 2.0
        for c in _dome_centers(a, b):
            relief.extend(_circle(c, rb))
    return [rect], _edges(rect), relief


def layout_graphics(curves, prm):
    """Retorna (placas_inteiras, preenchimentos, contornos, relevos).

    placas_inteiras: lista de (kind, (origem, direcao)) desenhadas pelo molde.
    Os demais itens sao a geometria das pecas recortadas, em planta.
    """
    pieces, tiles, alerts, stats = core.plan_layout(curves, prm)
    a = prm.plate_len
    b = prm.plate_wid
    min_area = 0.03 * a * b
    squares = []
    for sq in alerts:
        q = _ccw(sq.polygon())
        squares.append((q, sq, _box(q)))
    full = []
    fills = []
    edges = []
    relief = []

    for kind, poly, frame in pieces:
        poly = _ccw(poly)
        pb = _box(poly)
        hits = [q for q, sq, qb in squares if _box_overlap(pb, qb) and core.poly_intersection_area(poly, sq) > 1e-6]
        fr = Frame(frame)
        if not hits:
            if _is_full_local([fr.local(p) for p in poly], a, b):
                full.append(("D", frame))
                continue
            fills.append(poly)
            edges.extend(_edges(poly))
            for r in _bar_rects(a, b):
                bar = _ccw([fr.world(x, y) for x, y in r])
                clipped = convex_clip(bar, poly)
                if len(clipped) >= 3:
                    relief.extend(_kept_edges(clipped, _edges(poly) + _edges(bar)))
            continue
        parts = [poly]
        for q in hits:
            parts = [r for p in parts for r in convex_diff(p, q)]
        if sum(abs(core.poly_area(p)) for p in parts) < min_area:
            continue
        boundary = _edges(poly)
        for q in hits:
            boundary += _edges(q)
        bars = [_ccw([fr.world(x, y) for x, y in r]) for r in _bar_rects(a, b)]
        for part in parts:
            fills.append(part)
            edges.extend(_kept_edges(part, boundary))
            for bar in bars:
                clipped = convex_clip(bar, part)
                if len(clipped) >= 3:
                    relief.extend(_kept_edges(clipped, boundary + _edges(bar)))

    rb = core.Relief.DOME_BASE / 2.0
    for kind, poly, frame in tiles:
        poly = _ccw(poly)
        fr = Frame(frame)
        if _is_full_local([fr.local(p) for p in poly], a, b):
            full.append(("A", frame))
            continue
        fills.append(poly)
        edges.extend(_edges(poly))
        for lc in _dome_centers(a, b):
            c = fr.world(lc[0], lc[1])
            if core.point_in_poly(c, poly) and core.dist_to_boundary(c, poly) >= rb + 0.001 / 0.3048:
                relief.extend(_circle(c, rb))
    return full, fills, edges, relief


def _make_batches(fills, edges, relief, z):
    """Cria buffers (transparentes, opacos) para geometria 2D na cota z."""
    fmt = VertexFormat(VertexFormatBits.PositionColored)
    eff = EffectInstance(VertexFormatBits.PositionColored)
    fill = DB.ColorWithTransparency(FILL_COLOR[0], FILL_COLOR[1], FILL_COLOR[2], FILL_TRANSPARENCY)
    tris = []
    for poly in fills:
        pts = [DB.XYZ(p[0], p[1], z) for p in poly]
        for i in range(1, len(pts) - 1):
            tris.append((pts[0], pts[i], pts[i + 1]))
            tris.append((pts[0], pts[i + 1], pts[i]))
    zl = z + 0.01
    lines = []
    for segs, col in ((edges, EDGE_COLOR), (relief, RELIEF_COLOR)):
        cw = DB.ColorWithTransparency(col[0], col[1], col[2], 0)
        for p, q in segs:
            lines.append((DB.XYZ(p[0], p[1], zl), DB.XYZ(q[0], q[1], zl), cw))
    transparent = []
    for chunk in _chunks(tris, MAX_VERTS // 3):
        nv = len(chunk) * 3
        vb = VertexBuffer(nv * VertexPositionColored.GetSizeInFloats())
        vb.Map(nv * VertexPositionColored.GetSizeInFloats())
        vs = vb.GetVertexStreamPositionColored()
        for p, q, r in chunk:
            vs.AddVertex(VertexPositionColored(p, fill))
            vs.AddVertex(VertexPositionColored(q, fill))
            vs.AddVertex(VertexPositionColored(r, fill))
        vb.Unmap()
        nt = len(chunk)
        isz = nt * IndexTriangle.GetSizeInShortInts()
        ib = IndexBuffer(isz)
        ib.Map(isz)
        ist = ib.GetIndexStreamTriangle()
        for i in range(nt):
            ist.AddTriangle(IndexTriangle(3 * i, 3 * i + 1, 3 * i + 2))
        ib.Unmap()
        transparent.append((vb, nv, ib, isz, fmt, eff, PrimitiveType.TriangleList, 0, nt))
    opaque = []
    for chunk in _chunks(lines, MAX_VERTS // 2):
        nv = len(chunk) * 2
        vb = VertexBuffer(nv * VertexPositionColored.GetSizeInFloats())
        vb.Map(nv * VertexPositionColored.GetSizeInFloats())
        vs = vb.GetVertexStreamPositionColored()
        for p, q, cw in chunk:
            vs.AddVertex(VertexPositionColored(p, cw))
            vs.AddVertex(VertexPositionColored(q, cw))
        vb.Unmap()
        nl = len(chunk)
        isz = nl * IndexLine.GetSizeInShortInts()
        ib = IndexBuffer(isz)
        ib.Map(isz)
        ist = ib.GetIndexStreamLine()
        for i in range(nl):
            ist.AddLine(IndexLine(2 * i, 2 * i + 1))
        ib.Unmap()
        opaque.append((vb, nv, ib, isz, fmt, eff, PrimitiveType.LineList, 0, nl))
    return transparent, opaque


class PreviewServer(IDirectContext3DServer):
    """Servidor DirectContext3D que desenha a pre-visualizacao em uma unica vista."""

    def __init__(self, view_id, z, a, b):
        self.guid = Guid.NewGuid()
        self.view_id = view_id
        self.z = z
        self.a = a
        self.b = b
        self.full = []
        self.custom = ([], [], [])
        self.transforms = []
        self.outline = None
        self.custom_batches = None
        self.templates = None
        self.enabled = True

    def GetServerId(self):
        return self.guid

    def GetServiceId(self):
        return ExternalServices.BuiltInExternalServices.DirectContext3DService

    def GetName(self):
        return "Piso Tatil - Pre-visualizacao"

    def GetVendorId(self):
        return "PisoTatil"

    def GetDescription(self):
        return "Pre-visualizacao das placas de piso tatil"

    def GetApplicationId(self):
        return ""

    def GetSourceId(self):
        return ""

    def UsesHandles(self):
        return False

    def CanExecute(self, view):
        return self.enabled and view.Id == self.view_id and bool(self.full or self.custom[0] or self.custom[1])

    def GetBoundingBox(self, view):
        if self.outline is None:
            return DB.Outline(DB.XYZ(0, 0, self.z), DB.XYZ(1, 1, self.z + 1))
        return self.outline

    def UseInTransparentPass(self, view):
        return True

    def set_layout(self, full, fills, edges, relief):
        z = self.z
        transforms = []
        xs = []
        ys = []
        for kind, (o, u) in full:
            t = DB.Transform.Identity
            t.Origin = DB.XYZ(o[0], o[1], 0.0)
            t.BasisX = DB.XYZ(u[0], u[1], 0.0)
            t.BasisY = DB.XYZ(-u[1], u[0], 0.0)
            t.BasisZ = DB.XYZ.BasisZ
            transforms.append((kind, t))
            xs.append(o[0])
            ys.append(o[1])
        for poly in fills:
            for p in poly:
                xs.append(p[0])
                ys.append(p[1])
        pad = 1.0 + max(self.a, self.b)
        if xs:
            self.outline = DB.Outline(DB.XYZ(min(xs) - pad, min(ys) - pad, z - 1),
                                      DB.XYZ(max(xs) + pad, max(ys) + pad, z + 1))
        else:
            self.outline = None
        self.full = full
        self.transforms = transforms
        self.custom = (fills, edges, relief)
        self.custom_batches = None

    def _ensure(self):
        if self.templates is None:
            self.templates = {}
            for kind in ("D", "A"):
                f, e, r = template_graphics(kind, self.a, self.b)
                self.templates[kind] = _make_batches(f, e, r, self.z)
        if self.custom_batches is None:
            self.custom_batches = _make_batches(self.custom[0], self.custom[1], self.custom[2], self.z)

    def RenderScene(self, view, display_style):
        try:
            self._ensure()
            idx = 0 if DrawContext.IsTransparentPass() else 1
            for kind, t in self.transforms:
                DrawContext.SetWorldTransform(t)
                for b in self.templates[kind][idx]:
                    DrawContext.FlushBuffer(*b)
            DrawContext.SetWorldTransform(DB.Transform.Identity)
            for b in self.custom_batches[idx]:
                DrawContext.FlushBuffer(*b)
        except Exception:
            try:
                DrawContext.SetWorldTransform(DB.Transform.Identity)
            except Exception:
                pass


class Preview(object):
    """Liga o servidor de pre-visualizacao a uma vista e atualiza o desenho."""

    def __init__(self, doc, view, prm):
        self.prm = prm
        self.server = PreviewServer(view.Id, preview_z(doc, view), prm.plate_len, prm.plate_wid)
        self.registered = False
        self.base_curves = []

    def register(self):
        svc = ExternalServiceRegistry.GetService(ExternalServices.BuiltInExternalServices.DirectContext3DService)
        svc.AddServer(self.server)
        ids = svc.GetActiveServerIds()
        ids.Add(self.server.GetServerId())
        svc.SetActiveServers(ids)
        self.registered = True

    def unregister(self):
        if not self.registered:
            return
        self.registered = False
        self.server.enabled = False
        try:
            svc = ExternalServiceRegistry.GetService(ExternalServices.BuiltInExternalServices.DirectContext3DService)
            ids = svc.GetActiveServerIds()
            if ids.Contains(self.server.GetServerId()):
                ids.Remove(self.server.GetServerId())
                svc.SetActiveServers(ids)
            svc.RemoveServer(self.server.GetServerId())
        except Exception:
            pass

    def show_curves(self, curves):
        if not curves:
            self.server.set_layout([], [], [], [])
            return 0
        full, fills, edges, relief = layout_graphics(curves, self.prm)
        self.server.set_layout(full, fills, edges, relief)
        return len(full) + len(fills)

    def update(self, line_elements):
        curves, _ = core.model_curves_geometry(line_elements)
        self.base_curves = curves
        return self.show_curves(curves)

    def show_live(self, live_curves):
        """Mostra as linhas ja desenhadas junto com o trecho em andamento."""
        return self.show_curves(list(self.base_curves) + list(live_curves))


def _user32():
    import ctypes
    return ctypes.windll.user32


def cursor_on_view(uidoc, view, revit_hwnd):
    """Ponto de planta (x, y) sob o cursor, ou None se o cursor nao estiver na vista."""
    try:
        u = _user32()
        if u.GetForegroundWindow() != revit_hwnd:
            return None
        uiv = None
        for x in uidoc.GetOpenUIViews():
            if x.ViewId == view.Id:
                uiv = x
                break
        if uiv is None:
            return None
        clr.AddReference("System.Windows.Forms")
        from System.Windows.Forms import Cursor
        pos = Cursor.Position
        r = uiv.GetWindowRectangle()
        if not (r.Left <= pos.X <= r.Right and r.Top <= pos.Y <= r.Bottom):
            return None
        a, b = uiv.GetZoomCorners()
        rd = view.RightDirection
        up = view.UpDirection
        ax, bx = a.DotProduct(rd), b.DotProduct(rd)
        ay, by = a.DotProduct(up), b.DotProduct(up)
        fx = float(pos.X - r.Left) / max(1, r.Right - r.Left)
        fy = float(pos.Y - r.Top) / max(1, r.Bottom - r.Top)
        su = min(ax, bx) + fx * abs(bx - ax)
        sv = max(ay, by) - fy * abs(by - ay)
        p = rd.Multiply(su).Add(up.Multiply(sv))
        return (p.X, p.Y)
    except Exception:
        return None


def cursor_ray(uidoc, view, revit_hwnd):
    """Raio da vista sob o cursor: (origem no plano da vista, ViewDirection), ou None.

    Funciona em plantas e em vistas 3D/cortes sem perspectiva.
    """
    try:
        if getattr(view, "IsPerspective", False):
            return None
        u = _user32()
        if u.GetForegroundWindow() != revit_hwnd:
            return None
        uiv = None
        for x in uidoc.GetOpenUIViews():
            if x.ViewId == view.Id:
                uiv = x
                break
        if uiv is None:
            return None
        clr.AddReference("System.Windows.Forms")
        from System.Windows.Forms import Cursor
        pos = Cursor.Position
        r = uiv.GetWindowRectangle()
        if not (r.Left <= pos.X <= r.Right and r.Top <= pos.Y <= r.Bottom):
            return None
        a, b = uiv.GetZoomCorners()
        rd = view.RightDirection
        up = view.UpDirection
        vd = view.ViewDirection
        ax, bx = a.DotProduct(rd), b.DotProduct(rd)
        ay, by = a.DotProduct(up), b.DotProduct(up)
        fx = float(pos.X - r.Left) / max(1, r.Right - r.Left)
        fy = float(pos.Y - r.Top) / max(1, r.Bottom - r.Top)
        su = min(ax, bx) + fx * abs(bx - ax)
        sv = max(ay, by) - fy * abs(by - ay)
        sz = a.DotProduct(vd)
        p = rd.Multiply(su).Add(up.Multiply(sv)).Add(vd.Multiply(sz))
        return p, vd, (pos.X, pos.Y)
    except Exception:
        return None


def _xyz_batches(tris, lines):
    """tris: (a, b, c, (r, g, b), transp); lines: (a, b, (r, g, b)). Retorna (transp, opacos)."""
    fmt = VertexFormat(VertexFormatBits.PositionColored)
    eff = EffectInstance(VertexFormatBits.PositionColored)
    transparent = []
    for chunk in _chunks(tris, MAX_VERTS // 3):
        nv = len(chunk) * 3
        vb = VertexBuffer(nv * VertexPositionColored.GetSizeInFloats())
        vb.Map(nv * VertexPositionColored.GetSizeInFloats())
        vs = vb.GetVertexStreamPositionColored()
        for a, b, c, col, tr in chunk:
            cw = DB.ColorWithTransparency(col[0], col[1], col[2], tr)
            vs.AddVertex(VertexPositionColored(a, cw))
            vs.AddVertex(VertexPositionColored(b, cw))
            vs.AddVertex(VertexPositionColored(c, cw))
        vb.Unmap()
        nt = len(chunk)
        isz = nt * IndexTriangle.GetSizeInShortInts()
        ib = IndexBuffer(isz)
        ib.Map(isz)
        ist = ib.GetIndexStreamTriangle()
        for i in range(nt):
            ist.AddTriangle(IndexTriangle(3 * i, 3 * i + 1, 3 * i + 2))
        ib.Unmap()
        transparent.append((vb, nv, ib, isz, fmt, eff, PrimitiveType.TriangleList, 0, nt))
    opaque = []
    for chunk in _chunks(lines, MAX_VERTS // 2):
        nv = len(chunk) * 2
        vb = VertexBuffer(nv * VertexPositionColored.GetSizeInFloats())
        vb.Map(nv * VertexPositionColored.GetSizeInFloats())
        vs = vb.GetVertexStreamPositionColored()
        for a, b, col in chunk:
            cw = DB.ColorWithTransparency(col[0], col[1], col[2], 0)
            vs.AddVertex(VertexPositionColored(a, cw))
            vs.AddVertex(VertexPositionColored(b, cw))
        vb.Unmap()
        nl = len(chunk)
        isz = nl * IndexLine.GetSizeInShortInts()
        ib = IndexBuffer(isz)
        ib.Map(isz)
        ist = ib.GetIndexStreamLine()
        for i in range(nl):
            ist.AddLine(IndexLine(2 * i, 2 * i + 1))
        ib.Unmap()
        opaque.append((vb, nv, ib, isz, fmt, eff, PrimitiveType.LineList, 0, nl))
    return transparent, opaque


class GhostServer(IDirectContext3DServer):
    """Desenho temporario 3D (triangulos e linhas em XYZ) em uma vista."""

    def __init__(self, view_id):
        self.guid = Guid.NewGuid()
        self.view_id = view_id
        self.tris = []
        self.lines = []
        self.outline = None
        self.batches = None
        self.enabled = True

    def GetServerId(self):
        return self.guid

    def GetServiceId(self):
        return ExternalServices.BuiltInExternalServices.DirectContext3DService

    def GetName(self):
        return "Piso Tatil - Fantasma"

    def GetVendorId(self):
        return "PisoTatil"

    def GetDescription(self):
        return "Pre-visualizacao de colocacao"

    def GetApplicationId(self):
        return ""

    def GetSourceId(self):
        return ""

    def UsesHandles(self):
        return False

    def CanExecute(self, view):
        return self.enabled and view.Id == self.view_id and bool(self.tris or self.lines)

    def GetBoundingBox(self, view):
        if self.outline is None:
            return DB.Outline(DB.XYZ(0, 0, 0), DB.XYZ(1, 1, 1))
        return self.outline

    def UseInTransparentPass(self, view):
        return True

    def set(self, tris, lines):
        pts = [p for t in tris for p in t[:3]] + [p for l in lines for p in l[:2]]
        if pts:
            self.outline = DB.Outline(DB.XYZ(min(p.X for p in pts) - 1, min(p.Y for p in pts) - 1, min(p.Z for p in pts) - 1),
                                      DB.XYZ(max(p.X for p in pts) + 1, max(p.Y for p in pts) + 1, max(p.Z for p in pts) + 1))
        else:
            self.outline = None
        self.tris = tris
        self.lines = lines
        self.batches = None

    def RenderScene(self, view, display_style):
        try:
            if self.batches is None:
                self.batches = _xyz_batches(self.tris, self.lines)
            idx = 0 if DrawContext.IsTransparentPass() else 1
            for b in self.batches[idx]:
                DrawContext.FlushBuffer(*b)
        except Exception:
            pass

    def register(self):
        svc = ExternalServiceRegistry.GetService(ExternalServices.BuiltInExternalServices.DirectContext3DService)
        svc.AddServer(self)
        ids = svc.GetActiveServerIds()
        ids.Add(self.guid)
        svc.SetActiveServers(ids)

    def unregister(self):
        self.enabled = False
        try:
            svc = ExternalServiceRegistry.GetService(ExternalServices.BuiltInExternalServices.DirectContext3DService)
            ids = svc.GetActiveServerIds()
            if ids.Contains(self.guid):
                ids.Remove(self.guid)
                svc.SetActiveServers(ids)
            svc.RemoveServer(self.guid)
        except Exception:
            pass


def key_down(vk):
    try:
        return (_user32().GetAsyncKeyState(vk) & 0x8001) != 0
    except Exception:
        return False
