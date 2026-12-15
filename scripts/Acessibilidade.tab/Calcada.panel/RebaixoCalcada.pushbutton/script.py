# -*- coding: utf-8 -*-
"""Coloca rebaixamentos de calcada (NBR 9050 / NBR 16537) hospedados no piso: recorta a rampa e as abas com inclinacao de no maximo 8,33% e inclui a faixa de piso tatil de alerta."""
import os
import traceback

import clr
clr.AddReference("WindowsBase")
from System import TimeSpan
from System.Windows.Threading import DispatcherTimer

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException

import pisotatil_core as core
core = reload(core)
import pisotatil_preview as pv
pv = reload(pv)
import pisotatil_rebaixo as rb
rb = reload(rb)

HERE = os.path.dirname(__file__)
TITLE = u"Rebaixo de cal\u00e7ada"


def num(text, name, lo, hi):
    try:
        v = float(text.strip().replace(u",", u"."))
    except Exception:
        raise ValueError(u"Valor inv\u00e1lido em \"{}\": {}".format(name, text))
    if v < lo - 1e-9 or v > hi + 1e-9:
        raise ValueError(u"\"{}\" deve estar entre {} e {}.".format(name, lo, hi))
    return v


class RebaixoWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, os.path.join(HERE, "rebaixo.xaml"))
        self.params = None
        self.cfg = script.get_config()
        for name, _ in core.COLORS:
            self.cb_color.Items.Add(name)
        self.tb_width.Text = self.cfg.get_option("width", "150")
        self.tb_slope.Text = self.cfg.get_option("slope", "8,33")
        self.tb_h.Text = self.cfg.get_option("h", "15")
        self.tb_plate.Text = self.cfg.get_option("plate", "40")
        self.tb_offset.Text = self.cfg.get_option("offset", "50")
        self.chk_auto.IsChecked = self.cfg.get_option("auto", True)
        self.chk_snap.IsChecked = self.cfg.get_option("snap", True)
        self.chk_alert.IsChecked = self.cfg.get_option("alert", True)
        self.chk_dir.IsChecked = self.cfg.get_option("directional", True)
        color = self.cfg.get_option("color", core.COLORS[0][0])
        names = [c[0] for c in core.COLORS]
        self.cb_color.SelectedIndex = names.index(color) if color in names else 0
        self.btn_ok.Click += self.on_ok
        self.btn_cancel.Click += self.on_cancel

    def on_cancel(self, sender, args):
        self.Close()

    def on_ok(self, sender, args):
        try:
            width = num(self.tb_width.Text, u"largura", 120, 600)
            slope = num(self.tb_slope.Text, u"inclina\u00e7\u00e3o", 1, 8.33)
            h = num(self.tb_h.Text, u"desn\u00edvel", 3, 40)
            plate = num(self.tb_plate.Text, u"placa", 20, 60)
            offset = num(self.tb_offset.Text, u"dist\u00e2ncia do meio-fio", 0, 150)
        except ValueError as ex:
            forms.alert(ex.args[0], title=TITLE)
            return
        prm = rb.RebaixoParams()
        prm.width = width * core.CM
        prm.slope = slope / 100.0
        prm.h_default = h * core.CM
        prm.auto_h = bool(self.chk_auto.IsChecked)
        prm.snap = bool(self.chk_snap.IsChecked)
        prm.alert = bool(self.chk_alert.IsChecked)
        prm.directional = bool(self.chk_dir.IsChecked)
        prm.plate = plate * core.CM
        prm.alert_offset = offset * core.CM
        prm.color_name, prm.color = core.COLORS[max(0, self.cb_color.SelectedIndex)]
        self.cfg.width = self.tb_width.Text
        self.cfg.slope = self.tb_slope.Text
        self.cfg.h = self.tb_h.Text
        self.cfg.plate = self.tb_plate.Text
        self.cfg.offset = self.tb_offset.Text
        self.cfg.auto = prm.auto_h
        self.cfg.snap = prm.snap
        self.cfg.alert = prm.alert
        self.cfg.directional = prm.directional
        self.cfg.color = prm.color_name
        script.save_config()
        self.params = prm
        self.Close()


class SurfaceFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, el):
        return rb.is_surface(el)

    def AllowReference(self, ref, pos):
        return True


def main():
    doc = revit.doc
    uidoc = revit.uidoc
    dlg = RebaixoWindow()
    dlg.ShowDialog()
    prm = dlg.params
    if prm is None:
        return
    results = []
    flt = SurfaceFilter()
    view = uidoc.ActiveView
    prompt = u"Rebaixo de cal\u00e7ada: clique no piso da cal\u00e7ada junto ao meio-fio (ESC para terminar)"
    state = {"scene": None, "last": None}
    try:
        state["scene"] = rb.Scene(doc, prm)
    except Exception:
        state["scene"] = None
    ghost = pv.GhostServer(view.Id)
    hwnd = __revit__.MainWindowHandle.ToInt64()

    def tick(sender, args):
        scene = state["scene"]
        if scene is None:
            return
        try:
            ray = pv.cursor_ray(uidoc, view, hwnd)
            if ray is None:
                return
            origin, vd, px = ray
            if state["last"] == px:
                return
            state["last"] = px
            plan, info = scene.plan_at(origin, vd)
            if plan is None:
                if ghost.tris or ghost.lines:
                    ghost.set([], [])
                    uidoc.RefreshActiveView()
                return
            tris, lines = rb.ghost_geometry(scene.sampler, plan, prm)
            ghost.set(tris, lines)
            uidoc.RefreshActiveView()
        except Exception:
            pass

    timer = DispatcherTimer()
    timer.Interval = TimeSpan.FromMilliseconds(60)
    timer.Tick += tick
    try:
        ghost.register()
        timer.Start()
        while True:
            try:
                ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.PointOnElement, flt, prompt)
            except OperationCanceledException:
                break
            timer.Stop()
            ghost.set([], [])
            host = doc.GetElement(ref.ElementId)
            p = ref.GlobalPoint
            try:
                scene = state["scene"]
                if scene is not None:
                    plan, info, owner = scene.best_plan(p.X, p.Y)
                    if plan is not None:
                        host = doc.GetElement(owner)
                        info["sampler"] = scene.sampler
                else:
                    plan, info = rb.design(doc, host, p.X, p.Y, prm)
                if plan is not None:
                    info = rb.apply(doc, view, host, plan, info, prm)
            except Exception as ex:
                info = {"ok": False, "msg": u"{}".format(ex)}
            info.pop("sampler", None)
            results.append(info)
            try:
                state["scene"] = rb.Scene(doc, prm)
            except Exception:
                state["scene"] = None
            if not info.get("ok"):
                forms.alert(u"Rebaixo n\u00e3o criado: {}".format(info.get("msg")), title=TITLE)
            state["last"] = None
            timer.Start()
    finally:
        timer.Stop()
        ghost.unregister()
        try:
            uidoc.RefreshActiveView()
        except Exception:
            pass
    if not results:
        return

    ok = [r for r in results if r.get("ok")]
    lines = [u"{} de {} rebaixo(s) criado(s).".format(len(ok), len(results)), u""]
    for n, r in enumerate(results, 1):
        if r.get("ok"):
            origem = u"medido" if (prm.auto_h and r.get("medido")) else u"padr\u00e3o"
            txt = u"{}. desn\u00edvel {} cm ({}), rampa {} m, abas {} m (m\u00e1x. {}%)".format(
                n, core.fmt_cm(r["h"]), origem, (u"{:.2f}".format(r["comprimento"] * 0.3048)).replace(u".", u","),
                (u"{:.2f}".format(r["abas"] * 0.3048)).replace(u".", u","),
                (u"{:.2f}".format(prm.slope * 100)).replace(u".", u","))
            if prm.alert:
                txt += u", {} placas de alerta".format(r.get("placas_alerta", 0))
                if prm.directional:
                    txt += u", {} direcionais{}".format(
                        r.get("placas_direcionais", 0),
                        u" (ligadas \u00e0 linha-guia)" if r.get("ligou_linha_guia") else u" (at\u00e9 o topo da rampa)")
            if prm.snap and not r.get("alinhado"):
                txt += u" - n\u00e3o achei o meio-fio, mantive a posi\u00e7\u00e3o clicada"
            if not r.get("livre_ok"):
                txt += u" - ATEN\u00c7\u00c3O: verifique 1,20 m livres depois da rampa"
            dims = r.get("cotas_removidas") or []
            if dims:
                views = sorted(set(v for _, v in dims if v))
                txt += u" - {} cota(s) do meio-fio ficaram inv\u00e1lidas e foram removidas ({})".format(
                    len(dims), u", ".join(views))
            lines.append(txt)
        else:
            lines.append(u"{}. n\u00e3o criado: {}".format(n, r.get("msg")))
    lines.append(u"")
    lines.append(u"Para desfazer: Ctrl+Z (um passo por rebaixo).")
    forms.alert(u"\n".join(lines), title=TITLE)


main()
