# -*- coding: utf-8 -*-
"""Rebaixamento de calcada (NBR 9050 / NBR 16537) por edicao de forma do piso.

O rebaixo e feito no proprio piso (ou no solido topografico, quando a calcada
e uma subdivisao): o plugin adiciona pontos e linhas de divisao (subelementos)
e abaixa os pontos da rampa central e das abas laterais ate o nivel da rua,
com inclinacao real (em relacao ao horizontal) de no maximo a escolhida.
Pontos ja existentes dentro da area sao acertados para o mesmo plano.
A faixa de piso tatil de alerta e criada com as placas do Piso Tatil.

Coordenadas locais do rebaixo: t ao longo do meio-fio, d para dentro da calcada,
a partir do ponto do meio-fio escolhido.
"""
import math

import clr
clr.AddReference("System")
from System.Collections.Generic import List

try:
    from pyrevit import DB
except Exception:
    from Autodesk.Revit import DB

import pisotatil_core as core

M = 1.0 / 0.3048
CM = core.CM
TITLE = u"Rebaixo de cal\u00e7ada"
MAX_SLOPE = 0.0833
SAFETY = 0.0005
FREE_AFTER = 1.20 * M
GUARD = 0.02 * M
MAX_LEN = 6.0 * M


class RebaixoParams(object):
    """Parametros do rebaixamento. Medidas em pes (unidade interna)."""

    def __init__(self):
        self.width = 1.50 * M
        self.slope = MAX_SLOPE
        self.h_default = 0.15 * M
        self.auto_h = True
        self.alert = True
        self.alert_offset = 0.50 * M
        self.plate = 0.40 * M
        self.tile_thick = 2.5 * CM
        self.color_name = u"Vermelho"
        self.color = (178, 34, 34)
        self.snap = True
        self.directional = True


def is_surface(el):
    if el is None or el.Category is None:
        return False
    return isinstance(el, (DB.Floor, DB.Toposolid))


def edit_target(doc, el):
    """Elemento cuja forma deve ser editada: o proprio piso, ou o solido
    topografico 'pai' quando o elemento e uma subdivisao."""
    if isinstance(el, DB.Toposolid):
        hid = getattr(el, "HostTopoId", None)
        if hid is not None and hid != DB.ElementId.InvalidElementId:
            parent = doc.GetElement(hid)
            if parent is not None:
                return parent
    return el


def face_at(host, x, y):
    """(referencia, ponto) da face superior do elemento na vertical de (x, y)."""
    bb = host.get_BoundingBox(None)
    if bb is None:
        return None
    line = DB.Line.CreateBound(DB.XYZ(x, y, bb.Max.Z + 1.0), DB.XYZ(x, y, bb.Min.Z - 1.0))
    best = None
    for r in DB.HostObjectUtils.GetTopFaces(host):
        f = host.GetGeometryObjectFromReference(r)
        if f is None:
            continue
        res = clr.Reference[DB.IntersectionResultArray]()
        try:
            cmp = f.Intersect(line, res)
        except Exception:
            continue
        if cmp != DB.SetComparisonResult.Overlap or res.Value is None or res.Value.Size == 0:
            continue
        p = res.Value.get_Item(0).XYZPoint
        if best is None or p.Z > best[1].Z:
            best = (r, p)
    return best


def curb_frame(doc, host, x, y):
    """Meio-fio mais proximo de (x, y) no contorno do elemento.

    Retorna (ponto_no_meio_fio, direcao_para_dentro, distancia) em planta, ou None.
    """
    sid = getattr(host, "SketchId", None)
    if sid is None or sid == DB.ElementId.InvalidElementId:
        return None
    sk = doc.GetElement(sid)
    if sk is None:
        return None
    p = DB.XYZ(x, y, 0)
    best = None
    for arr in sk.Profile:
        for c in arr:
            for fc in core.flatten_curve(c, 0.0):
                r = fc.Project(p)
                if r is None:
                    continue
                if best is None or r.Distance < best[0]:
                    best = (r.Distance, r.XYZPoint, fc, r.Parameter)
    if best is None:
        return None
    dist, q, fc, par = best
    der = fc.ComputeDerivatives(par, False).BasisX
    t = core.v_norm((der.X, der.Y))
    n = core.v_perp(t)
    to_pt = core.v_norm((x - q.X, y - q.Y))
    if dist > 1e-3 and core.v_dot(n, to_pt) < 0:
        n = core.v_mul(n, -1.0)
    return (q.X, q.Y), n, dist


class _Catch(DB.IFailuresPreprocessor):
    """Apaga avisos; remove cotas que ficaram invalidas; outros erros cancelam."""

    def __init__(self):
        self.errors = []
        self.removed_dims = []

    def PreprocessFailures(self, accessor):
        doc = accessor.GetDocument()
        to_delete = []
        for f in accessor.GetFailureMessages():
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                accessor.DeleteWarning(f)
                continue
            ids = list(f.GetFailingElementIds())
            dims = [i for i in ids if isinstance(doc.GetElement(i), DB.Dimension)]
            if dims and len(dims) == len(ids):
                for i in dims:
                    if i.Value not in [d[0] for d in self.removed_dims]:
                        el = doc.GetElement(i)
                        v = doc.GetElement(el.OwnerViewId) if el is not None else None
                        self.removed_dims.append((i.Value, v.Name if v is not None else u""))
                        to_delete.append(i)
            else:
                self.errors.append(f.GetDescriptionText())
        if self.errors:
            return DB.FailureProcessingResult.ProceedWithRollBack
        if to_delete:
            accessor.DeleteElements(List[DB.ElementId](to_delete))
            return DB.FailureProcessingResult.ProceedWithCommit
        return DB.FailureProcessingResult.Continue


class Frame(object):
    def __init__(self, curb, inward):
        self.c = curb
        self.n = inward
        self.t = (inward[1], -inward[0])

    def world(self, dt, dn):
        return (self.c[0] + self.t[0] * dt + self.n[0] * dn, self.c[1] + self.t[1] * dt + self.n[1] * dn)

    def local(self, x, y):
        v = (x - self.c[0], y - self.c[1])
        return core.v_dot(v, self.t), core.v_dot(v, self.n)


def _fmt(v, nd=2):
    return (u"{:.%df}" % nd).format(v).replace(u".", u",")


class Plan(object):
    """Geometria calculada de um rebaixo."""

    def __init__(self, fr, W, L, F, low):
        self.fr = fr
        self.W = W
        self.L = L
        self.F = F
        self.low = low

    def delta(self, x, y):
        """Quanto abaixar a superficie em (x, y) (0 fora do rebaixo)."""
        dt, dn = self.fr.local(x, y)
        W2 = self.W / 2.0
        if dn < -1e-6 or dn > self.L + 1e-6:
            return 0.0
        a = abs(dt)
        if a <= W2 + 1e-6:
            f = (dt + W2) / self.W
            d0 = self.low[-1] * (1.0 - f) + self.low[1] * f
            return max(0.0, d0 * (1.0 - dn / self.L))
        if a <= W2 + self.F + 1e-6:
            s = 1 if dt > 0 else -1
            k = 1.0 - (a - W2) / self.F - dn / self.L
            if k > 0:
                return self.low[s] * k
        return 0.0

    def contains(self, x, y, pad=0.0):
        dt, dn = self.fr.local(x, y)
        if dn < -pad or dn > self.L + pad:
            return False
        return abs(dt) <= self.W / 2.0 + self.F * max(0.0, 1.0 - dn / self.L) + pad


def curb_from_curves(curves, x, y):
    """Versao sem acesso ao documento de curb_frame (curvas ja achatadas)."""
    p = DB.XYZ(x, y, 0)
    best = None
    for fc in curves:
        r = fc.Project(p)
        if r is None:
            continue
        if best is None or r.Distance < best[0]:
            best = (r.Distance, r.XYZPoint, fc, r.Parameter)
    if best is None:
        return None
    dist, q, fc, par = best
    der = fc.ComputeDerivatives(par, False).BasisX
    t = core.v_norm((der.X, der.Y))
    n = core.v_perp(t)
    to_pt = core.v_norm((x - q.X, y - q.Y))
    if dist > 1e-3 and core.v_dot(n, to_pt) < 0:
        n = core.v_mul(n, -1.0)
    return (q.X, q.Y), n, dist


def host_curves(doc, host):
    sid = getattr(host, "SketchId", None)
    if sid is None or sid == DB.ElementId.InvalidElementId:
        return []
    sk = doc.GetElement(sid)
    if sk is None:
        return []
    out = []
    for arr in sk.Profile:
        for c in arr:
            out.extend(core.flatten_curve(c, 0.0))
    return out


def compute_plan(sampler, curb, inward, prm, host_id=None):
    """Rebaixo com rampa e abas a `prm.slope` sobre o piso clicado.

    host_id: piso clicado; os pontos da rampa e das abas precisam estar nele.
    Retorna (Plan, info) ou (None, info) com info['msg'].
    """
    info = {"ok": False, "msg": u""}
    fr = Frame(curb, inward)

    def zs(dt, dn):
        p = fr.world(dt, dn)
        return sampler.z_at(p[0], p[1])

    def zh(dt, dn):
        if host_id is None:
            return zs(dt, dn)
        p = fr.world(dt, dn)
        return _top_of(sampler, host_id, p[0], p[1])

    W = prm.width
    W2 = W / 2.0
    low = {}
    measured = []
    for s in (-1, 1):
        zi = zh(s * W2, 0.06 * M)
        if zi is None:
            zi = zh(s * W2, 0.15 * M)
        zo = zs(s * W2, -0.06 * M)
        if zi is None:
            info["msg"] = u"a rampa sai fora do piso; clique mais perto do meio do trecho de meio-fio."
            return None, info
        ok_h = zo is not None and zi - zo > 0.03 * M
        if ok_h:
            measured.append(zi - zo)
        if prm.auto_h and not ok_h:
            info["msg"] = (u"n\u00e3o h\u00e1 degrau de meio-fio nesta borda (cal\u00e7ada e rua no mesmo n\u00edvel); "
                           u"clique junto ao meio-fio.")
            return None, info
        h = (zi - zo) if (prm.auto_h and ok_h) else prm.h_default
        low[s] = min(max(h, 0.02 * M), 0.40 * M)
    info["medido"] = (sum(measured) / len(measured)) if measured else None
    hmax = max(low.values())
    info["h"] = hmax
    L = math.ceil(hmax / prm.slope / CM - 1e-6) * CM
    F = L
    for s in (-1, 1):
        if zh(s * W2, L) is None:
            info["msg"] = u"a rampa ({} m) sairia do piso; a cal\u00e7ada \u00e9 estreita demais aqui.".format(_fmt(L * 0.3048))
            return None, info
        if zh(s * (W2 + F), 0.005 * M) is None:
            info["msg"] = u"as abas sairiam do piso; clique mais longe da ponta do trecho de meio-fio."
            return None, info
    info["comprimento"] = L
    info["abas"] = F
    zt = zs(0.0, L + FREE_AFTER)
    zr = zs(0.0, L)
    info["livre_ok"] = zt is not None and zr is not None and abs(zt - zr) < 0.10 * M
    return Plan(fr, W, L, F, low), info


def design(doc, host, x, y, prm, sampler=None):
    """Calcula o rebaixo para um clique em (x, y) sobre `host`."""
    info = {"ok": False, "msg": u""}
    cf = curb_frame(doc, host, x, y)
    if cf is None:
        info["msg"] = u"n\u00e3o achei o contorno do piso."
        return None, info
    if prm.snap and cf[2] < 3.0 * M:
        curb, inward, snapped = cf[0], cf[1], True
    else:
        curb, inward, snapped = (x, y), cf[1], False
    if sampler is None:
        bb = host.get_BoundingBox(None)
        pad = DB.XYZ(8.0 * M, 8.0 * M, 3.0)
        outline = DB.Outline(DB.XYZ(min(x, bb.Min.X), min(y, bb.Min.Y), bb.Min.Z) - pad,
                             DB.XYZ(max(x, bb.Max.X), max(y, bb.Max.Y), bb.Max.Z) + pad)
        sampler = core.GroundSampler(doc, bb.Max.Z, outline)
    plan, info = compute_plan(sampler, curb, inward, prm, host.Id)
    info["alinhado"] = snapped
    info["sampler"] = sampler
    return plan, info


class Scene(object):
    """Dados pre-carregados para a pre-visualizacao (sem acesso a API durante o mouse)."""

    def __init__(self, doc, prm):
        self.prm = prm
        self.sampler = core.GroundSampler(doc, 0.0)
        self.curves = {}
        self.rank = {}
        for el in DB.FilteredElementCollector(doc).OfClass(DB.Floor):
            self.curves[el.Id.Value] = host_curves(doc, el)
            self.rank[el.Id.Value] = 0
        for el in DB.FilteredElementCollector(doc).OfClass(DB.Toposolid):
            self.curves[el.Id.Value] = host_curves(doc, el)
            hid = getattr(el, "HostTopoId", None)
            sub = hid is not None and hid != DB.ElementId.InvalidElementId
            self.rank[el.Id.Value] = 1 if sub else 2

    def best_plan(self, x, y):
        """Testa todas as superficies em (x, y) (pisos, depois subdivisoes, depois
        solido topografico) e devolve o primeiro rebaixo valido.

        Retorna (plan, info, owner_id) ou (None, info_do_melhor_erro, owner_id).
        """
        cands = []
        for z, owner in self.sampler.tops_at(x, y):
            if owner is None or owner.Value not in self.curves:
                continue
            cands.append((self.rank.get(owner.Value, 3), -z, owner))
        cands.sort(key=lambda c: (round(c[1] / 0.05), c[0]))
        first_err = None
        for _, _, owner in cands:
            cf = curb_from_curves(self.curves[owner.Value], x, y)
            if cf is None or cf[2] > 3.0 * M:
                continue
            snapped = self.prm.snap
            curb = cf[0] if snapped else (x, y)
            plan, info = compute_plan(self.sampler, curb, cf[1], self.prm, owner)
            info["alinhado"] = snapped
            if plan is not None:
                return plan, info, owner
            if first_err is None:
                first_err = (info, owner)
        if first_err is None:
            return None, {"ok": False, "msg": u"n\u00e3o achei meio-fio a at\u00e9 3 m deste ponto; clique junto ao meio-fio."}, None
        return None, first_err[0], first_err[1]

    def plan_at(self, origin, toward_viewer):
        hit = self.sampler.first_hit(origin, toward_viewer)
        if hit is None:
            return None, None
        p = hit[0]
        plan, info, owner = self.best_plan(p.X, p.Y)
        return plan, info


GHOST_FILL = (70, 130, 210)
GHOST_LINE = (25, 70, 150)
GHOST_ALERT = (200, 40, 30)
GHOST_BAD = (220, 60, 40)


def ghost_geometry(sampler, plan, prm, info=None):
    """Triangulos e linhas (XYZ) do fantasma do rebaixo, logo acima do piso."""
    fr = plan.fr
    W2 = plan.W / 2.0
    L = plan.L
    F = plan.F
    lift = 0.03

    def P(dt, dn):
        x, y = fr.world(dt, dn)
        z = sampler.z_at(x, y)
        if z is None:
            x2, y2 = fr.world(dt, dn + 0.01)
            z = sampler.z_at(x2, y2) or 0.0
        return DB.XYZ(x, y, z + lift)

    B0, B1, B2, B3 = P(-(W2 + F), 0.004), P(-W2, 0.004), P(W2, 0.004), P(W2 + F, 0.004)
    T1, T2 = P(-W2, L), P(W2, L)
    tris = []
    for a, b, c in ((B1, B2, T2), (B1, T2, T1), (B0, B1, T1), (B2, B3, T2)):
        tris.append((a, b, c, GHOST_FILL, 140))
        tris.append((a, c, b, GHOST_FILL, 140))
    lines = []
    for a, b in ((B0, B1), (B1, B2), (B2, B3), (B3, T2), (T2, T1), (T1, B0), (B1, T1), (B2, T2)):
        lines.append((a, b, GHOST_LINE))
    mid0 = P(0.0, 0.15 * M)
    mid1 = P(0.0, L - 0.15 * M)
    lines.append((mid0, mid1, GHOST_LINE))
    ah = 0.12 * M
    lines.append((mid1, P(-ah, L - 0.15 * M - ah), GHOST_LINE))
    lines.append((mid1, P(ah, L - 0.15 * M - ah), GHOST_LINE))
    if prm.alert:
        d0 = min(prm.alert_offset, max(0.0, L - prm.plate))
        s = -W2
        while s < W2 - 1e-6:
            e = min(s + prm.plate, W2)
            c = [P(s, d0), P(e, d0), P(e, d0 + prm.plate), P(s, d0 + prm.plate)]
            for k in range(4):
                lines.append((c[k], c[(k + 1) % 4], GHOST_ALERT))
            s = e
        if getattr(prm, "directional", True):
            top = d0 + prm.plate
            half = prm.plate / 2.0
            if L - top > 0.03 * M:
                c = [P(-half, top), P(half, top), P(half, L), P(-half, L)]
                for k in range(4):
                    lines.append((c[k], c[(k + 1) % 4], GHOST_ALERT))
                lines.append((P(0.0, top), P(0.0, L), GHOST_ALERT))
    return tris, lines


def _top_of(sampler, owner_id, x, y):
    best = None
    for z, owner in sampler.tops_at(x, y):
        if owner is not None and owner.Value == owner_id.Value:
            if best is None or z > best:
                best = z
    return best


def apply(doc, view, host, plan, info, prm):
    """Edita a forma do piso (subelementos) e cria a faixa de alerta.

    Abre e fecha a propria transacao. Retorna info atualizado.
    """
    target = edit_target(doc, host)
    is_sub = target.Id != host.Id
    sampler = info.pop("sampler")
    fr = plan.fr
    W2 = plan.W / 2.0
    L = plan.L
    F = plan.F

    offsets = {}

    def sub_offset(el):
        if el.Id.Value not in offsets:
            prm_h = el.get_Parameter(DB.BuiltInParameter.TOPOSOLID_SUBDIVIDE_HEIGHT)
            offsets[el.Id.Value] = prm_h.AsDouble() if prm_h is not None else 0.0
        return offsets[el.Id.Value]

    def zt_at(p):
        if not is_sub:
            return _top_of(sampler, target.Id, p[0], p[1])
        for z, owner in sorted(sampler.tops_at(p[0], p[1]), key=lambda t: -t[0]):
            if owner is None:
                continue
            el = doc.GetElement(owner)
            if isinstance(el, DB.Toposolid):
                hid = getattr(el, "HostTopoId", None)
                if hid is not None and hid.Value == target.Id.Value:
                    return z - sub_offset(el)
                if owner.Value == target.Id.Value:
                    return z
        return None

    t = DB.Transaction(doc, TITLE)
    catch = _Catch()
    opts = t.GetFailureHandlingOptions()
    opts.SetFailuresPreprocessor(catch)
    t.SetFailureHandlingOptions(opts)
    t.Start()
    try:
        ed = target.GetSlabShapeEditor()
        if not ed.IsEnabled:
            ed.Enable()
            doc.Regenerate()

        targets = []
        for v in ed.SlabShapeVertices:
            pos = v.Position
            d = plan.delta(pos.X, pos.Y)
            if d > 0.0005 * M:
                targets.append((pos.X, pos.Y, pos.Z - d))
        changed = len(targets)

        named = [("B0", -(W2 + F), 0.0), ("B1", -W2, 0.0), ("B2", W2, 0.0), ("B3", W2 + F, 0.0),
                 ("T1", -W2, L), ("T2", W2, L)]
        if is_sub:
            named += [("G0", -(W2 + F), -GUARD), ("G3", W2 + F, -GUARD)]
        added = {}
        for name, dt, dn in named:
            p = fr.world(dt, dn)
            ps = fr.world(dt, 0.005 * M) if 0 <= dn < 0.005 * M else p
            z0 = zt_at(ps)
            if z0 is None:
                raise RuntimeError(u"n\u00e3o achei a superf\u00edcie do piso no ponto {} do rebaixo.".format(name))
            z = z0 - plan.delta(p[0], p[1]) if dn >= 0 else z0
            vtx = ed.AddPoint(DB.XYZ(p[0], p[1], z))
            if vtx is None:
                raise RuntimeError(u"o Revit n\u00e3o aceitou o ponto {} do rebaixo.".format(name))
            added[name] = (vtx, z)
        doc.Regenerate()

        probe = added["T1"][0]
        ed.ModifySubElement(probe, 0.0)
        doc.Regenerate()
        base = probe.Position.Z
        for name, (vtx, z) in added.items():
            ed.ModifySubElement(vtx, z - base)
        if targets:
            for v in ed.SlabShapeVertices:
                pos = v.Position
                for x, y, z in targets:
                    if abs(pos.X - x) < 1e-4 and abs(pos.Y - y) < 1e-4:
                        ed.ModifySubElement(v, z - base)
                        break
        doc.Regenerate()

        lines = [("B0", "T1"), ("T1", "T2"), ("T2", "B3"), ("B1", "T1"), ("B2", "T2")]
        if is_sub:
            lines += [("B0", "B1"), ("B1", "B2"), ("B2", "B3"), ("G0", "G3")]
        for a, b in lines:
            try:
                ed.AddSplitLine(added[a][0], added[b][0])
            except Exception:
                pass
        doc.Regenerate()
        info["pontos_ajustados"] = changed

        info["placas_alerta"] = 0
        info["placas_direcionais"] = 0
        if prm.alert:
            doc.Regenerate()
            band, top = alert_band(plan, prm)
            aids = _place_tiles(doc, view, band, "A", prm)
            info["placas_alerta"] = len(aids)
            if getattr(prm, "directional", True):
                doc.Regenerate()
                strip, found = directional_strip(doc, plan, prm, top, set(i.Value for i in aids))
                info["placas_direcionais"] = len(_place_tiles(doc, view, strip, "D", prm))
                info["ligou_linha_guia"] = found
        info["linhas_planta"] = _draw_outline(doc, view, plan)
        status = t.Commit()
    except Exception as ex:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        info["msg"] = u"{}".format(ex)
        return info
    if status != DB.TransactionStatus.Committed:
        info["msg"] = u"o Revit recusou a altera\u00e7\u00e3o: " + u"; ".join(catch.errors[:3])
        return info
    info["ok"] = True
    info["editado"] = target.Id
    info["cotas_removidas"] = list(catch.removed_dims)
    return info


def _tile(fr, dt0, dt1, d0, d1):
    """Poligono e referencial de uma placa entre dt0..dt1 (ao longo do meio-fio) e
    d0..d1 (para dentro). O referencial da placa aponta para dentro (sentido da subida)."""
    u = fr.n
    n = core.v_perp(u)
    pts = [fr.world(dt0, d0), fr.world(dt0, d1), fr.world(dt1, d1), fr.world(dt1, d0)]
    if core.poly_area(pts) < 0:
        pts.reverse()
    a = fr.world(dt0, d0)
    b = fr.world(dt1, d0)
    o = a if core.v_dot(core.v_sub(b, a), n) > 0 else b
    return pts, (o, u)


def alert_band(plan, prm):
    fr = plan.fr
    W2 = plan.W / 2.0
    d0 = min(prm.alert_offset, max(0.0, plan.L - prm.plate))
    polys = []
    s = -W2
    while s < W2 - 1e-6:
        e = min(s + prm.plate, W2)
        polys.append(_tile(fr, s, e, d0, d0 + prm.plate))
        s = e
    return polys, d0 + prm.plate


def _tactile_hit(doc, sampler_ds, x, y):
    """True se ja existe placa de piso tatil na vertical de (x, y)."""
    line = DB.Line.CreateBound(DB.XYZ(x, y, 20000.0), DB.XYZ(x, y, -20000.0))
    opts = DB.SolidCurveIntersectionOptions()
    for bb, sols in sampler_ds:
        if not (bb.Min.X - 1e-6 <= x <= bb.Max.X + 1e-6 and bb.Min.Y - 1e-6 <= y <= bb.Max.Y + 1e-6):
            continue
        for s in sols:
            try:
                if s.IntersectWithCurve(line, opts).SegmentCount > 0:
                    return True
            except Exception:
                pass
    return False


def directional_strip(doc, plan, prm, start, exclude_ids):
    """Faixa direcional do topo da faixa de alerta ate o piso tatil existente
    a frente (linha-guia) ou, se nao houver, ate o topo da rampa."""
    fr = plan.fr
    half = prm.plate / 2.0
    reach = start + 6.0 * M
    c0 = fr.world(0.0, start)
    c1 = fr.world(0.0, reach)
    pad = 1.0
    outline = DB.Outline(DB.XYZ(min(c0[0], c1[0]) - pad, min(c0[1], c1[1]) - pad, -20000.0),
                         DB.XYZ(max(c0[0], c1[0]) + pad, max(c0[1], c1[1]) + pad, 20000.0))
    existing = []
    for ds in DB.FilteredElementCollector(doc).OfClass(DB.DirectShape).WherePasses(DB.BoundingBoxIntersectsFilter(outline)):
        if ds.ApplicationId != "PisoTatil" or ds.Id.Value in exclude_ids:
            continue
        sols = [g for g in ds.get_Geometry(DB.Options()) if isinstance(g, DB.Solid) and g.Volume > 0]
        if sols:
            existing.append((ds.get_BoundingBox(None), sols))
    end = None
    step = 0.02 * M
    d = start + step
    while d <= reach:
        hit = False
        for dt in (-half + 0.01, 0.0, half - 0.01):
            p = fr.world(dt, d)
            if _tactile_hit(doc, existing, p[0], p[1]):
                hit = True
                break
        if hit:
            end = d - step
            break
        d += step
    found = end is not None
    if end is None:
        end = plan.L
    polys = []
    d = start
    while d < end - 0.03 * M:
        e = min(d + prm.plate, end)
        polys.append(_tile(fr, -half, half, d, e))
        d = e
    return polys, found


def _place_tiles(doc, view, polys, kind, prm):
    """Cria placas (DirectShape) apoiadas na superficie atual. Retorna os ids."""
    if not polys:
        return []
    tp = core.Params()
    tp.plate_len = prm.plate
    tp.plate_wid = prm.plate
    tp.thick = prm.tile_thick
    tp.color_name = prm.color_name
    tp.color = prm.color
    cat_id = DB.ElementId(DB.BuiltInCategory.OST_Floors)
    mat_id = core.get_or_create_material(doc, u"{} - {}".format(core.TACTILE_PREFIX, tp.color_name), tp.color)
    label = u"Alerta" if kind == "A" else u"Direcional"
    type_id = core.get_or_create_ds_type(doc, u"{} {} {} (e={} cm) - {}".format(
        core.TACTILE_PREFIX, label, tp.size_label(), core.fmt_cm(tp.thick), tp.color_name), cat_id)
    relief = core.Relief(tp, mat_id)
    xs = [p[0] for pts, _ in polys for p in pts]
    ys = [p[1] for pts, _ in polys for p in pts]
    pad = DB.XYZ(2.0, 2.0, 0)
    sampler = core.GroundSampler(doc, 0.0, DB.Outline(DB.XYZ(min(xs), min(ys), -20000.0) - pad,
                                                      DB.XYZ(max(xs), max(ys), 20000.0) + pad))
    phase = view.get_Parameter(DB.BuiltInParameter.VIEW_PHASE) if view is not None else None
    phase_id = phase.AsElementId() if phase else None
    ids = []
    for pts, frame in polys:
        tr, ok = core.placement(pts, frame, sampler, 0.0)
        local = relief.solids(kind, core.to_local(pts, frame))
        shape = List[DB.GeometryObject]()
        for sld in local:
            shape.Add(DB.SolidUtils.CreateTransformed(sld, tr))
        ds = DB.DirectShape.CreateElement(doc, cat_id)
        ds.ApplicationId = "PisoTatil"
        ds.ApplicationDataId = kind
        ds.SetShape(shape)
        ds.SetTypeId(type_id)
        ds.SetName(u"{} {}".format(core.TACTILE_PREFIX, label))
        cm = ds.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if cm is not None and not cm.IsReadOnly:
            cm.Set(u"{} - {} (rebaixo)".format(core.TACTILE_PREFIX, label))
        if phase_id is not None:
            pc = ds.get_Parameter(DB.BuiltInParameter.PHASE_CREATED)
            if pc is not None and not pc.IsReadOnly:
                pc.Set(phase_id)
        ids.append(ds.Id)
    return ids


OUTLINE_STYLE = u"Rebaixo de cal\u00e7ada"


def _outline_style(doc):
    cats = doc.Settings.Categories
    lines_cat = cats.get_Item(DB.BuiltInCategory.OST_Lines)
    sub = None
    for c in lines_cat.SubCategories:
        if c.Name == OUTLINE_STYLE:
            sub = c
            break
    if sub is None:
        sub = cats.NewSubcategory(lines_cat, OUTLINE_STYLE)
        sub.LineColor = DB.Color(60, 60, 60)
        sub.SetLineWeight(2, DB.GraphicsStyleType.Projection)
    return sub.GetGraphicsStyle(DB.GraphicsStyleType.Projection)


def outline_segments(plan):
    fr = plan.fr
    W2 = plan.W / 2.0
    L = plan.L
    F = plan.F
    pts = {"B0": fr.world(-(W2 + F), 0.0), "B1": fr.world(-W2, 0.0), "B2": fr.world(W2, 0.0),
           "B3": fr.world(W2 + F, 0.0), "T1": fr.world(-W2, L), "T2": fr.world(W2, L)}
    pairs = (("B0", "T1"), ("T1", "T2"), ("T2", "B3"), ("B1", "T1"), ("B2", "T2"))
    return [(pts[a], pts[b]) for a, b in pairs]


def _draw_outline(doc, view, plan):
    """Linhas de detalhe nas divisas do rebaixo, na vista de planta. Retorna quantas."""
    if not isinstance(view, DB.ViewPlan):
        return 0
    gs = _outline_style(doc)
    z = view.GenLevel.ProjectElevation if view.GenLevel is not None else 0.0
    n = 0
    for a, b in outline_segments(plan):
        pa = DB.XYZ(a[0], a[1], z)
        pb = DB.XYZ(b[0], b[1], z)
        if pa.DistanceTo(pb) < 0.01:
            continue
        dc = doc.Create.NewDetailCurve(view, DB.Line.CreateBound(pa, pb))
        dc.LineStyle = gs
        n += 1
    return n


def slopes_report(doc, host, plan):
    """Mede as inclinacoes reais depois do rebaixo (para verificacao)."""
    bb = host.get_BoundingBox(None)
    s = core.GroundSampler(doc, bb.Max.Z, DB.Outline(bb.Min - DB.XYZ(10, 10, 3), bb.Max + DB.XYZ(10, 10, 3)))
    fr = plan.fr
    L = plan.L
    F = plan.F
    W2 = plan.W / 2.0
    out = {}
    pr = [s.z_at(*fr.world(0.0, 0.03 * M + k * (L - 0.06 * M) / 8.0)) for k in range(9)]
    out["rampa"] = [(pr[k + 1] - pr[k]) / ((L - 0.06 * M) / 8.0) for k in range(8) if pr[k] is not None and pr[k + 1] is not None]
    for sg, key in ((1, "aba_dir"), (-1, "aba_esq")):
        ps = [s.z_at(*fr.world(sg * (W2 + 0.03 * M + k * (F - 0.06 * M) / 5.0), 0.01 * M)) for k in range(6)]
        out[key] = [abs(ps[k + 1] - ps[k]) / ((F - 0.06 * M) / 5.0) for k in range(5) if ps[k] is not None and ps[k + 1] is not None]
    a = s.z_at(*fr.world(0.0, 0.01 * M))
    b = s.z_at(*fr.world(0.0, -0.06 * M))
    out["degrau"] = (a - b) if (a is not None and b is not None) else None
    return out
