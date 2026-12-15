# -*- coding: utf-8 -*-
"""Barras de apoio PCD em sanitarios acessiveis (ABNT NBR 9050:2020, secao 7).

Le o ambiente clicado, acha as bacias sanitarias e os lavatorios, confere
alturas e distancias contra a norma, propoe a adequacao (mover / elevar a
loucas) e coloca as barras de apoio nas posicoes e alturas da norma.

As familias das barras sao geradas pelo proprio plugin a partir do template
de familia do Revit (nao precisam existir no projeto nem no template).

Medidas internas em pes (unidade do Revit). Sistema local de cada louca:
  O  = ponto na face da parede do fundo, no eixo da louca
  t  = direcao da parede do fundo
  n  = normal da parede apontando para dentro do ambiente (eixo da louca)
"""
import math
import os
import tempfile

import clr
clr.AddReference("System")
from System import Int64
from System.Collections.Generic import List

try:
    from pyrevit import DB
except Exception:
    from Autodesk.Revit import DB


CM = 1.0 / 30.48
MM = 1.0 / 304.8
M = 1.0 / 0.3048
TOL = 1.0 * CM          # 7.2: tolerancia +-10 mm
EPS = 1.0 * MM          # folga numerica para limites absolutos
FAM_PREFIX = u"NBR9050 - "
MAT_NAME = u"NBR9050 - A\u00e7o inox escovado"
BAR_COMMENT = u"NBR 9050"

# Cotas das Figuras 106 a 111 (adulto / infantil)
ADULTO = {"nome": u"adulto", "A": 0.75 * M, "A1": 0.89 * M, "B": 0.40 * M,
          "C": 0.46 * M, "D": 0.30 * M, "rim": (0.43 * M, 0.45 * M)}
INFANTIL = {"nome": u"infantil", "A": 0.60 * M, "A1": 0.72 * M, "B": 0.25 * M,
            "C": 0.36 * M, "D": 0.15 * M, "rim": None}

KIND_NAMES = {
    "reta_h": u"Barra de apoio reta horizontal",
    "reta_v": u"Barra de apoio reta vertical",
    "u_lat": u"Barra de apoio lateral fixa",
    "u_art": u"Barra de apoio lateral articulada",
    "u_lav": u"Barra de apoio para lavat\u00f3rio",
}


class Params(object):
    def __init__(self):
        self.tube_d = 3.5 * CM        # 7.6.3: 30 a 45 mm
        self.gap = 4.0 * CM           # 7.6.1: 40 mm livres ate a face interna
        self.axis_ref = "parede"      # "parede" (Fig. 100/101) ou "face" (texto 7.7.2.2.1)
        self.lav_mode = "horizontal"  # barras do lavatorio: "horizontal" ou "vertical"
        self.remove_existing = True
        self.lav_top = 0.80 * M       # altura de adequacao do lavatorio (7.5 e)
        self.draw_circle = False      # desenhar o circulo de giro 1,50 m (7.5 a / 4.3.4)

    @property
    def r(self):
        return self.tube_d / 2.0

    @property
    def axis_off(self):
        return self.gap + self.tube_d / 2.0


# ---------------------------------------------------------------- utilidades
def eid(i):
    return DB.ElementId(Int64(int(i)))


def idval(elid):
    try:
        return elid.Value
    except Exception:
        return elid.IntegerValue


def fmt_m(v_ft):
    return (u"{:.2f}".format(v_ft * 0.3048)).replace(u".", u",") + u" m"


def fmt_cm(v_ft):
    return (u"{:.1f}".format(v_ft * 30.48)).replace(u".", u",") + u" cm"


_ACC = {u"\u00e1": u"a", u"\u00e0": u"a", u"\u00e2": u"a", u"\u00e3": u"a", u"\u00e9": u"e",
        u"\u00ea": u"e", u"\u00ed": u"i", u"\u00f3": u"o", u"\u00f4": u"o", u"\u00f5": u"o",
        u"\u00fa": u"u", u"\u00fc": u"u", u"\u00e7": u"c"}


def norm_txt(s):
    s = (s or u"").lower()
    return u"".join(_ACC.get(c, c) for c in s)


def el_name(el):
    try:
        if isinstance(el, DB.FamilyInstance):
            s = el.Symbol
            return u"{} {}".format(s.Family.Name, DB.Element.Name.GetValue(s))
        return DB.Element.Name.GetValue(el)
    except Exception:
        return u""


def ceil5(x_ft):
    """Arredonda para cima em multiplos de 5 cm."""
    return math.ceil(x_ft * 0.3048 * 20.0 - 1e-6) / 20.0 * M


def floor5(x_ft):
    return math.floor(x_ft * 0.3048 * 20.0 + 1e-6) / 20.0 * M


# vetores 2D (tuplas)
def add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def mul(a, k):
    return (a[0] * k, a[1] * k)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def vlen(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1])


def vnorm(a):
    l = vlen(a)
    return (a[0] / l, a[1] / l) if l > 1e-12 else (0.0, 0.0)


def xy(p):
    return (p.X, p.Y)


# ---------------------------------------------------------------- ambiente
class WallSeg(object):
    def __init__(self, a, b):
        self.a = a
        self.b = b
        self.len = vlen(sub(b, a))
        self.t = vnorm(sub(b, a))
        self.n = (-self.t[1], self.t[0])

    def u(self, p):
        return dot(sub(p, self.a), self.t)

    def v(self, p):
        return dot(sub(p, self.a), self.n)


def _collinear(s1, s2):
    d1 = vnorm(sub(s1[1], s1[0]))
    d2 = vnorm(sub(s2[1], s2[0]))
    return abs(cross(d1, d2)) < 1e-3 and dot(d1, d2) > 0 and vlen(sub(s1[1], s2[0])) < 2 * MM


def room_walls(room, z):
    opts = DB.SpatialElementBoundaryOptions()
    opts.SpatialElementBoundaryLocation = DB.SpatialElementBoundaryLocation.Finish
    walls = []
    for loop in room.GetBoundarySegments(opts):
        raw = []
        for s in loop:
            c = s.GetCurve()
            if not isinstance(c, DB.Line):
                continue
            raw.append([xy(c.GetEndPoint(0)), xy(c.GetEndPoint(1))])
        merged = []
        for seg in raw:
            if merged and _collinear(merged[-1], seg):
                merged[-1][1] = seg[1]
            else:
                merged.append(list(seg))
        if len(merged) > 1 and _collinear(merged[-1], merged[0]):
            merged[0][0] = merged[-1][0]
            merged.pop()
        for a, b in merged:
            w = WallSeg(a, b)
            if w.len < 5 * CM:
                continue
            mid = add(a, mul(w.t, w.len / 2.0))
            probe = add(mid, mul(w.n, 3 * CM))
            if not room.IsPointInRoom(DB.XYZ(probe[0], probe[1], z)):
                w.n = (-w.n[0], -w.n[1])
            walls.append(w)
    return walls


def _iter_solids(geom):
    for g in geom:
        if isinstance(g, DB.GeometryInstance):
            for s in _iter_solids(g.GetInstanceGeometry()):
                yield s
        elif isinstance(g, DB.Solid) and g.Volume > 1e-9:
            yield g


def fixture_geometry(el):
    """Pontos (XYZ) das arestas e faces horizontais voltadas para cima (z, area, centro XYZ)."""
    opt = DB.Options()
    opt.DetailLevel = DB.ViewDetailLevel.Fine
    pts, ups = [], []
    geom = el.get_Geometry(opt)
    if geom is not None:
        for s in _iter_solids(geom):
            for e in s.Edges:
                try:
                    pts.extend(list(e.Tessellate()))
                except Exception:
                    pass
            for f in s.Faces:
                if isinstance(f, DB.PlanarFace) and f.FaceNormal.Z > 0.99 and f.Area > 20 * CM * CM:
                    bb = f.GetBoundingBox()
                    uv = DB.UV((bb.Min.U + bb.Max.U) / 2.0, (bb.Min.V + bb.Max.V) / 2.0)
                    try:
                        c = f.Evaluate(uv)
                    except Exception:
                        c = f.Origin
                    ups.append((f.Origin.Z, f.Area, c))
    if not pts:
        bb = el.get_BoundingBox(None)
        if bb:
            for x in (bb.Min.X, bb.Max.X):
                for y in (bb.Min.Y, bb.Max.Y):
                    for zz in (bb.Min.Z, bb.Max.Z):
                        pts.append(DB.XYZ(x, y, zz))
    return pts, ups


TOILET_KW = [u"bacia", u"vaso sanit", u"vaso", u"toilet", u"sanitario"]
LAV_KW = [u"lavat", u"cuba", u"pia ", u"sink", u"basin"]
PART_EXCL = [u"assento", u"parafus", u"tubo", u"ducha", u"valvula", u"registro", u"engate",
             u"sifao", u"torneira", u"acabamento", u"complemento", u"ligacao", u"mictorio",
             u"barra", u"guarda", u"espelho", u"bebedouro", u"porta", u"papel", u"saboneteira",
             u"chuveiro", u"ralo"]
BAR_KW = [u"barra", u"guarda"]

FIX_CATS = [DB.BuiltInCategory.OST_PlumbingFixtures, DB.BuiltInCategory.OST_GenericModel,
            DB.BuiltInCategory.OST_SpecialityEquipment, DB.BuiltInCategory.OST_Furniture]


def classify(el):
    nm = norm_txt(el_name(el)) + u" "
    if any(k in nm for k in BAR_KW):
        return "barra"
    if any(k in nm for k in PART_EXCL):
        return "peca"
    if any(k in nm for k in TOILET_KW):
        return "bacia"
    if any(k in nm for k in LAV_KW):
        return "lav"
    return None


def _bb_center(el):
    bb = el.get_BoundingBox(None)
    if bb is None:
        return None
    return (bb.Min + bb.Max) / 2.0


class Fixture(object):
    pass


def analyze_fixture(el, kind, walls, lvl_z):
    pts, ups = fixture_geometry(el)
    pts = [p for p in pts if p.Z < lvl_z + 2.0 * M]
    if not pts:
        return None
    P = [xy(p) for p in pts]
    cx = (min(p[0] for p in P) + max(p[0] for p in P)) / 2.0
    cy = (min(p[1] for p in P) + max(p[1] for p in P)) / 2.0
    best = None
    for w in walls:
        uc = w.u((cx, cy))
        if uc < -5 * CM or uc > w.len + 5 * CM:
            continue
        g = min(w.v(p) for p in P)
        if g < -15 * CM:
            continue
        if best is None or g < best[0]:
            best = (g, w)
    if best is None:
        return None
    w = best[1]
    us = [w.u(p) for p in P]
    vs = [w.v(p) for p in P]
    fx = Fixture()
    fx.el = el
    fx.kind = kind
    fx.name = el_name(el)
    fx.back = w
    fx.t = w.t
    fx.n = w.n
    u0, u1 = min(us), max(us)
    fx.O = add(w.a, mul(w.t, (u0 + u1) / 2.0))
    fx.halfw = (u1 - u0) / 2.0
    fx.depth = max(vs)
    fx.back_gap = min(vs)
    fx.lvl_z = lvl_z
    fx.pts = pts
    fx.infantil = u"infantil" in norm_txt(fx.name)

    def vloc(p):
        return dot(sub(xy(p), fx.O), fx.n)

    cand = ups if kind == "lav" else [u for u in ups if vloc(u[2]) > 0.35 * fx.depth]
    if cand:
        amax = max(a for _, a, _ in cand)
        fx.rim = max(z for z, a, _ in cand if a >= 0.5 * amax) - lvl_z
    else:
        fx.rim = max(p.Z for p in pts) - lvl_z
    fx.top = max(p.Z for p in pts) - lvl_z
    fx.tank_top = None
    if kind == "bacia":
        back = [p.Z for p in pts if vloc(p) < 0.35 * fx.depth]
        if back and max(back) - lvl_z > 0.55 * M:
            fx.tank_top = max(back) - lvl_z
    fx.base = None
    low = [p for p in pts if p.Z < lvl_z + 5 * CM]
    if low:
        lu = [dot(sub(xy(p), fx.O), fx.t) for p in low]
        lv = [vloc(p) for p in low]
        fx.base = (min(lu), max(lu), max(0.0, min(lv)), max(lv))
    try:
        prm = el.get_Parameter(DB.BuiltInParameter.INSTANCE_ELEVATION_PARAM)
        fx.offset = prm.AsDouble() if prm else 0.0
    except Exception:
        fx.offset = 0.0
    fx.group = [el.Id]
    fx.seat_top = None
    return fx


def local(fx, p2):
    d = sub(p2, fx.O)
    return dot(d, fx.t), dot(d, fx.n)


def attach_parts(fx, parts, lvl_z):
    """Junta assento, parafusos, tubo de ligacao etc. que estao sobre a louca."""
    for el in parts:
        c = _bb_center(el)
        if c is None or c.Z > lvl_z + 1.0 * M:
            continue
        u, v = local(fx, xy(c))
        if abs(u) <= fx.halfw + 3 * CM and -25 * CM <= v <= fx.depth + 3 * CM:
            fx.group.append(el.Id)
            if u"assento" in norm_txt(el_name(el)):
                bb = el.get_BoundingBox(None)
                if bb:
                    z = bb.Max.Z - lvl_z
                    fx.seat_top = z if fx.seat_top is None else max(fx.seat_top, z)


def side_walls(fx, walls):
    """Paredes perpendiculares a do fundo, dos dois lados do eixo: {s: (d, wall)}."""
    res = {}
    for w in walls:
        if w is fx.back or abs(dot(w.t, fx.n)) < 0.98:
            continue
        d = dot(sub(w.a, fx.O), fx.t)
        if abs(d) < 1 * CM:
            continue
        va = dot(sub(w.a, fx.O), fx.n)
        vb = dot(sub(w.b, fx.O), fx.n)
        lo, hi = min(va, vb), max(va, vb)
        if hi < 10 * CM or lo > max(fx.depth, 0.5 * M):
            continue
        if dot(w.n, fx.t) * d > 0:
            continue
        s = 1 if d > 0 else -1
        if s not in res or abs(d) < abs(res[s][0]):
            res[s] = (d, w, hi)
    return res


class Room(object):
    pass


def analyze_room(doc, room):
    rm = Room()
    rm.room = room
    rm.name = room.get_Parameter(DB.BuiltInParameter.ROOM_NAME).AsString() or u"(sem nome)"
    num = room.get_Parameter(DB.BuiltInParameter.ROOM_NUMBER)
    rm.number = num.AsString() if num else u""
    rm.level = room.Level
    lvl_z = rm.level.Elevation
    rm.lvl_z = lvl_z
    zt = lvl_z + 1.0
    rm.walls = room_walls(room, zt)
    rm.edges = []
    for loop in room.GetBoundarySegments(DB.SpatialElementBoundaryOptions()) or []:
        for s in loop:
            pts = list(s.GetCurve().Tessellate())
            for a, b in zip(pts[:-1], pts[1:]):
                rm.edges.append((xy(a), xy(b)))
    toilets, lavs, parts, bars = [], [], [], []
    ids = set()
    for bic in FIX_CATS:
        for el in DB.FilteredElementCollector(doc).OfCategory(bic).WhereElementIsNotElementType():
            if not isinstance(el, DB.FamilyInstance) or idval(el.Id) in ids:
                continue
            c = _bb_center(el)
            if c is None or not room.IsPointInRoom(DB.XYZ(c.X, c.Y, zt)):
                continue
            ids.add(idval(el.Id))
            k = classify(el)
            if k == "bacia":
                toilets.append(el)
            elif k == "lav":
                lavs.append(el)
            elif k == "barra":
                bars.append(el)
            else:
                parts.append(el)
    rm.toilets, rm.lavs, rm.problems = [], [], []
    for el in toilets:
        fx = analyze_fixture(el, "bacia", rm.walls, lvl_z)
        if fx is None:
            rm.problems.append(u"Bacia {} n\u00e3o est\u00e1 encostada em parede, ignorada.".format(idval(el.Id)))
            continue
        attach_parts(fx, parts, lvl_z)
        fx.sides = side_walls(fx, rm.walls)
        rm.toilets.append(fx)
    for el in lavs:
        fx = analyze_fixture(el, "lav", rm.walls, lvl_z)
        if fx is None:
            rm.problems.append(u"Lavat\u00f3rio {} n\u00e3o est\u00e1 encostado em parede, ignorado.".format(idval(el.Id)))
            continue
        attach_parts(fx, [p for p in parts if p.Id not in [g for t in rm.toilets for g in t.group]], lvl_z)
        fx.sides = side_walls(fx, rm.walls)
        rm.lavs.append(fx)
    rm.existing_bars = bars
    return rm


# ---------------------------------------------------------------- projeto (plano)
class Bar(object):
    def __init__(self, kind, L, pos, n, h, note):
        self.kind = kind
        self.L = L            # pes
        self.pos = pos        # ponto 2D na face da parede
        self.n = n            # normal da parede (para dentro do ambiente)
        self.h = h            # altura da origem da familia sobre o nivel
        self.note = note

    @property
    def L_cm(self):
        return int(round(self.L * 30.48))


class Fix(object):
    def __init__(self, ids, move, desc):
        self.ids = ids
        self.move = move      # DB.XYZ
        self.desc = desc
        self.soculo = None    # (pontos 2D, z0, altura)


class Plan(object):
    def __init__(self):
        self.bars = []
        self.fixes = []
        self.issues = []      # nao conformidades
        self.warns = []
        self.info = []


def _obstacle_free(fx, side, rm, du, others):
    """Espaco livre ao lado da bacia (para o M.R. 0,80 x 1,20 da transferencia lateral)."""
    edge = fx.halfw
    best = None
    for s, (d, w, hi) in fx.sides.items():
        if s == side:
            best = abs(d - du) - edge
    for o in others:
        us = [dot(sub(xy(p), fx.O), fx.t) - du for p in o.pts]
        vs = [dot(sub(xy(p), fx.O), fx.n) for p in o.pts]
        if min(vs) > 1.20 * M or max(vs) < 0:
            continue
        near = min(us) if side > 0 else -max(us)
        if near > 0:
            free = near - edge
            best = free if best is None else min(best, free)
    return best


def design_toilet(fx, rm, prm, plan, adequar):
    T = INFANTIL if fx.infantil else ADULTO
    r = prm.r
    tag = u"Bacia {} ({})".format(idval(fx.el.Id), T["nome"])
    rim = fx.rim
    total = max(rim, fx.seat_top or 0.0)
    plan.info.append(u"{}: borda a {} do piso{}{}.".format(
        tag, fmt_m(rim),
        u", com assento {}".format(fmt_m(total)) if fx.seat_top else u"",
        u", caixa acoplada at\u00e9 {}".format(fmt_m(fx.tank_top)) if fx.tank_top else u""))

    # -- altura (7.7.2.1)
    dz = 0.0
    if T["rim"]:
        lo, hi = T["rim"]
        bad = rim < lo - EPS or rim > hi + EPS or total > T["C"] + EPS
        if bad:
            plan.issues.append(u"{}: altura da borda {} (norma 7.7.2.1: 0,43 a 0,45 m sem assento, m\u00e1x. 0,46 m com assento; medido com assento {}).".format(
                tag, fmt_m(rim), fmt_m(total)))
            dz_min = lo - rim
            dz_max = min(hi - rim, T["C"] - total)
            if dz_min <= dz_max + 1e-9:
                dz = max(dz_min, min((lo + hi) / 2.0 - rim, dz_max))
            else:
                plan.warns.append(u"{}: o assento \u00e9 alto demais para a bacia; n\u00e3o d\u00e1 para atender s\u00f3 elevando. Troque a bacia ou o assento.".format(tag))
                dz = 0.0
    elif total > T["C"] + EPS:
        plan.issues.append(u"{}: altura com assento {} (m\u00e1x. 0,36 m para bacia infantil).".format(tag, fmt_m(total)))
        dz = T["C"] - total
    if dz < -EPS and fx.offset + dz < -EPS:
        plan.warns.append(u"{}: est\u00e1 alta demais e j\u00e1 apoiada no piso; n\u00e3o d\u00e1 para baixar automaticamente.".format(tag))
        dz = 0.0

    # -- parede lateral e eixo (7.7.2.2.1 / Fig. 100)
    req = T["B"] + ((prm.gap + prm.tube_d) if prm.axis_ref == "face" else 0.0)
    side = None
    for s, (d, w, hi) in fx.sides.items():
        if abs(d) <= 0.90 * M and (side is None or abs(d) < abs(fx.sides[side][0])):
            side = s
    du = 0.0
    if side is not None:
        d, w, hi = fx.sides[side]
        if abs(abs(d) - req) > TOL:
            plan.issues.append(u"{}: eixo a {} da parede lateral (norma: {} {}).".format(
                tag, fmt_m(abs(d)), fmt_m(req),
                u"- Fig. 100/101" if prm.axis_ref == "parede" else u"= 0,40 m at\u00e9 a face da barra, 7.7.2.2.1"))
            du = d - side * req

    if not adequar:
        dz = 0.0
        du = 0.0
    fx.du = du
    if adequar and (abs(dz) > EPS or abs(du) > EPS):
        mv = DB.XYZ(fx.t[0] * du, fx.t[1] * du, dz)
        parts = []
        if abs(du) > EPS:
            parts.append(u"mover {} na dire\u00e7\u00e3o da parede".format(fmt_cm(abs(du))))
        if abs(dz) > EPS:
            parts.append(u"{} {}".format(u"elevar" if dz > 0 else u"baixar", fmt_cm(abs(dz))))
        f = Fix(list(fx.group), mv, u"{}: {}".format(tag, u" e ".join(parts)))
        if dz > EPS and fx.offset < EPS and fx.base:
            u0, u1, v0, v1 = fx.base
            corners = [(u0 + du, v0), (u1 + du, v0), (u1 + du, v1), (u0 + du, v1)]
            f.soculo = ([add(add(fx.O, mul(fx.t, a)), mul(fx.n, b)) for a, b in corners], fx.lvl_z, dz)
            f.desc += u" (com s\u00f3culo de {}, Fig. 105)".format(fmt_cm(dz))
        plan.fixes.append(f)

    # -- barras (7.7.2.2)
    O = add(fx.O, mul(fx.t, du))
    vf = fx.depth
    A = T["A"]
    if side is not None:
        d, w, hi = fx.sides[side]
        dw = d - du
        wall_pt = add(O, mul(fx.t, dw))
        if hi < vf + 0.50 * M - EPS:
            plan.warns.append(u"{}: a parede lateral acaba a {} do fundo; a barra horizontal lateral precisa ir at\u00e9 {}.".format(
                tag, fmt_m(hi), fmt_m(vf + 0.50 * M)))
        plan.bars.append(Bar("reta_h", 0.80 * M, add(wall_pt, mul(fx.n, vf + 0.50 * M - 0.40 * M)), w.n, A,
                             u"7.7.2.2.1 barra lateral horizontal 0,80 m a {}, ponta 0,50 m \u00e0 frente da bacia".format(fmt_m(A))))
        plan.bars.append(Bar("reta_v", 0.70 * M, add(wall_pt, mul(fx.n, vf + 0.30 * M)), w.n, A + 0.10 * M + 0.35 * M,
                             u"7.7.2.2.1 barra vertical 0,70 m, 0,10 m acima da horizontal, 0,30 m \u00e0 frente da bacia"))
        bar_side = side
        open_side = -side
    else:
        free = {}
        for s in (-1, 1):
            free[s] = _obstacle_free(fx, s, rm, du, [o for o in rm.lavs + rm.toilets if o is not fx])
        bar_side = min((-1, 1), key=lambda s: free[s] if free[s] is not None else 99.0)
        open_side = -bar_side
        Lf = ceil5(vf + 0.20 * M)
        plan.bars.append(Bar("u_lat", Lf, add(O, mul(fx.t, bar_side * T["B"])), fx.n, A,
                             u"7.7.2.2.4 sem parede lateral: barra lateral fixa {} a {} do eixo, ponta 0,20 m \u00e0 frente da bacia".format(
                                 fmt_m(Lf), fmt_m(T["B"]))))

    # barra do fundo (7.7.2.2.2 / 7.7.2.2.3)
    hb = A
    use_art = False
    if fx.tank_top:
        need = fx.tank_top + dz + 0.04 * M + r
        if need > hb:
            hb = need
        if hb > T["A1"] + EPS:
            use_art = True
    if use_art:
        La = ceil5(vf + 0.10 * M)
        plan.bars.append(Bar("u_art", La, add(O, mul(fx.t, open_side * T["B"])), fx.n, A,
                             u"7.7.2.2.3 caixa acoplada alta: barra do fundo substitu\u00edda por barra lateral articulada"))
        plan.info.append(u"{}: caixa acoplada impede a barra do fundo at\u00e9 {}; usei barra articulada.".format(tag, fmt_m(T["A1"])))
    else:
        c = bar_side * (T["D"] - 0.40 * M)
        plan.bars.append(Bar("reta_h", 0.80 * M, add(O, mul(fx.t, c)), fx.n, hb,
                             u"7.7.2.2.2 barra do fundo 0,80 m a {}, {} al\u00e9m do eixo".format(fmt_m(hb), fmt_m(T["D"]))))

    # area de transferencia lateral (7.7.1 / Fig. 103)
    fr = _obstacle_free(fx, open_side, rm, du, [o for o in rm.lavs + rm.toilets if o is not fx])
    if fr is not None and fr < 0.80 * M - TOL:
        plan.warns.append(u"{}: s\u00f3 {} livres ao lado da bacia; a transfer\u00eancia lateral pede o M.R. de 0,80 x 1,20 m (Fig. 103).".format(
            tag, fmt_m(fr)))


def design_lav(fx, rm, prm, plan, adequar):
    r = prm.r
    tag = u"Lavat\u00f3rio {}".format(idval(fx.el.Id))
    rim = fx.rim
    plan.info.append(u"{}: tampo a {} do piso, largura {}, profundidade {}.".format(
        tag, fmt_m(rim), fmt_m(2 * fx.halfw), fmt_m(fx.depth)))
    dz = 0.0
    if rim < 0.78 * M - EPS or rim > 0.80 * M + EPS:
        plan.issues.append(u"{}: superf\u00edcie superior a {} (norma 7.5 e: 0,78 a 0,80 m).".format(tag, fmt_m(rim)))
        dz = prm.lav_top - rim
    if fx.offset + dz < -EPS:
        dz = 0.0
    if not adequar:
        dz = 0.0
    if abs(dz) > EPS:
        plan.fixes.append(Fix(list(fx.group), DB.XYZ(0, 0, dz), u"{}: {} {}".format(
            tag, u"elevar" if dz > 0 else u"baixar", fmt_cm(abs(dz)))))
    top = min(max(rim + dz, 0.78 * M), 0.80 * M)
    vf = fx.depth
    Lb = ceil5(vf + 0.10 * M)
    if Lb > vf + 0.20 * M:
        Lb = floor5(vf + 0.20 * M)
    off = fx.halfw + prm.gap + r
    for s in (-1, 1):
        sw = fx.sides.get(s)
        if sw and abs(sw[0]) < off + r + 1 * CM:
            d, w, hi = sw
            if abs(d) > 0.50 * M + TOL:
                plan.warns.append(u"{}: barra vertical na parede lateral fica a {} do eixo (m\u00e1x. 0,50 m, 7.8.1 f).".format(tag, fmt_m(abs(d))))
            plan.bars.append(Bar("reta_v", 0.40 * M, add(add(fx.O, mul(fx.t, d)), mul(fx.n, vf * 0.5)), w.n,
                                 0.90 * M + 0.20 * M,
                                 u"7.8.1 e/f barra vertical 0,40 m a 0,90 m na parede lateral (sem espa\u00e7o para barra horizontal)"))
        elif prm.lav_mode == "vertical" and off <= 0.50 * M + TOL:
            plan.bars.append(Bar("reta_v", 0.40 * M, add(fx.O, mul(fx.t, s * off)), fx.n, 0.90 * M + 0.20 * M,
                                 u"7.8.1 e/f barra vertical 0,40 m a 0,90 m, {} do eixo".format(fmt_m(off))))
        else:
            if prm.lav_mode == "vertical":
                plan.warns.append(u"{}: lavat\u00f3rio largo demais para barra vertical a at\u00e9 0,50 m do eixo; usei barra horizontal.".format(tag))
            plan.bars.append(Bar("u_lav", Lb, add(fx.O, mul(fx.t, s * off)), fx.n, top - r,
                                 u"7.8.1 barra horizontal {} com face superior a {}, 4 cm do lavat\u00f3rio".format(fmt_m(Lb), fmt_m(top))))


def _seg_dist(p, a, b):
    ab = sub(b, a)
    l2 = dot(ab, ab)
    k = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, dot(sub(p, a), ab) / l2))
    return vlen(sub(p, add(a, mul(ab, k))))


def _in_edges(p, edges):
    inside = False
    for a, b in edges:
        if (a[1] > p[1]) != (b[1] > p[1]):
            x = a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if x > p[0]:
                inside = not inside
    return inside


def turn_circle(rm):
    """Centro com mais espaco livre no ambiente para o giro de 360 graus.
    Obstaculos: paredes, bacias (podem avancar 0,10 m sob elas) e lavatorios (0,30 m), 7.5 c."""
    obst = []
    for fx in rm.toilets + rm.lavs:
        allow = 0.10 * M if fx.kind == "bacia" else 0.30 * M
        du = getattr(fx, "du", 0.0)
        v0 = fx.back_gap
        v1 = max(v0, fx.depth - allow)
        poly = []
        for u, v in ((-fx.halfw, v0), (fx.halfw, v0), (fx.halfw, v1), (-fx.halfw, v1)):
            poly.append(add(add(fx.O, mul(fx.t, u + du)), mul(fx.n, v)))
        obst.append([(poly[i], poly[(i + 1) % 4]) for i in range(4)])
    edges = rm.edges
    if not edges:
        return None, 0.0

    def clear(p):
        if not _in_edges(p, edges):
            return -1.0
        c = min(_seg_dist(p, a, b) for a, b in edges)
        for oe in obst:
            if _in_edges(p, oe):
                return -1.0
            c = min(c, min(_seg_dist(p, a, b) for a, b in oe))
        return c

    xs = [a[0] for a, b in edges]
    ys = [a[1] for a, b in edges]
    best = (-1.0, None)
    step = 10 * CM
    x = min(xs)
    while x <= max(xs):
        y = min(ys)
        while y <= max(ys):
            c = clear((x, y))
            if c > best[0]:
                best = (c, (x, y))
            y += step
        x += step
    if best[1] is None:
        return None, 0.0
    for _ in range(3):
        step /= 4.0
        cx, cy = best[1]
        for i in range(-4, 5):
            for j in range(-4, 5):
                p = (cx + i * step, cy + j * step)
                c = clear(p)
                if c > best[0]:
                    best = (c, p)
    return best[1], best[0]


def design(rm, prm, adequar):
    plan = Plan()
    for fx in rm.toilets:
        design_toilet(fx, rm, prm, plan, adequar)
    for fx in rm.lavs:
        fx.du = 0.0
        design_lav(fx, rm, prm, plan, adequar)
    plan.circle, plan.circle_clear = turn_circle(rm)
    if plan.circle is None or plan.circle_clear < 0.75 * M - TOL:
        diam = max(0.0, 2 * plan.circle_clear)
        plan.issues.append(u"Giro de 360\u00b0 (\u00f8 1,50 m, 7.5 a): n\u00e3o cabe no ambiente{}; o maior c\u00edrculo livre tem \u00f8 {}.".format(
            u" mesmo depois da adequa\u00e7\u00e3o" if adequar and plan.fixes else u"", fmt_m(diam)))
        plan.circle = None
    else:
        plan.info.append(u"Giro de 360\u00b0: cabe um c\u00edrculo de \u00f8 1,50 m (maior livre \u00f8 {}).".format(
            fmt_m(2 * plan.circle_clear)))
    if not rm.toilets and not rm.lavs:
        plan.warns.append(u"Nenhuma bacia ou lavat\u00f3rio encontrado no ambiente.")
    return plan


# ---------------------------------------------------------------- familias
def family_name(kind, L_cm):
    return u"{}{} {} cm".format(FAM_PREFIX, KIND_NAMES[kind], L_cm)


def find_template(app):
    base = app.FamilyTemplatePath or u""
    names = [u"Equipamento especializado m\u00e9trico.rft", u"Metric Specialty Equipment.rft",
             u"Modelo gen\u00e9rico m\u00e9trico.rft", u"Metric Generic Model.rft"]
    dirs = [base]
    parent = os.path.dirname(base.rstrip(u"\\/"))
    if os.path.isdir(parent):
        dirs += [os.path.join(parent, d) for d in os.listdir(parent)]
    for nm in names:
        for d in dirs:
            p = os.path.join(d, nm)
            if os.path.isfile(p):
                return p
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            fl = norm_txt(f)
            if f.lower().endswith(u".rft") and (u"especializado" in fl or u"specialty" in fl) and \
                    u"parede" not in fl and u"wall" not in fl:
                return os.path.join(d, f)
    raise Exception(u"N\u00e3o achei o template de fam\u00edlia 'Equipamento especializado m\u00e9trico.rft' em {}".format(base))


def _circle(center, r, ax, ay):
    loop = DB.CurveLoop()
    loop.Append(DB.Arc.Create(center, r, 0.0, math.pi, ax, ay))
    loop.Append(DB.Arc.Create(center, r, math.pi, 2 * math.pi, ax, ay))
    return loop


def _fillet_path(pts, R):
    P = [DB.XYZ(*p) for p in pts]
    curves = []
    start = P[0]
    for i in range(1, len(P) - 1):
        d1 = (P[i] - P[i - 1]).Normalize()
        d2 = (P[i + 1] - P[i]).Normalize()
        th = math.acos(max(-1.0, min(1.0, d1.DotProduct(d2))))
        if th < 1e-6:
            continue
        tl = R * math.tan(th / 2.0)
        t1 = P[i] - d1 * tl
        t2 = P[i] + d2 * tl
        bis = (d2 - d1).Normalize()
        ctr = P[i] + bis * (R / math.cos(th / 2.0))
        mid = ctr - bis * R
        if start.DistanceTo(t1) > 1e-6:
            curves.append(DB.Line.CreateBound(start, t1))
        curves.append(DB.Arc.Create(t1, t2, mid))
        start = t2
    curves.append(DB.Line.CreateBound(start, P[-1]))
    return curves


def _sweep(curves, r):
    path = DB.CurveLoop()
    for c in curves:
        path.Append(c)
    c0 = curves[0]
    p0 = c0.GetEndPoint(0)
    d0 = c0.ComputeDerivatives(c0.GetEndParameter(0), False).BasisX.Normalize()
    ref = DB.XYZ.BasisZ if abs(d0.Z) < 0.9 else DB.XYZ.BasisX
    ax = d0.CrossProduct(ref).Normalize()
    ay = d0.CrossProduct(ax).Normalize()
    prof = List[DB.CurveLoop]()
    prof.Add(_circle(p0, r, ax, ay))
    return DB.GeometryCreationUtilities.CreateSweptGeometry(path, 0, c0.GetEndParameter(0), prof)


def _flange(x, z, prm):
    loops = List[DB.CurveLoop]()
    loops.Add(_circle(DB.XYZ(x, 0, z), 3.5 * CM, DB.XYZ.BasisX, DB.XYZ.BasisZ))
    return DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, DB.XYZ.BasisY, 0.6 * CM)


def _box(x0, x1, y0, y1, z0, z1):
    loop = DB.CurveLoop()
    pts = [DB.XYZ(x0, y0, z0), DB.XYZ(x1, y0, z0), DB.XYZ(x1, y1, z0), DB.XYZ(x0, y1, z0)]
    for i in range(4):
        loop.Append(DB.Line.CreateBound(pts[i], pts[(i + 1) % 4]))
    loops = List[DB.CurveLoop]()
    loops.Add(loop)
    return DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, DB.XYZ.BasisZ, z1 - z0)


def bar_solids(kind, L, prm):
    """Solidos da barra no sistema da familia: X ao longo da parede, Y saindo da parede, Z para cima.
    Origem na face da parede, no centro da barra (retas) ou no braco superior (barras em U)."""
    r = prm.r
    a = prm.axis_off
    R = min(4.0 * CM, a * 0.8)
    out = []
    if kind == "reta_h":
        out.append(_sweep(_fillet_path([(-L / 2, 0, 0), (-L / 2, a, 0), (L / 2, a, 0), (L / 2, 0, 0)], R), r))
        fl = [(-L / 2, 0), (L / 2, 0)]
    elif kind == "reta_v":
        out.append(_sweep(_fillet_path([(0, 0, -L / 2), (0, a, -L / 2), (0, a, L / 2), (0, 0, L / 2)], R), r))
        fl = [(0, -L / 2), (0, L / 2)]
    else:
        B = 10 * CM
        Ru = B / 2.0
        curves = [DB.Line.CreateBound(DB.XYZ(0, 0, 0), DB.XYZ(0, L - Ru, 0)),
                  DB.Arc.Create(DB.XYZ(0, L - Ru, 0), DB.XYZ(0, L - Ru, -B), DB.XYZ(0, L, -Ru)),
                  DB.Line.CreateBound(DB.XYZ(0, L - Ru, -B), DB.XYZ(0, 0, -B))]
        out.append(_sweep(curves, r))
        fl = [(0, 0), (0, -B)]
        if kind == "u_art":
            out.append(_box(-3.5 * CM, 3.5 * CM, 0.0, 6 * CM, -B - 5 * CM, 5 * CM))
            fl = []
    for x, z in fl:
        out.append(_flange(x, z, prm))
    return out


class _LoadOpts(DB.IFamilyLoadOptions):
    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        overwriteParameterValues.Value = True
        return True

    def OnSharedFamilyFound(self, sharedFamily, familyInUse, source, overwriteParameterValues):
        source.Value = DB.FamilySource.Family
        overwriteParameterValues.Value = True
        return True


def find_family(doc, name):
    for f in DB.FilteredElementCollector(doc).OfClass(DB.Family):
        if f.Name == name:
            return f
    return None


def _material(fdoc):
    for m in DB.FilteredElementCollector(fdoc).OfClass(DB.Material):
        if DB.Element.Name.GetValue(m) == MAT_NAME:
            return m.Id
    mid = DB.Material.Create(fdoc, MAT_NAME)
    mat = fdoc.GetElement(mid)
    mat.Color = DB.Color(196, 198, 202)
    mat.Shininess = 90
    mat.Smoothness = 80
    return mid


def build_family(doc, kind, L_cm, prm):
    """Cria a familia da barra e carrega no projeto. Nao pode haver transacao aberta em doc."""
    name = family_name(kind, L_cm)
    app = doc.Application
    fdoc = app.NewFamilyDocument(find_template(app))
    try:
        t = DB.Transaction(fdoc, u"Barra")
        t.Start()
        try:
            fdoc.OwnerFamily.FamilyCategory = DB.Category.GetCategory(fdoc, DB.BuiltInCategory.OST_SpecialityEquipment)
        except Exception:
            pass
        mid = _material(fdoc)
        for s in bar_solids(kind, L_cm * CM, prm):
            ff = DB.FreeFormElement.Create(fdoc, s)
            p = ff.get_Parameter(DB.BuiltInParameter.MATERIAL_ID_PARAM)
            if p and not p.IsReadOnly:
                p.Set(mid)
        fm = fdoc.FamilyManager
        tname = u"{} cm".format(L_cm)
        if fm.CurrentType is None:
            fm.NewType(tname)
        else:
            fm.RenameCurrentType(tname)
        desc = u"{} - {} cm, \u00f8{} mm, {} mm da parede (ABNT NBR 9050:2020, Anexo C)".format(
            KIND_NAMES[kind], L_cm, int(round(prm.tube_d * 304.8)), int(round(prm.gap * 304.8)))
        for bip in (DB.BuiltInParameter.ALL_MODEL_DESCRIPTION,):
            fp = fm.get_Parameter(bip)
            if fp:
                fm.Set(fp, desc)
        t.Commit()
        folder = os.path.join(tempfile.gettempdir(), u"NBR9050_barras")
        if not os.path.isdir(folder):
            os.makedirs(folder)
        path = os.path.join(folder, name + u".rfa")
        so = DB.SaveAsOptions()
        so.OverwriteExistingFile = True
        saved = True
        try:
            fdoc.SaveAs(path, so)
        except Exception:
            saved = False
        if not saved and find_family(doc, fdoc.Title):
            raise Exception(u"n\u00e3o consegui salvar a fam\u00edlia tempor\u00e1ria {}".format(name))
        fam = fdoc.LoadFamily(doc, _LoadOpts())
    finally:
        fdoc.Close(False)
    if fam is not None and fam.Name != name:
        t = DB.Transaction(doc, u"Renomear fam\u00edlia")
        t.Start()
        fam.Name = name
        for sid in fam.GetFamilySymbolIds():
            doc.GetElement(sid).Name = u"{} cm".format(L_cm)
        t.Commit()
    return fam


def ensure_symbols(doc, plan, prm):
    """Carrega (gerando se preciso) as familias usadas no plano. Retorna {(kind, L_cm): FamilySymbol}."""
    syms = {}
    created = []
    for b in plan.bars:
        key = (b.kind, b.L_cm)
        if key in syms:
            continue
        fam = find_family(doc, family_name(*key))
        if fam is None:
            fam = build_family(doc, b.kind, b.L_cm, prm)
            created.append(family_name(*key))
        sid = list(fam.GetFamilySymbolIds())[0]
        syms[key] = doc.GetElement(sid)
    return syms, created


# ---------------------------------------------------------------- aplicar
class _Quiet(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, accessor):
        for f in accessor.GetFailureMessages():
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                accessor.DeleteWarning(f)
        return DB.FailureProcessingResult.Continue


def _soculo(doc, pts, z0, h):
    loop = DB.CurveLoop()
    P = [DB.XYZ(p[0], p[1], z0) for p in pts]
    for i in range(len(P)):
        loop.Append(DB.Line.CreateBound(P[i], P[(i + 1) % len(P)]))
    loops = List[DB.CurveLoop]()
    loops.Add(loop)
    solid = DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, DB.XYZ.BasisZ, h)
    ds = DB.DirectShape.CreateElement(doc, DB.ElementId(DB.BuiltInCategory.OST_GenericModel))
    geo = List[DB.GeometryObject]()
    geo.Add(solid)
    ds.SetShape(geo)
    ds.SetName(u"S\u00f3culo bacia NBR 9050")
    c = ds.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if c:
        c.Set(u"NBR 9050 7.7.2.1 / Fig. 105 - s\u00f3culo")
    return ds


def place_bar(doc, level, sym, bar):
    pt = DB.XYZ(bar.pos[0], bar.pos[1], level.Elevation)
    inst = doc.Create.NewFamilyInstance(pt, sym, level, DB.Structure.StructuralType.NonStructural)
    hx = (bar.n[1], -bar.n[0])          # X da familia = normal girada -90 graus
    ang = math.atan2(hx[1], hx[0])
    if abs(ang) > 1e-9:
        axis = DB.Line.CreateBound(pt, pt + DB.XYZ.BasisZ)
        DB.ElementTransformUtils.RotateElement(doc, inst.Id, axis, ang)
    p = inst.get_Parameter(DB.BuiltInParameter.INSTANCE_ELEVATION_PARAM)
    if p and not p.IsReadOnly:
        p.Set(bar.h)
    c = inst.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if c:
        c.Set(u"{} - {}".format(BAR_COMMENT, bar.note)[:250])
    return inst


CIRCLE_STYLE = u"NBR9050 - Giro 1,50 m"
CIRCLE_PATTERN = u"NBR9050 - Tracejado giro"
CIRCLE_TEXT = u"GIRO 360\u00b0 \u00f8 1,50 m"


def circle_style(doc):
    cat = doc.Settings.Categories.get_Item(DB.BuiltInCategory.OST_Lines)
    sub_ = None
    for s in cat.SubCategories:
        if s.Name == CIRCLE_STYLE:
            sub_ = s
            break
    if sub_ is None:
        sub_ = doc.Settings.Categories.NewSubcategory(cat, CIRCLE_STYLE)
        sub_.SetLineWeight(1, DB.GraphicsStyleType.Projection)
        pat = None
        for lp in DB.FilteredElementCollector(doc).OfClass(DB.LinePatternElement):
            if lp.Name == CIRCLE_PATTERN:
                pat = lp
                break
        if pat is None:
            lpat = DB.LinePattern(CIRCLE_PATTERN)
            segs = List[DB.LinePatternSegment]()
            segs.Add(DB.LinePatternSegment(DB.LinePatternSegmentType.Dash, 3.0 * MM))
            segs.Add(DB.LinePatternSegment(DB.LinePatternSegmentType.Space, 1.5 * MM))
            lpat.SetSegments(segs)
            pat = DB.LinePatternElement.Create(doc, lpat)
        sub_.SetLinePatternId(pat.Id, DB.GraphicsStyleType.Projection)
    c = sub_.LineColor
    if c is None or not c.IsValid or (c.Red, c.Green, c.Blue) != (0, 0, 0):
        sub_.LineColor = DB.Color(0, 0, 0)    # sempre preto
    return sub_.GetGraphicsStyle(DB.GraphicsStyleType.Projection)


def draw_circle(doc, view, rm, center):
    """Desenha (ou refaz) o circulo de giro 1,50 m do ambiente na vista de planta."""
    style = circle_style(doc)
    old = []
    for ce in DB.FilteredElementCollector(doc, view.Id).OfClass(DB.CurveElement):
        try:
            if ce.LineStyle is not None and idval(ce.LineStyle.Id) == idval(style.Id):
                c = ce.GeometryCurve
                p = c.Center if isinstance(c, DB.Arc) else c.GetEndPoint(0)
                if _in_edges(xy(p), rm.edges):
                    old.append(ce.Id)
        except Exception:
            pass
    for tn in DB.FilteredElementCollector(doc, view.Id).OfClass(DB.TextNote):
        try:
            if tn.Text.strip() == CIRCLE_TEXT and _in_edges(xy(tn.Coord), rm.edges):
                old.append(tn.Id)
        except Exception:
            pass
    if old:
        doc.Delete(List[DB.ElementId](old))
    z = view.GenLevel.Elevation if view.GenLevel else 0.0
    c = DB.XYZ(center[0], center[1], z)
    r = 0.75 * M
    for a0, a1 in ((0.0, math.pi), (math.pi, 2 * math.pi)):
        arc = DB.Arc.Create(c, r, a0, a1, DB.XYZ.BasisX, DB.XYZ.BasisY)
        dc = doc.Create.NewDetailCurve(view, arc)
        dc.LineStyle = style
    try:
        opts = DB.TextNoteOptions(doc.GetDefaultElementTypeId(DB.ElementTypeGroup.TextNoteType))
        opts.HorizontalAlignment = DB.HorizontalTextAlignment.Center
        DB.TextNote.Create(doc, view.Id, c, CIRCLE_TEXT, opts)
    except Exception:
        pass


def dims_on(doc, ids):
    """Nomes das vistas das cotas amarradas nos elementos (somem junto ao apagar)."""
    want = set(idval(i) for i in ids)
    out = []
    for d in DB.FilteredElementCollector(doc).OfClass(DB.Dimension):
        try:
            refs = d.References
        except Exception:
            continue
        if refs is None:
            continue
        for k in range(refs.Size):
            if idval(refs.get_Item(k).ElementId) in want:
                v = doc.GetElement(d.OwnerViewId)
                out.append(v.Name if v else u"")
                break
    return out


def apply(doc, rm, plan, syms, prm, adequar, view=None):
    res = {"barras": 0, "removidas": 0, "ajustes": 0, "soculos": 0, "cotas": [], "circulo": False}
    t = DB.Transaction(doc, u"Barras PCD - {}".format(rm.name))
    fo = t.GetFailureHandlingOptions()
    fo.SetFailuresPreprocessor(_Quiet())
    t.SetFailureHandlingOptions(fo)
    t.Start()
    try:
        if prm.remove_existing and rm.existing_bars:
            ids = List[DB.ElementId]([b.Id for b in rm.existing_bars if b.IsValidObject])
            if ids.Count:
                res["cotas"] = dims_on(doc, ids)
                doc.Delete(ids)
                res["removidas"] = ids.Count
        if adequar:
            for f in plan.fixes:
                if f.soculo:
                    _soculo(doc, *f.soculo)
                    res["soculos"] += 1
                ids = List[DB.ElementId]([i for i in f.ids if doc.GetElement(i) is not None])
                if ids.Count and f.move.GetLength() > 1e-9:
                    DB.ElementTransformUtils.MoveElements(doc, ids, f.move)
                    res["ajustes"] += 1
        for s in syms.values():
            if not s.IsActive:
                s.Activate()
        doc.Regenerate()
        for b in plan.bars:
            place_bar(doc, rm.level, syms[(b.kind, b.L_cm)], b)
            res["barras"] += 1
        if prm.draw_circle and plan.circle and isinstance(view, DB.ViewPlan):
            draw_circle(doc, view, rm, plan.circle)
            res["circulo"] = True
        t.Commit()
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    return res
