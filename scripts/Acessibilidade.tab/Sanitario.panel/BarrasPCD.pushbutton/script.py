# -*- coding: utf-8 -*-
"""Coloca as barras de apoio PCD (NBR 9050:2020, secao 7) no sanitario clicado, conferindo bacias e lavatorios."""
import os
import traceback

import clr
clr.AddReference("WindowsBase")
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
clr.AddReference("System.Windows.Forms")
from System import TimeSpan
from System.Windows.Threading import DispatcherTimer
import System.Windows as SW
from System.Windows.Controls import TextBlock
from System.Windows.Media import SolidColorBrush, Color, Brushes, FontFamily

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException

import barras_pcd as bp
bp = reload(bp)
import pisotatil_preview as pv
pv = reload(pv)

HERE = os.path.dirname(__file__)
TITLE = u"Barras PCD (NBR 9050)"
HOVER = (30, 110, 230)     # azul: ambiente sob o cursor
DONE = (40, 160, 70)       # verde: ambiente ja processado


def num(text, name, lo, hi):
    try:
        v = float(text.strip().replace(u",", u"."))
    except Exception:
        raise ValueError(u"Valor inv\u00e1lido em \"{}\": {}".format(name, text))
    if v < lo - 1e-9 or v > hi + 1e-9:
        raise ValueError(u"\"{}\" deve estar entre {} e {}.".format(name, lo, hi))
    return v


class BarrasWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, os.path.join(HERE, "barras.xaml"))
        self.params = None
        self.cfg = script.get_config()
        self.cb_lav.SelectedIndex = 1 if self.cfg.get_option("lav_mode", "horizontal") == "vertical" else 0
        self.tb_diam.Text = self.cfg.get_option("diam", "35")
        self.tb_gap.Text = self.cfg.get_option("gap", "40")
        self.chk_replace.IsChecked = self.cfg.get_option("replace", True)
        self.chk_circle.IsChecked = self.cfg.get_option("circle", True)
        self.btn_ok.Click += self.on_ok
        self.btn_cancel.Click += self.on_cancel

    def on_cancel(self, sender, args):
        self.Close()

    def on_ok(self, sender, args):
        try:
            diam = num(self.tb_diam.Text, u"di\u00e2metro do tubo", 30, 45)
            gap = num(self.tb_gap.Text, u"livre entre parede e barra", 40, 60)
        except ValueError as ex:
            forms.alert(ex.args[0], title=TITLE)
            return
        prm = bp.Params()
        prm.tube_d = diam * bp.MM
        prm.gap = gap * bp.MM
        prm.axis_ref = "parede"    # eixo da bacia a 0,40 m da parede lateral (Fig. 100 e 101)
        prm.lav_mode = "vertical" if self.cb_lav.SelectedIndex == 1 else "horizontal"
        prm.remove_existing = bool(self.chk_replace.IsChecked)
        prm.draw_circle = bool(self.chk_circle.IsChecked)
        self.cfg.circle = prm.draw_circle
        self.cfg.lav_mode = prm.lav_mode
        self.cfg.diam = self.tb_diam.Text
        self.cfg.gap = self.tb_gap.Text
        self.cfg.replace = prm.remove_existing
        script.save_config()
        self.params = prm
        self.Close()


def room_at(doc, view, p):
    lvl = view.GenLevel
    z = (lvl.Elevation if lvl else p.Z) + 1.0
    pt = DB.XYZ(p.X, p.Y, z)
    for r in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Rooms).WhereElementIsNotElementType():
        if r.Area <= 0 or r.Level is None:
            continue
        if lvl is not None and bp.idval(r.LevelId) != bp.idval(lvl.Id):
            continue
        if r.IsPointInRoom(pt):
            return r
    return None


def _ear_clip(poly):
    """Triangula um poligono simples 2D (lista de (x, y)). Retorna triangulos de indices."""
    pts = list(poly)
    area = sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
    idx = list(range(len(pts)))
    if area < 0:
        idx.reverse()
    out = []
    guard = 0
    while len(idx) > 3 and guard < 5000:
        guard += 1
        n = len(idx)
        for k in range(n):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % n]
            a, b, c = pts[i0], pts[i1], pts[i2]
            if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) <= 1e-12:
                continue
            inside = False
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                p = pts[j]
                d1 = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
                d2 = (c[0] - b[0]) * (p[1] - b[1]) - (c[1] - b[1]) * (p[0] - b[0])
                d3 = (a[0] - c[0]) * (p[1] - c[1]) - (a[1] - c[1]) * (p[0] - c[0])
                if d1 >= 0 and d2 >= 0 and d3 >= 0:
                    inside = True
                    break
            if not inside:
                out.append((i0, i1, i2))
                idx.pop(k)
                break
        else:
            break
    if len(idx) == 3:
        out.append(tuple(idx))
    return out


def room_shape(room, z):
    """Triangulos (preenchimento) e segmentos (contorno) do ambiente na altura z."""
    def P(p):
        return DB.XYZ(p.X, p.Y, z)
    tris = []
    try:
        geom = room.get_Geometry(DB.Options())
        if geom is not None:
            for s in bp._iter_solids(geom):
                for f in s.Faces:
                    if isinstance(f, DB.PlanarFace) and f.FaceNormal.Z < -0.99:
                        m = f.Triangulate()
                        for i in range(m.NumTriangles):
                            t = m.get_Triangle(i)
                            tris.append((P(t.get_Vertex(0)), P(t.get_Vertex(1)), P(t.get_Vertex(2))))
    except Exception:
        tris = []
    edges = []
    loops = room.GetBoundarySegments(DB.SpatialElementBoundaryOptions()) or []
    for li, loop in enumerate(loops):
        poly = []
        for sg in loop:
            pts = list(sg.GetCurve().Tessellate())
            for a, b in zip(pts[:-1], pts[1:]):
                edges.append((P(a), P(b)))
            poly.extend([(p.X, p.Y) for p in pts[:-1]])
        if not tris and li == 0 and len(poly) >= 3:
            for i0, i1, i2 in _ear_clip(poly):
                tris.append(tuple(DB.XYZ(poly[i][0], poly[i][1], z) for i in (i0, i1, i2)))
    return tris, edges


class RoomPicker(object):
    """Destaca o ambiente sob o cursor (como o comando Ambiente do Revit) e mostra o nome ao lado do cursor."""

    def __init__(self, doc, uidoc, view):
        self.uidoc = uidoc
        self.view = view
        lvl = view.GenLevel
        self.zt = lvl.Elevation + 1.0
        z = pv.preview_z(doc, view)
        fixtures = []
        for bic in bp.FIX_CATS:
            for el in DB.FilteredElementCollector(doc).OfCategory(bic).WhereElementIsNotElementType():
                if isinstance(el, DB.FamilyInstance):
                    k = bp.classify(el)
                    if k in ("bacia", "lav"):
                        c = bp._bb_center(el)
                        if c is not None:
                            fixtures.append((k, DB.XYZ(c.X, c.Y, self.zt)))
        self.items = []
        for r in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Rooms).WhereElementIsNotElementType():
            if r.Area <= 0 or r.Level is None or bp.idval(r.LevelId) != bp.idval(lvl.Id):
                continue
            bb = r.get_BoundingBox(None)
            if bb is None:
                continue
            try:
                tris, edges = room_shape(r, z)
            except Exception:
                tris, edges = [], []
            name = r.get_Parameter(DB.BuiltInParameter.ROOM_NAME).AsString() or u"(sem nome)"
            num = r.get_Parameter(DB.BuiltInParameter.ROOM_NUMBER)
            self.items.append({"room": r, "id": bp.idval(r.Id), "bb": (bb.Min.X, bb.Min.Y, bb.Max.X, bb.Max.Y),
                               "tris": tris, "edges": edges, "nb": None, "nl": None,
                               "label": u"{} {}".format(num.AsString() if num else u"", name).strip()})
        self.fixtures = fixtures
        self.done = {}
        self.hover = None
        self.ghost = pv.GhostServer(view.Id)
        self.hwnd = __revit__.MainWindowHandle.ToInt64()
        self.tip = self._make_tip()
        self.timer = DispatcherTimer()
        self.timer.Interval = TimeSpan.FromMilliseconds(50)
        self.timer.Tick += self._tick

    # etiqueta ao lado do cursor
    def _make_tip(self):
        w = SW.Window()
        w.WindowStyle = getattr(SW.WindowStyle, "None")
        w.AllowsTransparency = True
        w.ResizeMode = SW.ResizeMode.NoResize
        w.ShowInTaskbar = False
        w.ShowActivated = False
        w.Topmost = True
        w.Focusable = False
        w.IsHitTestVisible = False
        w.SizeToContent = SW.SizeToContent.WidthAndHeight
        tb = TextBlock()
        tb.Foreground = Brushes.White
        tb.FontFamily = FontFamily("Segoe UI")
        tb.FontSize = 12
        tb.Margin = SW.Thickness(8, 4, 8, 5)
        w.Content = tb
        w.Tag = tb
        return w

    def _show_tip(self, it):
        if it is None:
            if self.tip.IsVisible:
                self.tip.Hide()
            return
        from System.Windows.Forms import Cursor
        if it["nb"] is None:
            b = it["bb"]
            nb = nl = 0
            for k, c in self.fixtures:
                if b[0] <= c.X <= b[2] and b[1] <= c.Y <= b[3] and it["room"].IsPointInRoom(c):
                    if k == "bacia":
                        nb += 1
                    else:
                        nl += 1
            it["nb"], it["nl"] = nb, nl
        if it["id"] in self.done:
            col = DONE
            sub = u"j\u00e1 processado - clique para refazer"
        else:
            col = HOVER
            if it["nb"] or it["nl"]:
                sub = u"{} bacia(s), {} lavat\u00f3rio(s) - clique para colocar as barras".format(it["nb"], it["nl"])
            else:
                sub = u"nenhuma bacia ou lavat\u00f3rio encontrado"
        self.tip.Background = SolidColorBrush(Color.FromArgb(235, col[0], col[1], col[2]))
        self.tip.Tag.Text = u"{}\n{}".format(it["label"], sub)
        if not self.tip.IsVisible:
            self.tip.Show()
        pos = Cursor.Position
        src = SW.PresentationSource.FromVisual(self.tip)
        x, y = pos.X + 18, pos.Y + 20
        if src is not None and src.CompositionTarget is not None:
            pt = src.CompositionTarget.TransformFromDevice.Transform(SW.Point(x, y))
            x, y = pt.X, pt.Y
        self.tip.Left = x
        self.tip.Top = y

    def at(self, x, y):
        p = DB.XYZ(x, y, self.zt)
        for it in self.items:
            b = it["bb"]
            if b[0] <= x <= b[2] and b[1] <= y <= b[3] and it["room"].IsPointInRoom(p):
                return it
        return None

    def redraw(self):
        tris, lines = [], []
        for it in self.items:
            if it is self.hover:
                col, tr = HOVER, 150
            elif it["id"] in self.done:
                col, tr = DONE, 190
            else:
                continue
            tris.extend((a, b, c, col, tr) for a, b, c in it["tris"])
            lines.extend((a, b, col) for a, b in it["edges"])
        self.ghost.set(tris, lines)
        try:
            self.uidoc.RefreshActiveView()
        except Exception:
            pass

    def _tick(self, sender, args):
        try:
            p = pv.cursor_on_view(self.uidoc, self.view, self.hwnd)
            it = self.at(p[0], p[1]) if p else None
            if it is not self.hover:
                self.hover = it
                self.redraw()
            self._show_tip(it)
        except Exception:
            pass

    def start(self):
        self.ghost.register()
        self.timer.Start()

    def pause(self):
        self.timer.Stop()
        self.hover = None
        self.tip.Hide()
        self.redraw()

    def resume(self):
        self.timer.Start()

    def mark(self, room, ok):
        self.done[bp.idval(room.Id)] = ok
        self.redraw()

    def stop(self):
        self.timer.Stop()
        try:
            self.tip.Close()
        except Exception:
            pass
        self.ghost.unregister()
        try:
            self.uidoc.RefreshActiveView()
        except Exception:
            pass


def bullets(items):
    return u"\n".join(u"\u2022 " + s for s in items)


def ask(rm, plan_fix, plan_keep, prm):
    """Mostra o diagnostico e pergunta o que fazer. Retorna 'adequar', 'manter' ou None."""
    td = UI.TaskDialog(TITLE)
    td.MainInstruction = u"{} {}".format(rm.number, rm.name).strip()
    found = u"{} bacia(s), {} lavat\u00f3rio(s)".format(len(rm.toilets), len(rm.lavs))
    txt = [found + u"."]
    if plan_fix.issues:
        txt.append(u"")
        txt.append(u"FORA DA NORMA:")
        txt.append(bullets(plan_fix.issues))
    else:
        txt.append(u"Bacias e lavat\u00f3rios dentro da norma.")
    if plan_fix.fixes:
        txt.append(u"")
        txt.append(u"Para adequar:")
        txt.append(bullets([f.desc for f in plan_fix.fixes]))
    if plan_fix.warns:
        txt.append(u"")
        txt.append(u"ATEN\u00c7\u00c3O:")
        txt.append(bullets(plan_fix.warns))
    if rm.existing_bars:
        txt.append(u"")
        if prm.remove_existing:
            txt.append(u"{} barra(s) que j\u00e1 est\u00e3o no ambiente ser\u00e3o apagadas.".format(len(rm.existing_bars)))
        else:
            txt.append(u"{} barra(s) j\u00e1 existem no ambiente e ser\u00e3o mantidas (podem ficar duplicadas).".format(len(rm.existing_bars)))
    td.MainContent = u"\n".join(txt)
    det = [u"Medi\u00e7\u00f5es:", bullets(plan_fix.info), u"", u"Barras que ser\u00e3o colocadas:",
           bullets([u"{} {} cm - {}".format(bp.KIND_NAMES[b.kind], b.L_cm, b.note) for b in plan_fix.bars])]
    td.ExpandedContent = u"\n".join(det)
    if plan_fix.fixes:
        td.AddCommandLink(UI.TaskDialogCommandLinkId.CommandLink1, u"Adequar \u00e0 norma e colocar as barras",
                          u"Move/eleva as lou\u00e7as como acima e coloca as barras nas posi\u00e7\u00f5es da norma.")
        td.AddCommandLink(UI.TaskDialogCommandLinkId.CommandLink2, u"S\u00f3 colocar as barras",
                          u"N\u00e3o mexe nas lou\u00e7as; as barras seguem a posi\u00e7\u00e3o atual delas.")
    else:
        td.AddCommandLink(UI.TaskDialogCommandLinkId.CommandLink1, u"Colocar as barras",
                          u"{} barra(s).".format(len(plan_keep.bars)))
    td.AddCommandLink(UI.TaskDialogCommandLinkId.CommandLink3, u"Pular este ambiente")
    res = td.Show()
    if res == UI.TaskDialogResult.CommandLink1:
        return "adequar"
    if res == UI.TaskDialogResult.CommandLink2:
        return "manter"
    return None


def process(doc, room, prm, view=None):
    rm = bp.analyze_room(doc, room)
    label = u"{} {}".format(rm.number, rm.name).strip()
    if not rm.toilets and not rm.lavs:
        msg = u"nenhuma bacia ou lavat\u00f3rio encontrado"
        if rm.problems:
            msg += u" (" + u"; ".join(rm.problems) + u")"
        forms.alert(u"{}: {}.".format(label, msg), title=TITLE)
        return {"ok": False, "nome": label, "msg": msg}
    plan_fix = bp.design(rm, prm, True)
    plan_keep = bp.design(rm, prm, False)
    choice = ask(rm, plan_fix, plan_keep, prm)
    if choice is None:
        return {"ok": False, "nome": label, "msg": u"pulado"}
    adequar = choice == "adequar"
    plan = plan_fix if adequar else plan_keep
    tg = DB.TransactionGroup(doc, u"Barras PCD - {}".format(label))
    tg.Start()
    try:
        syms, created = bp.ensure_symbols(doc, plan, prm)
        res = bp.apply(doc, rm, plan, syms, prm, adequar, view)
        tg.Assimilate()
    except Exception:
        if tg.HasStarted() and not tg.HasEnded():
            tg.RollBack()
        raise
    pend = [i for i in plan.issues if i.startswith(u"Giro")] if adequar else plan_fix.issues
    res.update({"ok": True, "nome": label, "criadas": created, "adequou": adequar,
                "pendentes": pend, "avisos": plan.warns + rm.problems})
    return res


def _cancel_pick(hwnd):
    """Encerra o PickPoint do Revit como se fosse ESC."""
    try:
        u = pv._user32()
        u.SetForegroundWindow(hwnd)
        u.keybd_event(0x1B, 0, 0, 0)
        u.keybd_event(0x1B, 0, 2, 0)
    except Exception:
        pass


class DoneBar(object):
    """Janelinha flutuante com o botao Concluido enquanto o usuario clica nos ambientes."""

    def __init__(self, hwnd):
        from System import IntPtr
        from System.Windows.Interop import WindowInteropHelper
        from System.Windows.Controls import StackPanel, Button, Orientation
        self.hwnd = hwnd
        self.finished = False
        w = SW.Window()
        w.Title = TITLE
        w.WindowStyle = SW.WindowStyle.ToolWindow
        w.ResizeMode = SW.ResizeMode.NoResize
        w.SizeToContent = SW.SizeToContent.WidthAndHeight
        w.ShowInTaskbar = False
        w.ShowActivated = False
        w.Topmost = True
        w.FontFamily = FontFamily("Segoe UI")
        w.FontSize = 12
        sp = StackPanel()
        sp.Orientation = Orientation.Horizontal
        sp.Margin = SW.Thickness(10, 8, 10, 8)
        self.txt = TextBlock()
        self.txt.VerticalAlignment = SW.VerticalAlignment.Center
        self.txt.Margin = SW.Thickness(0, 0, 14, 0)
        self.txt.Width = 260
        self.txt.TextWrapping = SW.TextWrapping.Wrap
        sp.Children.Add(self.txt)
        btn = Button()
        btn.Content = u"Conclu\u00eddo"
        btn.Padding = SW.Thickness(18, 5, 18, 5)
        btn.FontWeight = SW.FontWeights.SemiBold
        btn.Background = SolidColorBrush(Color.FromArgb(255, 40, 160, 70))
        btn.Foreground = Brushes.White
        btn.Click += self._on_done
        sp.Children.Add(btn)
        w.Content = sp
        w.Closing += self._on_close
        WindowInteropHelper(w).Owner = IntPtr(hwnd)
        self.win = w
        self.set_count(0)

    def set_count(self, n):
        self.txt.Text = u"Clique dentro de cada sanit\u00e1rio. Ambientes feitos: {}.\nAo terminar, clique em Conclu\u00eddo.".format(n)

    def _finish(self):
        if not self.finished:
            self.finished = True
            _cancel_pick(self.hwnd)

    def _on_done(self, sender, args):
        self._finish()
        try:
            self.win.Hide()
        except Exception:
            pass

    def _on_close(self, sender, args):
        self._finish()

    def show(self):
        self.win.Show()
        try:
            import ctypes

            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            rc = RECT()
            pv._user32().GetWindowRect(ctypes.c_void_p(self.hwnd), ctypes.byref(rc))
            src = SW.PresentationSource.FromVisual(self.win)
            m = src.CompositionTarget.TransformFromDevice
            tl = m.Transform(SW.Point(rc.left, rc.top))
            br = m.Transform(SW.Point(rc.right, rc.bottom))
            self.win.Left = (tl.X + br.X) / 2.0 - self.win.ActualWidth / 2.0
            self.win.Top = tl.Y + 170
        except Exception:
            self.win.WindowStartupLocation = SW.WindowStartupLocation.CenterScreen

    def hide(self):
        try:
            self.win.Hide()
        except Exception:
            pass

    def unhide(self):
        if not self.finished:
            try:
                self.win.Show()
            except Exception:
                pass

    def close(self):
        self.finished = True
        try:
            self.win.Close()
        except Exception:
            pass


def main():
    doc = revit.doc
    uidoc = revit.uidoc
    view = uidoc.ActiveView
    dlg = BarrasWindow()
    dlg.ShowDialog()
    prm = dlg.params
    if prm is None:
        return

    rooms = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    rooms = [r for r in rooms if isinstance(r, DB.SpatialElement) and r.Category is not None and
             bp.idval(r.Category.Id) == int(DB.BuiltInCategory.OST_Rooms)]
    results = []
    if rooms:
        for r in rooms:
            try:
                results.append(process(doc, r, prm, view))
            except Exception as ex:
                results.append({"ok": False, "nome": r.get_Parameter(DB.BuiltInParameter.ROOM_NAME).AsString(),
                                "msg": u"{}".format(ex)})
                print(traceback.format_exc())
    else:
        if not isinstance(view, DB.ViewPlan):
            forms.alert(u"Abra uma vista de planta para clicar nos sanit\u00e1rios (ou selecione os ambientes antes).", title=TITLE)
            return
        if view.GenLevel is None:
            forms.alert(u"A vista ativa n\u00e3o tem n\u00edvel associado. Abra uma planta de piso.", title=TITLE)
            return
        prompt = u"Barras PCD: passe o mouse para ver o ambiente destacado e clique dentro do sanit\u00e1rio (Conclu\u00eddo para terminar)"
        picker = RoomPicker(doc, uidoc, view)
        bar = DoneBar(picker.hwnd)
        try:
            picker.start()
            bar.show()
            while not bar.finished:
                try:
                    p = uidoc.Selection.PickPoint(getattr(UI.Selection.ObjectSnapTypes, "None"), prompt)
                except OperationCanceledException:
                    break
                if bar.finished:
                    break
                it = picker.at(p.X, p.Y)
                room = it["room"] if it else room_at(doc, view, p)
                picker.pause()
                bar.hide()
                if room is None:
                    forms.alert(u"N\u00e3o achei ambiente (Room) nesse ponto. Crie o ambiente do sanit\u00e1rio e tente de novo.", title=TITLE)
                else:
                    try:
                        r = process(doc, room, prm, view)
                    except Exception as ex:
                        r = {"ok": False, "nome": room.get_Parameter(DB.BuiltInParameter.ROOM_NAME).AsString(),
                             "msg": u"{}".format(ex)}
                        print(traceback.format_exc())
                    results.append(r)
                    if r.get("ok"):
                        picker.mark(room, True)
                    bar.set_count(len(picker.done))
                bar.unhide()
                picker.resume()
        finally:
            bar.close()
            picker.stop()
    if not results:
        return

    lines = []
    for r in results:
        if not r.get("ok"):
            lines.append(u"{}: n\u00e3o alterado ({}).".format(r.get("nome"), r.get("msg")))
            continue
        t = u"{}: {} barra(s) colocada(s)".format(r["nome"], r["barras"])
        if r["ajustes"]:
            t += u", {} lou\u00e7a(s) adequada(s)".format(r["ajustes"])
        if r["soculos"]:
            t += u", {} s\u00f3culo(s)".format(r["soculos"])
        if r["removidas"]:
            t += u", {} barra(s) antiga(s) apagada(s)".format(r["removidas"])
        if r.get("circulo"):
            t += u", c\u00edrculo de giro \u00f8 1,50 m desenhado"
        lines.append(t + u".")
        if r["cotas"]:
            vs = sorted(set(v for v in r["cotas"] if v))
            lines.append(u"   {} cota(s) estavam amarradas nas barras antigas e foram apagadas ou perderam a refer\u00eancia - refa\u00e7a nas vistas: {}.".format(
                len(r["cotas"]), u", ".join(vs)))
        for s in r["pendentes"]:
            lines.append(u"   CONTINUA FORA DA NORMA: " + s)
        for s in r["avisos"]:
            lines.append(u"   Aten\u00e7\u00e3o: " + s)
        if r["criadas"]:
            lines.append(u"   Fam\u00edlias criadas: " + u", ".join(r["criadas"]))
    lines.append(u"")
    lines.append(u"Para desfazer: Ctrl+Z (um passo por ambiente). Ao mover/elevar lou\u00e7as, confira as liga\u00e7\u00f5es de tubula\u00e7\u00e3o.")
    forms.alert(u"\n".join(lines), title=TITLE)


main()
