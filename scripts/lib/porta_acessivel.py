# -*- coding: utf-8 -*-
"""Porta acessivel (ABNT NBR 9050:2020).

Le a porta clicada e confere:
  - vao livre >= 0,80 m e altura >= 2,10 m (6.11.2.4, admite-se -20 mm);
  - espaco livre contiguo a macaneta: 0,60 m do lado em que a porta abre
    (puxar) e 0,30 m do outro lado (empurrar) (6.11.2.2);
  - porta de sanitario/vestiario abrindo para fora (7.5 f).
Oferece adequar (trocar o tipo para folha de 0,90 m, inverter o sentido,
deslocar a porta na parede) e coloca:
  - puxador horizontal 0,40 m, 0,10 m da dobradica, na altura da macaneta,
    no lado oposto ao da abertura (4.6.6.3 / 6.11.2.7 / Fig. 86);
  - revestimento resistente a impacto ate 0,40 m do piso no lado oposto ao
    da abertura (6.11.2.6 / Fig. 86);
  - placa tatil/Braille na parede ao lado da macaneta, 0,10 m do batente,
    na faixa de 1,20 m a 1,60 m (5.4.1 a / Fig. 62);
  - placa visual centralizada na folha (5.4.1 b).
As familias sao geradas pelo plugin (nao precisam existir no projeto).

Sistema local da porta (pes): u ao longo da parede (HandOrientation),
v perpendicular a parede (FacingOrientation), origem no ponto de insercao.
"""
import math
import os
import tempfile

import clr
clr.AddReference("System")
from System.Collections.Generic import List

try:
    from pyrevit import DB
except Exception:
    from Autodesk.Revit import DB

import barras_pcd as bp

CM, MM, M = bp.CM, bp.MM, bp.M
VAO_MIN = 0.80 * M
VAO_TOL = 20 * MM            # 6.11.2.4: admite-se menos 20 mm nos vaos livres
H_MIN = 2.10 * M
REQ_PULL = 0.60 * M          # 6.11.2.2: porta abre contra o deslocamento (puxar)
REQ_PUSH = 0.30 * M          # 6.11.2.2: porta abre no sentido do deslocamento (empurrar)
TAG = u"NBR 9050 - Porta"

SANIT_KW = [u"sanit", u"banh", u"wc", u"w.c", u"lavabo", u"vestiar", u"toalete", u"toilet", u"ducha"]
CIRC_KW = [u"circula", u"corredor", u"hall", u"espera", u"recep", u"saguao", u"acesso", u"foyer",
           u"varanda", u"externa", u"embarque", u"passeio", u"calcada"]

PUX_MAT = (bp.MAT_NAME, (196, 198, 202))
TACT_MAT = (u"NBR9050 - Placa t\u00e1til (grafite)", (55, 58, 64))
VIS_MAT = (u"NBR9050 - Placa visual (azul)", (0, 82, 160))


class Params(object):
    def __init__(self):
        self.width_target = 0.90 * M   # folha usada ao adequar
        self.flip_sanit = True         # sanitario: abrir para fora (7.5 f)
        self.shift = True              # deslocar a porta para garantir 0,60 / 0,30 m
        self.pux_mode = "sanit"        # "sanit", "todas", "nenhuma"
        self.pux_h = 0.90 * M          # eixo do puxador (0,80 a 1,10 m)
        self.pux_d = 30 * MM           # 25 a 35 mm
        self.pux_gap = 40 * MM         # afastamento da folha (40 mm)
        self.pux_L = 0.40 * M
        self.kick = True
        self.kick_h = 0.40 * M
        self.kick_both = False         # opcional (a norma so pede no lado oposto a abertura)
        self.sign_mode = "sanit"       # "sanit", "todas", "nenhuma"
        self.door_sign = True          # placa visual na folha
        self.sign_w = 0.20 * M
        self.sign_h = 0.20 * M
        self.sign_bottom = 1.30 * M    # placa de 1,30 a 1,50 m (faixa 1,20 a 1,60 m)
        self.replace = True


# ---------------------------------------------------------------- utilidades
def _sgn(x):
    return 1 if x >= 0 else -1


def _has(txt, kws):
    t = bp.norm_txt(txt)
    return any(k in t for k in kws)


def _room_label(room):
    if room is None:
        return u"(sem ambiente / externo)"
    nm = room.get_Parameter(DB.BuiltInParameter.ROOM_NAME)
    nm = nm.AsString() if nm else u""
    return u"{} {}".format(nm or u"", room.Number or u"").strip()


def side_name(s):
    return u"lado A" if s > 0 else u"lado B"


def _seg_hit(p, d, a, b):
    """Distancia t >= 0 ao longo do raio p + t d ate o segmento ab (2D) ou None."""
    e = (b[0] - a[0], b[1] - a[1])
    den = d[0] * e[1] - d[1] * e[0]
    if abs(den) < 1e-12:
        return None
    w = (a[0] - p[0], a[1] - p[1])
    t = (w[0] * e[1] - w[1] * e[0]) / den
    s = (w[0] * d[1] - w[1] * d[0]) / den
    if t >= -1e-6 and -1e-6 <= s <= 1 + 1e-6:
        return max(t, 0.0)
    return None


def _room_edges(room):
    edges = []
    try:
        loops = room.GetBoundarySegments(DB.SpatialElementBoundaryOptions()) or []
    except Exception:
        loops = []
    for loop in loops:
        for sg in loop:
            pts = list(sg.GetCurve().Tessellate())
            for a, b in zip(pts[:-1], pts[1:]):
                edges.append(((a.X, a.Y), (b.X, b.Y)))
    return edges


# ---------------------------------------------------------------- analise
class Leaf(object):
    def __init__(self, u0, u1, vp, vn, z0, z1):
        self.u0, self.u1 = u0, u1
        self.vp, self.vn = vp, vn     # faces com normal +v / -v
        self.z0, self.z1 = z0, z1
        self.hinge = u0
        self.swing = 1
        self.kick = set()
        self.from_arc = False

    @property
    def width(self):
        return self.u1 - self.u0

    @property
    def thick(self):
        return abs(self.vp - self.vn)

    @property
    def latch(self):
        return self.u1 if abs(self.hinge - self.u0) < abs(self.hinge - self.u1) else self.u0

    @property
    def into(self):
        """Sentido (+1/-1 em u) da dobradica para a macaneta."""
        return _sgn(self.latch - self.hinge)

    @property
    def vao(self):
        return self.width - self.thick

    def face(self, s):
        return self.vp if s > 0 else self.vn


class DoorA(object):
    pass


def door_kind(door):
    t = bp.norm_txt(bp.el_name(door))
    if any(k in t for k in (u"correr", u"sanfon", u"slid", u"desliz", u"camar")):
        return "correr"
    if u"vaiv" in t:
        return "vaivem"
    if any(k in t for k in (u"pivot", u"giratori", u"revolv", u"basculan", u"enrol", u"veneziana")):
        return "outra"
    return "abrir"


def _dim(el, bip):
    p = el.get_Parameter(bip)
    if p is not None and p.HasValue and p.StorageType == DB.StorageType.Double:
        return p
    return None


def size_params(door):
    """(parametro largura, parametro altura) - da instancia se existir, senao do tipo."""
    return [_dim(door, bip) or _dim(door.Symbol, bip)
            for bip in (DB.BuiltInParameter.DOOR_WIDTH, DB.BuiltInParameter.DOOR_HEIGHT)]


def plan_view(doc, door, active=None):
    lid = bp.idval(door.LevelId)
    if isinstance(active, DB.ViewPlan) and not active.IsTemplate and active.GenLevel is not None and \
            bp.idval(active.GenLevel.Id) == lid:
        return active
    for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan):
        if v.IsTemplate or v.ViewType != DB.ViewType.FloorPlan or v.GenLevel is None:
            continue
        if bp.idval(v.GenLevel.Id) == lid:
            return v
    return None


def _faces(door, lp, f, h):
    opt = DB.Options()
    opt.DetailLevel = DB.ViewDetailLevel.Fine
    out = []
    geom = door.get_Geometry(opt)
    if geom is None:
        return out
    for s in bp._iter_solids(geom):
        for fc in s.Faces:
            if not isinstance(fc, DB.PlanarFace):
                continue
            nd = fc.FaceNormal.DotProduct(f)
            if abs(nd) < 0.99:
                continue
            us, zs = [], []
            for loop in fc.EdgeLoops:
                for e in loop:
                    for p in e.Tessellate():
                        us.append((p - lp).DotProduct(h))
                        zs.append(p.Z)
            if not us:
                continue
            box = (max(us) - min(us)) * (max(zs) - min(zs))
            out.append({"n": _sgn(nd), "v": (fc.Origin - lp).DotProduct(f),
                        "u0": min(us), "u1": max(us), "z0": min(zs), "z1": max(zs),
                        "fill": fc.Area / box if box > 1e-9 else 0.0})
    return out


def _arcs(door, view, lp, f, h):
    out = []
    if view is None:
        return out
    opt = DB.Options()
    opt.View = view

    def walk(g):
        for o in g:
            if isinstance(o, DB.GeometryInstance):
                walk(o.GetInstanceGeometry())
            elif isinstance(o, DB.Arc) and o.Radius > 0.30 * M:
                c = o.Center
                m = o.Evaluate(0.5, True)
                sw = (m - c).DotProduct(f)
                if abs(sw) > 1e-3:
                    out.append(((c - lp).DotProduct(h), _sgn(sw), o.Radius))
    try:
        g = door.get_Geometry(opt)
        if g is not None:
            walk(g)
    except Exception:
        pass
    return out


def _candidates(faces, W, zf):
    """Pares de faces (+v / -v) que formam folhas: altas, cheias (sem furo de batente) e ate a largura da porta."""
    tall = [x for x in faces if x["z1"] - x["z0"] >= 1.5 * M and x["z0"] - zf < 0.15 * M and
            x["fill"] >= 0.75 and 0.25 * M <= x["u1"] - x["u0"] <= W + 4 * CM]
    out = []
    for p in [x for x in tall if x["n"] > 0]:
        best = None
        for q in [x for x in tall if x["n"] < 0]:
            if abs(p["u0"] - q["u0"]) > 2 * CM or abs(p["u1"] - q["u1"]) > 2 * CM:
                continue
            th = p["v"] - q["v"]
            if 3 * MM <= th <= 12 * CM and (best is None or th < best[0]):
                best = (th, q)
        if best is None:
            continue
        q = best[1]
        lf = Leaf(min(p["u0"], q["u0"]), max(p["u1"], q["u1"]), p["v"], q["v"],
                  min(p["z0"], q["z0"]), max(p["z1"], q["z1"]))
        if not any(abs(o.u0 - lf.u0) < 1 * CM and abs(o.u1 - lf.u1) < 1 * CM for o in out):
            out.append(lf)
    return out


def _pick_leaves(cands, arcs):
    """Escolhe as folhas: pelo arco de abertura (dobradica e raio) ou, sem arco, as maiores sem sobreposicao."""
    leaves = []
    for uc, sw, r in arcs:
        best = None
        for c in cands:
            if c in leaves:
                continue
            for edge in (c.u0, c.u1):
                if abs(edge - uc) < 8 * CM:
                    sc = abs(c.width - r)
                    if sc < 12 * CM and (best is None or sc < best[0]):
                        best = (sc, c, edge)
        if best is not None:
            lf = best[1]
            lf.hinge, lf.swing, lf.from_arc = best[2], sw, True
            leaves.append(lf)
    if not leaves:
        for c in sorted(cands, key=lambda x: -x.width):
            if all(min(o.u1, c.u1) - max(o.u0, c.u0) < 2 * CM for o in leaves):
                leaves.append(c)
    leaves.sort(key=lambda x: x.u0)
    return leaves


def _mark_kick(leaves, faces, zf):
    """Revestimento ja existente na familia (faces baixas de ate ~0,40 m)."""
    for x in faces:
        if x["z0"] - zf > 5 * CM or not (0.20 * M <= x["z1"] - zf <= 0.60 * M):
            continue
        for lf in leaves:
            ov = min(lf.u1, x["u1"]) - max(lf.u0, x["u0"])
            if ov > 0.5 * lf.width:
                vc = (lf.vp + lf.vn) / 2.0
                if abs(x["v"] - vc) > lf.thick / 2.0 - 1 * MM:
                    lf.kick.add(_sgn(x["v"] - vc))


def analyze(doc, door, view=None):
    da = DoorA()
    da.door = door
    da.id = bp.idval(door.Id)
    da.kind = door_kind(door)
    da.name = bp.el_name(door)
    pw, ph_ = size_params(door)
    da.pW, da.pH = pw, ph_
    da.W = pw.AsDouble() if pw else 0.0
    da.H = ph_.AsDouble() if ph_ else 0.0
    da.lp = door.Location.Point
    f = door.FacingOrientation
    h = door.HandOrientation
    da.f = DB.XYZ(f.X, f.Y, 0).Normalize()
    da.h = DB.XYZ(h.X, h.Y, 0).Normalize()
    da.zf = da.lp.Z
    da.level = doc.GetElement(door.LevelId)
    wall = door.Host
    da.wall = wall if isinstance(wall, DB.Wall) else None
    da.ww = da.wall.Width if da.wall is not None else 0.15 * M
    da.vc = 0.0
    try:
        crv = da.wall.Location.Curve
        pr = crv.Project(DB.XYZ(da.lp.X, da.lp.Y, crv.GetEndPoint(0).Z))
        if pr is not None:
            q = pr.XYZPoint
            da.vc = DB.XYZ(q.X - da.lp.X, q.Y - da.lp.Y, 0).DotProduct(da.f)
    except Exception:
        pass

    faces = _faces(door, da.lp, da.f, da.h)
    tall = [x for x in faces if x["z1"] - x["z0"] >= 1.5 * M]
    da.frame = max([da.W / 2.0] + [max(abs(x["u0"]), abs(x["u1"])) for x in tall])
    pv_ = plan_view(doc, door, view)
    arcs = _arcs(door, pv_, da.lp, da.f, da.h) if da.kind in ("abrir", "vaivem") else []
    da.leaves = _pick_leaves(_candidates(faces, da.W, da.zf), arcs)
    da.guessed = False
    if not da.leaves:
        t = 3.5 * CM
        da.leaves = [Leaf(-da.W / 2.0, da.W / 2.0, da.vc + t / 2.0, da.vc - t / 2.0, da.zf, da.zf + da.H)]
        da.guessed = True
    _mark_kick(da.leaves, faces, da.zf)
    for lf in da.leaves:
        if lf.from_arc:
            continue
        # convencao das familias do Revit: dobradica do lado -Hand, abre para +Facing
        if len(da.leaves) == 1:
            lf.hinge = lf.u0
        else:
            lf.hinge = lf.u0 if (lf.u0 + lf.u1) < 0 else lf.u1
        lf.swing = 1
    da.main = max(da.leaves, key=lambda x: x.width)
    if da.W <= 0:
        da.W = sum(x.width for x in da.leaves)
    if da.H <= 0:
        da.H = da.main.z1 - da.main.z0

    # ambientes dos dois lados
    phase = doc.GetElement(door.CreatedPhaseId)
    if phase is None:
        phase = list(doc.Phases)[-1]
    da.rooms = {}
    for s in (1, -1):
        p = da.lp + da.f * (da.vc + s * (da.ww / 2.0 + 0.40 * M))
        p = DB.XYZ(p.X, p.Y, da.zf + 1.0 * M)
        r = None
        try:
            r = doc.GetRoomAtPoint(p, phase)
        except Exception:
            r = None
        if r is None:
            try:
                r = doc.GetRoomAtPoint(p)
            except Exception:
                r = None
        da.rooms[s] = r
    da.labels = dict((s, _room_label(da.rooms[s])) for s in (1, -1))
    sanit = [s for s in (1, -1) if da.rooms[s] is not None and _has(_room_label(da.rooms[s]), SANIT_KW)]
    if len(sanit) == 2:
        sanit = [min(sanit, key=lambda s: da.rooms[s].Area)]
    da.sanit_side = sanit[0] if sanit else None
    da.is_sanit = da.sanit_side is not None
    da.approach = approach_side(da)
    da.edges = dict((s, _room_edges(da.rooms[s]) if da.rooms[s] is not None else []) for s in (1, -1))
    return da


def approach_side(da):
    if da.sanit_side is not None:
        return -da.sanit_side
    circ = [s for s in (1, -1) if da.rooms[s] is not None and _has(_room_label(da.rooms[s]), CIRC_KW)]
    if len(circ) == 1:
        return circ[0]
    none_ = [s for s in (1, -1) if da.rooms[s] is None]
    if len(none_) == 1:
        return none_[0]
    if da.rooms[1] is not None and da.rooms[-1] is not None:
        return 1 if da.rooms[1].Area >= da.rooms[-1].Area else -1
    return 1


def free_along(da, s, u_start, direction):
    """Espaco livre (pes) no lado s, do ponto u_start ao longo de u no sentido direction. None = sem ambiente."""
    edges = da.edges.get(s) or []
    if not edges:
        return None
    p = da.lp + da.h * u_start + da.f * (da.vc + s * (da.ww / 2.0 + 5 * CM))
    d = da.h * direction
    best = None
    for a, b in edges:
        t = _seg_hit((p.X, p.Y), (d.X, d.Y), a, b)
        if t is not None and (best is None or t < best):
            best = t
    return best


# ---------------------------------------------------------------- plano
class Plan(object):
    def __init__(self):
        self.issues = []
        self.fixes = []
        self.warns = []
        self.info = []
        self.items = []
        self.flip = False
        self.newW = None
        self.newH = None
        self.shift = 0.0          # pes, positivo = para o lado da dobradica
        self.swing = 1


def _ceil_cm(x):
    return math.ceil(x * 30.48 - 1e-6) / 30.48


def design(da, prm, adequar):
    pl = Plan()
    lf = da.main
    pl.swing = lf.swing
    single = len(da.leaves) == 1 and da.kind == "abrir"

    pl.info.append(u"Folha {} x {} (tipo '{}'), espessura da folha {}.".format(
        bp.fmt_m(da.W), bp.fmt_m(da.H), DB.Element.Name.GetValue(da.door.Symbol), bp.fmt_cm(lf.thick)))
    pl.info.append(u"Lado A: {}   |   Lado B: {}".format(da.labels[1], da.labels[-1]))
    if da.kind in ("abrir", "vaivem"):
        pl.info.append(u"Abre para o {} ({}){}.".format(
            side_name(lf.swing), da.labels[lf.swing], u"" if lf.from_arc else u" - sentido estimado"))
    if da.guessed:
        pl.warns.append(u"N\u00e3o reconheci a folha na geometria da fam\u00edlia; posi\u00e7\u00f5es estimadas pela largura do tipo.")

    # 1) vao livre e altura (6.11.2.4 / 6.11.2.7)
    if da.kind == "correr":
        vao = da.W
        vtxt = u"v\u00e3o livre (folha de correr) {}".format(bp.fmt_m(vao))
    else:
        if len(da.leaves) == 1:
            vao = min(lf.width, da.W) - lf.thick      # largura nominal da porta = vao entre batentes
        else:
            vao = max(x.vao for x in da.leaves)
        vtxt = u"v\u00e3o livre estimado {} (porta {} - espessura {} da folha aberta a 90\u00b0)".format(
            bp.fmt_m(vao), bp.fmt_m(min(lf.width, da.W) if len(da.leaves) == 1 else lf.width), bp.fmt_cm(lf.thick))
    need_w = vao < VAO_MIN - VAO_TOL - 1e-6
    need_h = da.H < H_MIN - VAO_TOL - 1e-6
    pl.info.append(vtxt[0].upper() + vtxt[1:] + u".")
    if need_w:
        pl.issues.append(u"V\u00e3o livre menor que 0,80 m: {} (6.11.2.4).".format(vtxt))
    if need_h:
        pl.issues.append(u"Altura {} menor que 2,10 m (6.11.2.4).".format(bp.fmt_m(da.H)))
    dW = 0.0
    if (need_w or need_h) and adequar:
        if single or da.kind == "correr":
            tw = da.W
            if need_w:
                tw = max(prm.width_target, _ceil_cm(VAO_MIN + (lf.thick if da.kind != "correr" else 0.0)))
            th = max(da.H, H_MIN)
            pl.newW, pl.newH = tw, th
            dW = tw - da.W
            pl.fixes.append(u"Trocar a porta para {} x {} (novo tipo na mesma fam\u00edlia).".format(
                bp.fmt_m(tw), bp.fmt_m(th)))
        else:
            pl.warns.append(u"Porta de duas folhas: troque o tipo manualmente para que uma folha tenha v\u00e3o \u2265 0,80 m.")

    # 2) sanitario abre para fora (7.5 f)
    if da.is_sanit and da.kind in ("abrir", "vaivem"):
        if lf.swing == da.sanit_side:
            pl.issues.append(u"Porta do sanit\u00e1rio/vesti\u00e1rio abre para dentro ({}): deve abrir para o lado externo (7.5 f).".format(
                da.labels[da.sanit_side]))
            if adequar and prm.flip_sanit:
                pl.flip = True
                pl.swing = -lf.swing
                pl.fixes.append(u"Inverter o sentido de abertura (abrir para {}).".format(da.labels[-da.sanit_side]))

    # 3) espaco ao lado da macaneta (6.11.2.2)
    if single:
        req = {pl.swing: REQ_PULL, -pl.swing: REQ_PUSH}
        fm = max(da.frame - lf.width / 2.0, 0.0) + 1 * CM
        fl = dict((s, free_along(da, s, lf.latch, lf.into)) for s in (1, -1))
        fh = dict((s, free_along(da, s, lf.hinge, -lf.into)) for s in (1, -1))
        short = []
        for s in (1, -1):
            if fl[s] is None:
                continue
            pl.info.append(u"Livre ao lado da ma\u00e7aneta, {} ({}): {} (m\u00edn. {}).".format(
                side_name(s), u"puxar" if s == pl.swing else u"empurrar", bp.fmt_m(fl[s]), bp.fmt_m(req[s])))
            if fl[s] < req[s] - 1 * CM:
                short.append(s)
        # deslocamento x (positivo = para a dobradica): livre_macaneta - dW/2 + x >= req ; livre_dobradica - dW/2 - x >= fm
        lo = max([req[s] - fl[s] + dW / 2.0 for s in (1, -1) if fl[s] is not None] + [-1e9])
        hi = min([fh[s] - dW / 2.0 - fm for s in (1, -1) if fh[s] is not None] + [1e9])
        for s in short:
            pl.issues.append(u"Espa\u00e7o ao lado da ma\u00e7aneta no {} ({}) = {}: m\u00ednimo {} (6.11.2.2).".format(
                side_name(s), da.labels[s], bp.fmt_m(fl[s]), bp.fmt_m(req[s])))
        if adequar and prm.shift:
            x = 0.0
            if lo <= hi + 1e-6:
                x = max(lo, min(0.0, hi))               # menor deslocamento que atende tudo
                x = math.copysign(_ceil_cm(abs(x)), x)
            else:
                x = 0.0                                  # deslocar nao resolve: nao mexe
                if short or lo > 0:
                    pl.warns.append(u"N\u00e3o h\u00e1 parede suficiente para garantir {} / {} ao lado da ma\u00e7aneta: preveja abertura autom\u00e1tica (6.11.2.2).".format(
                        bp.fmt_m(REQ_PULL), bp.fmt_m(REQ_PUSH)))
            if abs(x) >= 1 * CM - 1e-6:
                pl.shift = x
                pl.fixes.append(u"Deslocar a porta {} na parede, para o lado {}.".format(
                    bp.fmt_cm(abs(x)), u"da dobradi\u00e7a" if x > 0 else u"da ma\u00e7aneta"))
        elif short:
            pl.warns.append(u"Sem os espa\u00e7os livres ao lado da ma\u00e7aneta, a norma pede abertura autom\u00e1tica (6.11.2.2).")
    elif da.kind == "abrir":
        pl.info.append(u"Porta de duas folhas: espa\u00e7o ao lado da ma\u00e7aneta n\u00e3o verificado.")

    # 4) itens que nao da para modelar
    if da.kind == "vaivem":
        pl.warns.append(u"Porta vaiv\u00e9m: precisa de visor de 0,20 m de largura, base entre 0,40 e 0,90 m e topo \u2265 1,50 m (6.11.2.8).")
    if u"vidro" in bp.norm_txt(da.name):
        pl.warns.append(u"Porta de vidro em circula\u00e7\u00e3o: faixa de sinaliza\u00e7\u00e3o visual cont\u00ednua (6.11.2.13).")
    if da.kind in ("outra",):
        pl.warns.append(u"Tipo de porta n\u00e3o usual para rota acess\u00edvel: confira manualmente.")
    pl.warns.append(u"Confira a ma\u00e7aneta: tipo alavanca, \u2265 100 mm, entre 0,80 e 1,10 m do piso (4.6.6.1 / 6.11.2.6).")

    # 5) acessorios
    swing_after = pl.swing
    if needs_pux(da, prm):
        pl.items.append(u"Puxador horizontal {} \u00f8{} mm a {} do piso, a 0,10 m da dobradi\u00e7a, face do {} ({}).".format(
            bp.fmt_m(prm.pux_L), int(round(prm.pux_d * 304.8)), bp.fmt_m(prm.pux_h), side_name(-swing_after),
            da.labels[-swing_after]))
    if prm.kick and da.kind in ("abrir", "vaivem"):
        if -swing_after in lf.kick:
            pl.info.append(u"A fam\u00edlia da porta j\u00e1 tem revestimento resistente a impacto no lado oposto \u00e0 abertura.")
        else:
            pl.items.append(u"Revestimento resistente a impacto at\u00e9 {} do piso, face do {} ({}).".format(
                bp.fmt_m(prm.kick_h), side_name(-swing_after), da.labels[-swing_after]))
        if prm.kick_both and swing_after not in lf.kick:
            pl.items.append(u"Revestimento tamb\u00e9m na face do {} ({}) - opcional, al\u00e9m da norma.".format(
                side_name(swing_after), da.labels[swing_after]))
    if needs_sign(da, prm):
        pl.items.append(u"Placa t\u00e1til/Braille {}x{} cm na parede ao lado da ma\u00e7aneta, {} ({}), de {} a {} do piso.".format(
            int(round(prm.sign_w * 30.48)), int(round(prm.sign_h * 30.48)), side_name(da.approach), da.labels[da.approach],
            bp.fmt_m(prm.sign_bottom), bp.fmt_m(prm.sign_bottom + prm.sign_h)))
        if prm.door_sign and da.kind in ("abrir", "vaivem", "correr"):
            pl.items.append(u"Placa visual centralizada na folha, {} ({}).".format(side_name(da.approach), da.labels[da.approach]))
    return pl


def needs_pux(da, prm):
    if da.kind != "abrir" or prm.pux_mode == "nenhuma":
        return False
    return da.is_sanit or prm.pux_mode == "todas"


def needs_sign(da, prm):
    if prm.sign_mode == "nenhuma":
        return False
    return da.is_sanit or prm.sign_mode == "todas"


# ---------------------------------------------------------------- geometria dos acessorios
FAM_SUFFIX = u" - Acess\u00edvel NBR 9050"
SIG_TAG = u"NBR 9050 #"
SUBCAT = u"Acess\u00f3rios NBR 9050"


def _fmat(fdoc, name, color):
    for m in DB.FilteredElementCollector(fdoc).OfClass(DB.Material):
        if DB.Element.Name.GetValue(m) == name:
            return m.Id
    mid = DB.Material.Create(fdoc, name)
    mat = fdoc.GetElement(mid)
    mat.Color = DB.Color(color[0], color[1], color[2])
    return mid


def _rounded_plate(w, h, t, r):
    """Placa no plano XZ (X centrado, Z de 0 a h), espessura t em +Y, cantos arredondados r."""
    x0, x1, z0, z1 = -w / 2.0, w / 2.0, 0.0, h
    P = DB.XYZ
    loop = DB.CurveLoop()
    loop.Append(DB.Line.CreateBound(P(x0 + r, 0, z0), P(x1 - r, 0, z0)))
    loop.Append(DB.Arc.Create(P(x1 - r, 0, z0 + r), r, -math.pi / 2, 0.0, DB.XYZ.BasisX, DB.XYZ.BasisZ))
    loop.Append(DB.Line.CreateBound(P(x1, 0, z0 + r), P(x1, 0, z1 - r)))
    loop.Append(DB.Arc.Create(P(x1 - r, 0, z1 - r), r, 0.0, math.pi / 2, DB.XYZ.BasisX, DB.XYZ.BasisZ))
    loop.Append(DB.Line.CreateBound(P(x1 - r, 0, z1), P(x0 + r, 0, z1)))
    loop.Append(DB.Arc.Create(P(x0 + r, 0, z1 - r), r, math.pi / 2, math.pi, DB.XYZ.BasisX, DB.XYZ.BasisZ))
    loop.Append(DB.Line.CreateBound(P(x0, 0, z1 - r), P(x0, 0, z0 + r)))
    loop.Append(DB.Arc.Create(P(x0 + r, 0, z0 + r), r, math.pi, 1.5 * math.pi, DB.XYZ.BasisX, DB.XYZ.BasisZ))
    loops = List[DB.CurveLoop]()
    loops.Add(loop)
    try:
        return DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, DB.XYZ.BasisY, t)
    except Exception:
        return DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, DB.XYZ.BasisY.Negate(), t)


def _disk_y(x, z, r, t):
    loops = List[DB.CurveLoop]()
    loops.Add(bp._circle(DB.XYZ(x, 0, z), r, DB.XYZ.BasisX, DB.XYZ.BasisZ))
    return DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, DB.XYZ.BasisY, t)


def pux_solids(prm):
    """X ao longo da folha, Y saindo da folha, Z para cima; origem na face da folha, no eixo do puxador."""
    L = prm.pux_L
    r = prm.pux_d / 2.0
    a = prm.pux_gap + r
    R = min(2.0 * CM, a * 0.8)
    out = [bp._sweep(bp._fillet_path([(-L / 2, 0, 0), (-L / 2, a, 0), (L / 2, a, 0), (L / 2, 0, 0)], R), r)]
    for x in (-L / 2, L / 2):
        out.append(_disk_y(x, 0.0, 2.5 * CM, 0.5 * CM))
    return out


def _dots(prm):
    """Relevo simbolico (cela Braille) na placa tatil."""
    out = []
    rr = 0.75 * MM
    t = 3 * MM
    for i in range(3):
        for j in range(2):
            x = (j - 0.5) * 2.5 * MM       # cela centrada: igual se a porta for espelhada
            z = prm.sign_h - 3 * CM - i * 2.5 * MM
            loops = List[DB.CurveLoop]()
            loops.Add(bp._circle(DB.XYZ(x, t, z), rr, DB.XYZ.BasisX, DB.XYZ.BasisZ))
            out.append(DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, DB.XYZ.BasisY, 0.8 * MM))
    return out


def _frame(da, u, v, z_abs, out_sign):
    """Transformacao do sistema da peca (X ao longo da face, Y saindo da face, Z para cima) para o mundo."""
    p = da.lp + da.h * u + da.f * v
    n = da.f * out_sign
    tf = DB.Transform.Identity
    tf.Origin = DB.XYZ(p.X, p.Y, z_abs)
    tf.BasisX = DB.XYZ(n.Y, -n.X, 0)
    tf.BasisY = DB.XYZ(n.X, n.Y, 0)
    tf.BasisZ = DB.XYZ.BasisZ
    return tf


def _rect(x0, y0, x1, y1):
    """Retangulo encostado na face (y0): so os 3 lados livres - o lado da face ja e a linha da folha.
    Primitivas de planta: ('L', p, q) linha / ('A', p, q, meio) arco."""
    P = [(x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return [("L", p, q) for p, q in zip(P[:-1], P[1:])]


def _qarc(c, rad, a0, a1):
    """Arco de centro c, raio rad, do angulo a0 ao a1 (graus)."""
    def pt(a):
        t = math.radians(a)
        return (c[0] + rad * math.cos(t), c[1] + rad * math.sin(t))
    return ("A", pt(a0), pt(a1), pt((a0 + a1) / 2.0))


def _pux_outline(prm):
    """Contorno em planta do puxador (sistema da peca: X ao longo da folha, Y saindo da folha).
    Tubo com as dobras arredondadas (mesmo raio do 3D), parede externa e interna, e as duas
    canoplas de fixacao com o tubo entrando nelas."""
    L = prm.pux_L
    r = prm.pux_d / 2.0
    a = prm.pux_gap + r
    R = min(2.0 * CM, a * 0.8)          # raio da dobra no eixo do tubo (igual a pux_solids)
    fr = 2.5 * CM                        # raio da canopla
    ft = 0.5 * CM                        # espessura da canopla
    cr = 2 * MM                          # arredondamento da canopla
    xl, xr = -L / 2.0, L / 2.0
    cl, cr_ = (xl + R, a - R), (xr - R, a - R)
    out = []
    for off in (r, -r):                  # parede externa (+r) e interna (-r) do tubo
        ro = R + off
        out.append([("L", (xl - off, ft), (xl - off, a - R)),
                    _qarc(cl, ro, 180.0, 90.0),
                    ("L", (xl + R, a + off), (xr - R, a + off)),
                    _qarc(cr_, ro, 90.0, 0.0),
                    ("L", (xr + off, a - R), (xr + off, ft))])
    for x in (xl, xr):                   # canoplas: o tubo entra nelas
        out.append([("L", (x + fr, 0.0), (x + fr, ft - cr)),
                    _qarc((x + fr - cr, ft - cr), cr, 0.0, 90.0),
                    ("L", (x + fr - cr, ft), (x + r, ft)),
                    ("L", (x - r, ft), (x - fr + cr, ft)),
                    _qarc((x - fr + cr, ft - cr), cr, 90.0, 180.0),
                    ("L", (x - fr, ft - cr), (x - fr, 0.0))])
    return out


def open_rotation(da, lf):
    """Rotacao (mundo) que leva a folha fechada para a posicao aberta a 90 graus, como na planta da porta."""
    pivot = da.lp + da.h * lf.hinge + da.f * lf.face(lf.swing)
    a = da.h * lf.into
    b = da.f * lf.swing
    ang = math.pi / 2.0 if a.X * b.Y - a.Y * b.X > 0 else -math.pi / 2.0
    return DB.Transform.CreateRotationAtPoint(DB.XYZ.BasisZ, ang, DB.XYZ(pivot.X, pivot.Y, 0.0))


def accessory_parts(da, prm):
    """Pecas: (solido no sistema da peca, transformacao peca->mundo, material, planta).
    planta = None (aparece normal) ou (rotacao de abertura, contornos 2D da peca): a peca 3D fica
    oculta em planta e o contorno e desenhado sobre a folha aberta. Retorna (pecas, itens, avisos).
    Todas as pecas sao simetricas em X no seu sistema (podem ser espelhadas sem mudar de lugar)."""
    parts, items, warns = [], [], []
    lf = da.main
    sp = -lf.swing
    leaf_plan = da.kind in ("abrir", "vaivem")
    if needs_pux(da, prm):
        u = lf.hinge + lf.into * (0.10 * M + prm.pux_L / 2.0)
        tf = _frame(da, u, lf.face(sp), da.zf + prm.pux_h, sp)
        rot = open_rotation(da, lf)
        for k, s in enumerate(pux_solids(prm)):
            parts.append((s, tf, PUX_MAT, (rot, _pux_outline(prm) if k == 0 else [])))
        items.append(u"puxador horizontal")
    if prm.kick and da.kind in ("abrir", "vaivem"):
        n = 0
        for l in da.leaves:
            sides = [-l.swing] + ([l.swing] if getattr(prm, "kick_both", False) else [])
            for s in sides:
                if s in l.kick:
                    continue
                w = l.width - 6 * MM
                z0 = max(l.z0, da.zf)
                tf = _frame(da, (l.u0 + l.u1) / 2.0, l.face(s), z0, s)
                parts.append((bp._box(-w / 2.0, w / 2.0, 0.0, 2 * MM, 0.0, da.zf + prm.kick_h - z0), tf, PUX_MAT,
                              (open_rotation(da, l), [_rect(-w / 2.0, 0.0, w / 2.0, 2 * MM)])))
                n += 1
        if n:
            items.append(u"revestimento contra impacto" + (u" ({} faces)".format(n) if n > 1 else u""))
    if needs_sign(da, prm):
        a = da.approach
        u, warn = _sign_u(da, prm, a)
        if warn:
            warns.append(warn)
        if u is not None:
            tf = _frame(da, u, da.vc + a * da.ww / 2.0, da.zf + prm.sign_bottom, a)
            parts.append((_rounded_plate(prm.sign_w, prm.sign_h, 3 * MM, 1 * CM), tf, TACT_MAT, None))
            for s in _dots(prm):
                parts.append((s, tf, PUX_MAT, None))
            items.append(u"placa t\u00e1til/Braille na parede ({})".format(da.labels[a]))
        if prm.door_sign and da.kind in ("abrir", "vaivem", "correr"):
            if len(da.leaves) == 1 or da.kind == "correr":
                u, v = (lf.u0 + lf.u1) / 2.0, lf.face(a)
                pl = (open_rotation(da, lf), [_rect(-prm.sign_w / 2.0, 0.0, prm.sign_w / 2.0, 2 * MM)]) \
                    if leaf_plan else None
            else:
                u, v = 0.0, max(l.face(a) * a for l in da.leaves) * a
                pl = None
            tf = _frame(da, u, v, da.zf + prm.sign_bottom, a)
            parts.append((_rounded_plate(prm.sign_w, prm.sign_h, 2 * MM, 1 * CM), tf, VIS_MAT, pl))
            items.append(u"placa visual na folha")
    return parts, items, warns


def _fam_arcs(fdoc):
    out = []
    for ce in DB.FilteredElementCollector(fdoc).OfClass(DB.CurveElement):
        try:
            c = ce.GeometryCurve
        except Exception:
            continue
        if isinstance(c, DB.Arc) and c.Radius > 0.30 * M:
            out.append((c.Center, c.Evaluate(0.5, True)))
    return out


def _inst_arcs(door, view, ti):
    out = []
    if view is None:
        return out
    opt = DB.Options()
    opt.View = view

    def walk(g):
        for o in g:
            if isinstance(o, DB.GeometryInstance):
                walk(o.GetInstanceGeometry())
            elif isinstance(o, DB.Arc) and o.Radius > 0.30 * M:
                out.append((ti.OfPoint(o.Center), ti.OfPoint(o.Evaluate(0.5, True))))
    try:
        g = door.get_Geometry(opt)
        if g is not None:
            walk(g)
    except Exception:
        pass
    return out


def _ylevels(solids, tf=None):
    res = set()
    for s in solids:
        for fc in s.Faces:
            if isinstance(fc, DB.PlanarFace) and fc.Area > 1.0 / (0.3048 * 0.3048):
                n = fc.FaceNormal
                o = fc.Origin
                if tf is not None:
                    n, o = tf.OfVector(n), tf.OfPoint(o)
                if abs(n.Y) > 0.99:
                    res.add((int(round(o.Y * 304.8)), 1 if n.Y > 0 else -1))
    return res


def family_map(doc, door, fdoc, view):
    """Transformacao mundo -> coordenadas do documento da familia (inclui o espelhamento das inversoes)."""
    ti = door.GetTransform().Inverse
    best, best_sc = (1, 1), -1
    ia = _inst_arcs(door, plan_view(doc, door, view), ti)
    fa = _fam_arcs(fdoc)
    if ia and fa:
        # o arco da familia pode estar no tamanho de outro tipo: compara so o lado da dobradica (X do
        # centro) e o sentido de abertura (Y do meio do arco em relacao ao centro)
        ci, mi = ia[0]
        cf, mf = fa[0]
        sy = 1 if (mi.Y - ci.Y) * (mf.Y - cf.Y) > 0 else -1
        if abs(ci.X) > 5 * CM and abs(cf.X) > 5 * CM:
            sx = 1 if ci.X * cf.X > 0 else -1
        else:
            sx = 1
        best, best_sc = (sx, sy), 1
    if best_sc <= 0:
        # sem arco: compara as faces grandes paralelas a parede (lado da folha)
        try:
            inst = []
            for g in door.get_Geometry(DB.Options()):
                if isinstance(g, DB.GeometryInstance):
                    inst += [s for s in g.GetInstanceGeometry() if isinstance(s, DB.Solid)]
            iy = _ylevels(inst, ti)
            fs = []
            for el in DB.FilteredElementCollector(fdoc).WhereElementIsNotElementType():
                try:
                    gg = el.get_Geometry(DB.Options())
                except Exception:
                    gg = None
                if gg is not None:
                    fs += list(bp._iter_solids(gg))
            fy = _ylevels(fs)

            def score(sg):
                return sum(1 for y, n in iy if any(abs(sg * y2 - y) <= 6 and sg * n2 == n for y2, n2 in fy))
            best = (1, 1) if score(1) >= score(-1) else (1, -1)
        except Exception:
            best = (1, 1)
    s = DB.Transform.Identity
    s.BasisX = DB.XYZ(best[0], 0, 0)
    s.BasisY = DB.XYZ(0, best[1], 0)
    return s.Multiply(ti)


def family_parts(parts, mp):
    """Leva as pecas para o documento da familia; se a transformacao espelha, inverte o X da peca (simetrica).
    Retorna [(solido, material, oculta_em_planta, [(p1, p2) linhas de planta em Z=0])]."""
    out = []
    for solid, tf, mat, plan in parts:
        t = mp.Multiply(tf)
        if t.Determinant < 0:
            t.BasisX = t.BasisX.Negate()
        segs = []
        if plan is not None:
            rot, polys = plan
            def fam_pt(xy):
                q = mp.OfPoint(rot.OfPoint(tf.OfPoint(DB.XYZ(xy[0], xy[1], 0.0))))
                return DB.XYZ(q.X, q.Y, 0.0)
            for shape in polys:
                for prim in shape:
                    segs.append((prim[0],) + tuple(fam_pt(p) for p in prim[1:]))
        out.append((DB.SolidUtils.CreateTransformed(solid, t), mat, plan is not None, segs))
    return out


def _signature(fam_parts, prm):
    vals = [u"v3"]
    for s, mat, hide, segs in fam_parts:
        bb = s.GetBoundingBox()
        c = bb.Transform.OfPoint((bb.Min + bb.Max) / 2.0)
        vals.append(u"{}:{:.0f},{:.0f},{:.0f},{:.0f},{}".format(mat[0][-6:], c.X * 304.8, c.Y * 304.8, c.Z * 304.8,
                                                              s.Volume * 1e5, len(segs)))
        for sg in segs:
            p, q = sg[1], sg[2]
            vals.append(u"{}{:.0f},{:.0f}".format(sg[0], (p.X + q.X) * 152.4, (p.Y + q.Y) * 152.4))
    vals.sort()
    h = 0
    for ch in u"|".join(vals):
        h = (h * 131 + ord(ch)) & 0xFFFFFFFF
    return u"{}{:08x}".format(SIG_TAG, h)


def _base_family_name(fam):
    nm = fam.Name
    k = nm.find(FAM_SUFFIX)
    return nm[:k] if k >= 0 else nm


def _type_comment(sym):
    p = sym.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_COMMENTS)
    return (p.AsString() or u"") if p else u""


def find_accessible_family(doc, base, sig):
    """Familia ja criada com os mesmos acessorios (mesma assinatura). Retorna (familia, nome livre)."""
    prefix = base + FAM_SUFFIX
    names = set()
    for f in DB.FilteredElementCollector(doc).OfClass(DB.Family):
        if not f.Name.startswith(prefix):
            continue
        names.add(f.Name)
        for sid in f.GetFamilySymbolIds():
            if _type_comment(doc.GetElement(sid)).startswith(sig):
                return f, f.Name
    return None, names


def fill_and_load(doc, fdoc, tname, name, fam_parts, sig, desc):
    """Deixa so o tipo tname, poe os acessorios no documento da familia e carrega como familia nova."""
    t = DB.Transaction(fdoc, u"Acess\u00f3rios NBR 9050")
    t.Start()
    fm = fdoc.FamilyManager
    keep = None
    for ft in list(fm.Types):
        if ft.Name == tname:
            keep = ft
    if keep is None:
        t.RollBack()
        raise Exception(u"tipo '{}' n\u00e3o encontrado na fam\u00edlia".format(tname))
    for ft in list(fm.Types):
        if ft.Name != tname:
            fm.CurrentType = ft
            fm.DeleteCurrentType()
    fm.CurrentType = keep
    sub = None
    try:
        cat = fdoc.OwnerFamily.FamilyCategory
        sub = cat.SubCategories.get_Item(SUBCAT) if cat.SubCategories.Contains(SUBCAT) else \
            fdoc.Settings.Categories.NewSubcategory(cat, SUBCAT)
    except Exception:
        sub = None
    sketch = None
    style = None
    if sub is not None:
        try:
            style = sub.GetGraphicsStyle(DB.GraphicsStyleType.Projection)
        except Exception:
            style = None
    tol = fdoc.Application.ShortCurveTolerance
    for solid, mat, hide, segs in fam_parts:
        ff = DB.FreeFormElement.Create(fdoc, solid)
        p = ff.get_Parameter(DB.BuiltInParameter.MATERIAL_ID_PARAM)
        if p and not p.IsReadOnly:
            p.Set(_fmat(fdoc, mat[0], mat[1]))
        if sub is not None:
            try:
                ff.Subcategory = sub
            except Exception:
                pass
        if hide:
            # na planta a peca 3D (na folha fechada) some; aparece o contorno sobre a folha aberta
            vis = DB.FamilyElementVisibility(DB.FamilyElementVisibilityType.Model)
            vis.IsShownInTopBottom = False
            ff.SetVisibility(vis)
        for sg in segs:
            a, b = sg[1], sg[2]
            if a.DistanceTo(b) <= tol:
                continue
            if sketch is None:
                sketch = DB.SketchPlane.Create(fdoc, DB.Plane.CreateByNormalAndOrigin(DB.XYZ.BasisZ, DB.XYZ.Zero))
            try:
                crv = DB.Arc.Create(a, b, sg[3]) if sg[0] == "A" else DB.Line.CreateBound(a, b)
            except Exception:
                crv = DB.Line.CreateBound(a, b)
            sc = fdoc.FamilyCreate.NewSymbolicCurve(crv, sketch)
            if style is not None:
                try:
                    sc.LineStyle = style
                except Exception:
                    pass
    for bip, val in ((DB.BuiltInParameter.ALL_MODEL_TYPE_COMMENTS, sig + u" " + desc),
                     (DB.BuiltInParameter.ALL_MODEL_DESCRIPTION, desc)):
        fp = fm.get_Parameter(bip)
        if fp is not None:
            try:
                fm.Set(fp, val[:250])
            except Exception:
                pass
    t.Commit()
    folder = os.path.join(tempfile.gettempdir(), u"NBR9050_portas")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    so = DB.SaveAsOptions()
    so.OverwriteExistingFile = True
    try:
        fdoc.SaveAs(os.path.join(folder, name + u".rfa"), so)
    except Exception as ex:
        # sem salvar com nome novo, carregar substituiria a familia original: nao carrega
        raise Exception(u"n\u00e3o consegui salvar a c\u00f3pia da fam\u00edlia ({})".format(ex))
    return fdoc.LoadFamily(doc, bp._LoadOpts())


def _sig_symbol(doc, fam, sig):
    ids = list(fam.GetFamilySymbolIds())
    for sid in ids:
        s = doc.GetElement(sid)
        if _type_comment(s).startswith(sig):
            return s
    return doc.GetElement(ids[0]) if ids else None


# ---------------------------------------------------------------- aplicar
class _Fail(DB.IFailuresPreprocessor):
    def __init__(self):
        self.errors = []

    def PreprocessFailures(self, accessor):
        for fm in accessor.GetFailureMessages():
            if fm.GetSeverity() == DB.FailureSeverity.Warning:
                accessor.DeleteWarning(fm)
            else:
                try:
                    self.errors.append(fm.GetDescriptionText())
                except Exception:
                    self.errors.append(u"erro")
        if self.errors:
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def _run(doc, name, action):
    """Executa action() numa transacao. Retorna (ok, mensagens de erro)."""
    t = DB.Transaction(doc, name)
    h = _Fail()
    t.Start()
    opts = t.GetFailureHandlingOptions()
    opts.SetFailuresPreprocessor(h)
    opts.SetClearAfterRollback(True)
    t.SetFailureHandlingOptions(opts)
    try:
        action()
    except Exception as ex:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        return False, [u"{}".format(ex)]
    st = t.Commit()
    return st == DB.TransactionStatus.Committed, h.errors


def _type_name(W, H):
    return u"{}x{}".format(int(round(W * 30.48)), int(round(H * 30.48)))


def set_size(doc, door, W, H):
    """Ajusta largura/altura: na instancia se o parametro for dela, senao troca/duplica o tipo."""
    sym = door.Symbol
    pw_i = _dim(door, DB.BuiltInParameter.DOOR_WIDTH)
    ph_i = _dim(door, DB.BuiltInParameter.DOOR_HEIGHT)
    if pw_i is not None and not pw_i.IsReadOnly:
        pw_i.Set(W)
        if ph_i is not None and not ph_i.IsReadOnly:
            ph_i.Set(H)
        return u"inst\u00e2ncia"
    tol = 3 * MM
    for sid in sym.Family.GetFamilySymbolIds():
        s = doc.GetElement(sid)
        pw, ph = _dim(s, DB.BuiltInParameter.DOOR_WIDTH), _dim(s, DB.BuiltInParameter.DOOR_HEIGHT)
        if pw and ph and abs(pw.AsDouble() - W) < tol and abs(ph.AsDouble() - H) < tol:
            door.Symbol = s
            return DB.Element.Name.GetValue(s)
    names = set(DB.Element.Name.GetValue(doc.GetElement(i)) for i in sym.Family.GetFamilySymbolIds())
    nm = _type_name(W, H)
    if nm in names:
        nm = nm + u" - NBR 9050"
    k = 2
    base = nm
    while nm in names:
        nm = u"{} ({})".format(base, k)
        k += 1
    new = sym.Duplicate(nm)
    pw, ph = _dim(new, DB.BuiltInParameter.DOOR_WIDTH), _dim(new, DB.BuiltInParameter.DOOR_HEIGHT)
    if pw is None or pw.IsReadOnly:
        raise Exception(u"a largura da fam\u00edlia '{}' n\u00e3o pode ser alterada".format(sym.Family.Name))
    pw.Set(W)
    if ph is not None and not ph.IsReadOnly:
        ph.Set(H)
    door.Symbol = new
    return nm


def old_items(doc, door_id):
    pref = u"{} {} -".format(TAG, door_id)
    out = []
    for bic in (DB.BuiltInCategory.OST_SpecialityEquipment, DB.BuiltInCategory.OST_GenericModel,
                getattr(DB.BuiltInCategory, "OST_Signage", DB.BuiltInCategory.OST_GenericModel)):
        for el in DB.FilteredElementCollector(doc).OfCategory(bic).WhereElementIsNotElementType():
            c = el.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
            if c is not None and (c.AsString() or u"").startswith(pref):
                out.append(el.Id)
    seen, res = set(), []
    for i in out:
        if bp.idval(i) not in seen:
            seen.add(bp.idval(i))
            res.append(i)
    return res




def _sign_u(da, prm, a):
    """Posicao u do centro da placa tatil na parede (lado a). Retorna (u, aviso)."""
    lf = da.main
    if len(da.leaves) == 1:
        d = lf.into                       # lado da macaneta
    else:
        look = da.f * (-a)                # quem chega olha para a porta
        right = DB.XYZ(look.Y, -look.X, 0)
        d = _sgn(right.DotProduct(da.h))  # portas duplas: ao lado da porta direita (5.4.1 c)
    ext = max(max(abs(l.u0), abs(l.u1)) for l in da.leaves)
    for dd in (d, -d):
        if len(da.leaves) == 1:
            leaf_edge = lf.latch if dd == lf.into else lf.hinge
        else:
            leaf_edge = dd * ext
        edge = dd * max(da.frame, abs(leaf_edge))          # face externa do batente/alizar
        free = free_along(da, a, leaf_edge, dd)
        if free is None or free >= abs(edge - leaf_edge) + 0.10 * M + prm.sign_w - 1e-6:
            warn = None if dd == d else u"sem parede ao lado da ma\u00e7aneta: placa t\u00e1til colocada do lado da dobradi\u00e7a"
            return edge + dd * (0.10 * M + prm.sign_w / 2.0), warn
    return None, u"sem parede livre ao lado da porta para a placa t\u00e1til (instale no batente)"



def _back_to_original(doc, door):
    """Se a porta ja esta numa familia criada pelo plugin, volta para a familia original (mesmo tipo)."""
    fam = door.Symbol.Family
    if FAM_SUFFIX not in fam.Name:
        return None
    base = bp.find_family(doc, _base_family_name(fam))
    tname = DB.Element.Name.GetValue(door.Symbol)
    target = None
    if base is not None:
        for sid in base.GetFamilySymbolIds():
            s = doc.GetElement(sid)
            if DB.Element.Name.GetValue(s) == tname:
                target = s
    if target is None:
        raise Exception(u"a porta j\u00e1 usa a fam\u00edlia acess\u00edvel '{}' e a fam\u00edlia original (tipo '{}') n\u00e3o est\u00e1 no projeto".format(
            fam.Name, tname))

    def act():
        if not target.IsActive:
            target.Activate()
        door.Symbol = target
    ok, errs = _run(doc, u"Voltar para a fam\u00edlia original", act)
    if not ok:
        raise Exception(u"; ".join(errs) or u"falha ao trocar a fam\u00edlia")
    return fam.Name


def apply(doc, door, plan, prm, view=None, adequar=False):
    res = {"ajustes": [], "itens": [], "removidos": 0, "erros": [], "avisos": [], "criadas": [], "familia": None}
    _back_to_original(doc, door)
    da0 = analyze(doc, door, view)
    if adequar and (plan.flip or plan.newW or abs(plan.shift) > 1e-6):
        lf = da0.main

        def act():
            if abs(plan.shift) > 1e-6:
                DB.ElementTransformUtils.MoveElement(doc, door.Id, da0.h * (-lf.into * plan.shift))
            if plan.newW:
                res["tipo"] = set_size(doc, door, plan.newW, plan.newH or da0.H)
            if plan.flip:
                door.flipFacing()
        ok, errs = _run(doc, u"Adequar porta (NBR 9050)", act)
        if ok:
            res["ajustes"] = list(plan.fixes)
        else:
            res["erros"].append(u"N\u00e3o consegui adequar a porta ({}). Acess\u00f3rios colocados na posi\u00e7\u00e3o atual.".format(
                u"; ".join(errs) or u"erro do Revit"))
            res.pop("tipo", None)
    da = analyze(doc, door, view)
    parts, items, warns = accessory_parts(da, prm)
    res["avisos"] += warns
    old = old_items(doc, da.id) if prm.replace else []
    sym = None
    if parts:
        base = _base_family_name(door.Symbol.Family)
        try:
            fdoc = doc.EditFamily(door.Symbol.Family)
        except Exception as ex:
            raise Exception(u"n\u00e3o consigo editar a fam\u00edlia '{}' ({})".format(base, ex))
        try:
            fam_parts = family_parts(parts, family_map(doc, door, fdoc, view))
            sig = _signature(fam_parts, prm)
            fam, names = find_accessible_family(doc, base, sig)
            if fam is None:
                stem = u"{}{} {}".format(base, FAM_SUFFIX, _type_name(da.W, da.H))
                name, k = stem, 2
                while name in names:
                    name = u"{} ({})".format(stem, k)
                    k += 1
                desc = u"Porta acess\u00edvel com " + u", ".join(items) + u" (ABNT NBR 9050:2020)"
                fam = fill_and_load(doc, fdoc, DB.Element.Name.GetValue(door.Symbol), name, fam_parts, sig, desc)
                if fam is None:
                    raise Exception(u"falha ao carregar a fam\u00edlia {}".format(name))
                res["criadas"].append(fam.Name)
        finally:
            fdoc.Close(False)
        sym = _sig_symbol(doc, fam, sig)
        res["familia"] = fam.Name
        res["itens"] = items

    def swap():
        if old:
            doc.Delete(List[DB.ElementId](old))
            res["removidos"] = len(old)
        if sym is not None:
            if not sym.IsActive:
                sym.Activate()
            door.Symbol = sym

    if old or sym is not None:
        ok, errs = _run(doc, u"Porta acess\u00edvel (NBR 9050)", swap)
        if not ok:
            raise Exception(u"; ".join(errs) or u"falha ao trocar a porta pela fam\u00edlia acess\u00edvel")
    return res
