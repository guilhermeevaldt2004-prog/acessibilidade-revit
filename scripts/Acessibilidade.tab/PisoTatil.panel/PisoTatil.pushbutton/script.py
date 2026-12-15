# -*- coding: utf-8 -*-
"""Desenhe o eixo do caminho com linhas de modelo e o plugin cria as placas de piso tatil direcional e de alerta (NBR 16537), coladas na superficie do piso ou da topografia."""
import os
import traceback

import clr
clr.AddReference("System.Windows.Forms")
clr.AddReference("WindowsBase")
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
from System.Windows.Forms import SendKeys
from System import TimeSpan
from System.Collections.Generic import List
from System.Windows.Threading import DispatcherTimer

from pyrevit import revit, DB, UI, forms, script

import pisotatil_core as core
core = reload(core)
import pisotatil_preview as pv
pv = reload(pv)

__persistentengine__ = True

HERE = os.path.dirname(__file__)
TITLE = core.TACTILE_PREFIX


def ask_number(text, name, lo, hi):
    try:
        v = float(text.strip().replace(u",", u"."))
    except Exception:
        raise ValueError(u"Valor inv\u00e1lido em \"{}\": {}".format(name, text))
    if v < lo or v > hi:
        raise ValueError(u"\"{}\" deve estar entre {} e {}.".format(name, lo, hi))
    return v


def params_from_config():
    cfg = script.get_config()
    prm = core.Params()
    try:
        txt = str(cfg.get_option("size", "40x40")).lower().replace(" ", "")
        parts = txt.split("x")
        if len(parts) == 1:
            parts = parts * 2
        prm.plate_len = ask_number(parts[0], "c", 10, 120) * core.CM
        prm.plate_wid = ask_number(parts[1], "l", 10, 120) * core.CM
        prm.lanes = int(ask_number(str(cfg.get_option("lanes", "1")), "n", 1, 6))
        prm.angle_limit = ask_number(str(cfg.get_option("angle", "150")), "a", 90, 179)
        prm.corner_alert = bool(cfg.get_option("corner", True))
        prm.junction_alert = bool(cfg.get_option("junction", True))
        prm.end_alert = bool(cfg.get_option("end", False))
    except Exception:
        prm = core.Params()
    return prm


class ConfigWindow(forms.WPFWindow):
    def __init__(self, n_lines):
        forms.WPFWindow.__init__(self, os.path.join(HERE, "config.xaml"))
        self.params = None
        self.cfg = script.get_config()
        self.info.Text = u"{} linha(s) encontrada(s). Escolha as dimens\u00f5es das placas.".format(n_lines)
        for name, _ in core.COLORS:
            self.cb_color.Items.Add(name)
        self.cb_size.Text = self.cfg.get_option("size", "40x40")
        self.tb_lanes.Text = str(self.cfg.get_option("lanes", "1"))
        self.tb_thick.Text = self.cfg.get_option("thick", "2,5")
        self.tb_angle.Text = str(self.cfg.get_option("angle", "150"))
        color = self.cfg.get_option("color", core.COLORS[0][0])
        names = [c[0] for c in core.COLORS]
        self.cb_color.SelectedIndex = names.index(color) if color in names else 0
        self.chk_corner.IsChecked = self.cfg.get_option("corner", True)
        self.chk_junction.IsChecked = self.cfg.get_option("junction", True)
        self.chk_end.IsChecked = self.cfg.get_option("end", False)
        self.chk_delete.IsChecked = self.cfg.get_option("delete", True)
        self.btn_ok.Click += self.on_ok
        self.btn_cancel.Click += self.on_cancel

    def on_cancel(self, sender, args):
        self.Close()

    def on_ok(self, sender, args):
        try:
            txt = self.cb_size.Text.lower().replace(u" ", u"").replace(u"\u00d7", u"x")
            parts = txt.split(u"x")
            if len(parts) == 1:
                parts = parts * 2
            if len(parts) != 2:
                raise ValueError(u"Use o formato comprimento x largura, por exemplo 40x40.")
            plen = ask_number(parts[0], u"comprimento", 10, 120)
            pwid = ask_number(parts[1], u"largura", 10, 120)
            lanes = int(ask_number(self.tb_lanes.Text, u"placas na largura", 1, 6))
            thick = ask_number(self.tb_thick.Text, u"espessura", 0.1, 15)
            angle = ask_number(self.tb_angle.Text, u"\u00e2ngulo", 90, 179)
        except ValueError as ex:
            forms.alert(ex.args[0], title=TITLE)
            return
        prm = core.Params()
        prm.plate_len = plen * core.CM
        prm.plate_wid = pwid * core.CM
        prm.lanes = lanes
        prm.thick = thick * core.CM
        prm.angle_limit = angle
        prm.color_name, prm.color = core.COLORS[max(0, self.cb_color.SelectedIndex)]
        prm.corner_alert = bool(self.chk_corner.IsChecked)
        prm.junction_alert = bool(self.chk_junction.IsChecked)
        prm.end_alert = bool(self.chk_end.IsChecked)
        prm.delete_lines = bool(self.chk_delete.IsChecked)
        self.cfg.size = self.cb_size.Text
        self.cfg.lanes = str(lanes)
        self.cfg.thick = self.tb_thick.Text
        self.cfg.angle = self.tb_angle.Text
        self.cfg.color = prm.color_name
        self.cfg.corner = prm.corner_alert
        self.cfg.junction = prm.junction_alert
        self.cfg.end = prm.end_alert
        self.cfg.delete = prm.delete_lines
        script.save_config()
        self.params = prm
        self.Close()


def run_build(uidoc, lines):
    doc = uidoc.Document
    dlg = ConfigWindow(len(lines))
    dlg.ShowDialog()
    prm = dlg.params
    if prm is None:
        return
    try:
        with forms.ProgressBar(title=u"Criando piso t\u00e1til... ({value} de {max_value})") as pb:
            stats = core.build(doc, uidoc.ActiveView, lines, prm,
                               progress=lambda i, n: pb.update_progress(i, n))
    except Exception as ex:
        forms.alert(u"N\u00e3o foi poss\u00edvel criar o piso t\u00e1til.\n\n{}".format(ex),
                    expanded=traceback.format_exc(), title=TITLE)
        return
    msg = [
        u"Piso t\u00e1til criado ({}).".format(prm.size_label()),
        u"",
        u"Placas direcionais: {}".format(stats["direcional"]),
        u"Placas de alerta: {}".format(stats["alerta"]),
        u"Mudan\u00e7as de dire\u00e7\u00e3o com alerta: {}".format(stats["cantos_alerta"]),
        u"Mudan\u00e7as suaves (sem alerta): {}".format(stats["cantos_suaves"]),
        u"Encontros de 3 ou 4 faixas: {}".format(stats["encontros"]),
    ]
    if stats["sem_piso"]:
        msg.append(u"")
        msg.append(u"Aten\u00e7\u00e3o: {} placa(s) sem piso/topografia embaixo foram colocadas no n\u00edvel da vista.".format(stats["sem_piso"]))
    if stats["falhas"]:
        msg.append(u"Aten\u00e7\u00e3o: {} placa(s) n\u00e3o puderam ser criadas.".format(stats["falhas"]))
    msg.append(u"")
    msg.append(u"Para desfazer tudo: Ctrl+Z.")
    forms.alert(u"\n".join(msg), title=TITLE)


class Handler(UI.IExternalEventHandler):
    def __init__(self):
        self.action = None

    def Execute(self, uiapp):
        action = self.action
        self.action = None
        if action is None:
            return
        try:
            action(uiapp)
        except Exception as ex:
            forms.alert(u"Erro no piso t\u00e1til: {}".format(ex), expanded=traceback.format_exc(), title=TITLE)

    def GetName(self):
        return "Piso Tatil"


AXIS_STYLE = u"Piso T\u00e1til - Eixo"
AXIS_COLOR = (255, 0, 255)
AXIS_WEIGHT = 8


def axis_line_style(doc):
    cats = doc.Settings.Categories
    lines_cat = cats.get_Item(DB.BuiltInCategory.OST_Lines)
    sub = None
    for c in lines_cat.SubCategories:
        if c.Name == AXIS_STYLE:
            sub = c
            break
    if sub is None:
        sub = cats.NewSubcategory(lines_cat, AXIS_STYLE)
    sub.LineColor = DB.Color(AXIS_COLOR[0], AXIS_COLOR[1], AXIS_COLOR[2])
    sub.SetLineWeight(AXIS_WEIGHT, DB.GraphicsStyleType.Projection)
    return sub.GetGraphicsStyle(DB.GraphicsStyleType.Projection)


def hidden_spot(uidoc, view):
    z = view.Origin.Z
    try:
        if view.CropBoxActive:
            cb = view.CropBox
            pts = [cb.Transform.OfPoint(DB.XYZ(x, y, 0)) for x in (cb.Min.X, cb.Max.X) for y in (cb.Min.Y, cb.Max.Y)]
            return DB.XYZ(max(p.X for p in pts) + 60.0, max(p.Y for p in pts) + 60.0, z)
    except Exception:
        pass
    for uv in uidoc.GetOpenUIViews():
        if uv.ViewId == view.Id:
            a, b = uv.GetZoomCorners()
            return DB.XYZ(max(a.X, b.X) + 1600.0, max(a.Y, b.Y) + 1600.0, z)
    return view.Origin + DB.XYZ(1600.0, 1600.0, 0)


def create_seed(uidoc):
    doc = uidoc.Document
    view = uidoc.ActiveView
    t = DB.Transaction(doc, u"Piso T\u00e1til - linha")
    t.Start()
    try:
        gs = axis_line_style(doc)
        c = hidden_spot(uidoc, view)
        seed = doc.Create.NewDetailCurve(view, DB.Line.CreateBound(c, c + DB.XYZ(0.3, 0, 0)))
        seed.LineStyle = gs
        t.Commit()
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        return None
    return seed.Id


def delete_ids(doc, ids):
    ids = [i for i in ids if doc.GetElement(i) is not None]
    if not ids:
        return
    t = DB.Transaction(doc, u"Piso T\u00e1til - limpar")
    t.Start()
    doc.Delete(List[DB.ElementId](ids))
    t.Commit()


LINE_TYPES = (DB.CurveElementType.ModelCurve, DB.CurveElementType.DetailCurve)


def line_elements(doc):
    return [c for c in DB.FilteredElementCollector(doc).OfClass(DB.CurveElement)
            if c.CurveElementType in LINE_TYPES]


def focus_revit(hwnd):
    try:
        import ctypes
        user32 = ctypes.windll.user32
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def send_escape(hwnd, use_keyboard=False):
    focus_revit(hwnd)
    try:
        import ctypes
        user32 = ctypes.windll.user32
        h = ctypes.c_void_p(hwnd)
        for _ in range(2):
            user32.PostMessageW(h, 0x0100, 0x1B, 0)
            user32.PostMessageW(h, 0x0101, 0x1B, 0)
        if use_keyboard:
            for _ in range(2):
                user32.keybd_event(0x1B, 0, 0, 0)
                user32.keybd_event(0x1B, 0, 2, 0)
    except Exception:
        try:
            SendKeys.SendWait("{ESC}{ESC}")
        except Exception:
            pass


class DrawWindow(forms.WPFWindow):
    def __init__(self, doc, view, known_ids, handler, event, revit_hwnd):
        forms.WPFWindow.__init__(self, os.path.join(HERE, "desenhar.xaml"))
        self.doc_path = doc.PathName or doc.Title
        self.view_id = view.Id
        self.known = known_ids
        self.handler = handler
        self.event = event
        self.hwnd = revit_hwnd
        self.pending = False
        self.retries = 0
        self.timer = DispatcherTimer()
        self.timer.Interval = TimeSpan.FromMilliseconds(700)
        self.timer.Tick += self.on_tick
        self.btn_draw.Click += self.on_draw
        self.btn_done.Click += self.on_done
        self.btn_cancel.Click += self.on_cancel
        self.btn_done.IsEnabled = False
        self.seeds = []
        self.cleaned = False
        self.Closed += self.on_closed
        self.app = doc.Application
        self.uidoc = __revit__.ActiveUIDocument
        self.view = view
        self.preview = None
        self.anchor = None
        self.last_cursor = None
        self.prev_esc = False
        self.prev_lbtn = False
        self.drawing = False
        self.creating_seed = False
        self.live_timer = DispatcherTimer()
        self.live_timer.Interval = TimeSpan.FromMilliseconds(50)
        self.live_timer.Tick += self.on_live
        self._dc = self.on_doc_changed
        try:
            prm = params_from_config()
            self.preview = pv.Preview(doc, view, prm)
            self.preview.register()
            self.app.DocumentChanged += self._dc
            self.preview_info.Text = u"Pr\u00e9-visualiza\u00e7\u00e3o: placas {} (\u00faltima configura\u00e7\u00e3o usada).".format(prm.size_label())
        except Exception as ex:
            self.preview = None
            self.preview_info.Text = u"Pr\u00e9-visualiza\u00e7\u00e3o indispon\u00edvel: {}".format(ex)

    def new_lines(self, doc):
        seed_vals = set(i.Value for i in self.seeds)
        return [c for c in line_elements(doc) if c.Id.Value not in self.known and c.Id.Value not in seed_vals
                and (c.CurveElementType == DB.CurveElementType.ModelCurve or c.OwnerViewId == self.view_id)]

    def on_doc_changed(self, sender, args):
        if self.preview is None or self.cleaned or self.creating_seed:
            return
        try:
            doc = args.GetDocument()
            if (doc.PathName or doc.Title) != self.doc_path:
                return
            seed_vals = set(i.Value for i in self.seeds)
            for eid in args.GetAddedElementIds():
                el = doc.GetElement(eid)
                if (isinstance(el, DB.CurveElement) and el.Id.Value not in seed_vals
                        and el.CurveElementType in LINE_TYPES and el.GeometryCurve is not None):
                    p = el.GeometryCurve.GetEndPoint(1)
                    self.anchor = (p.X, p.Y)
            self.preview.update(self.new_lines(doc))
            self.last_cursor = None
        except Exception:
            return
        self.refresh()

    def refresh(self):
        try:
            __revit__.ActiveUIDocument.RefreshActiveView()
        except Exception:
            pass

    def on_live(self, sender, args):
        if self.preview is None or self.cleaned or not self.drawing:
            return
        esc = pv.key_down(0x1B)
        lbtn = pv.key_down(0x01)
        if esc and not self.prev_esc:
            self.anchor = None
            self.last_cursor = None
            self.preview.show_live([])
            self.refresh()
        self.prev_esc = esc
        cur = pv.cursor_on_view(self.uidoc, self.view, self.hwnd)
        if lbtn and not self.prev_lbtn and cur is not None and self.anchor is None:
            self.anchor = cur
        self.prev_lbtn = lbtn
        if self.anchor is None or cur is None:
            return
        if self.last_cursor is not None and abs(cur[0] - self.last_cursor[0]) + abs(cur[1] - self.last_cursor[1]) < 0.12:
            return
        self.last_cursor = cur
        try:
            dx = cur[0] - self.anchor[0]
            dy = cur[1] - self.anchor[1]
            if (dx * dx + dy * dy) ** 0.5 < 0.1:
                self.preview.show_live([])
            else:
                z = 0.0
                seg = DB.Line.CreateBound(DB.XYZ(self.anchor[0], self.anchor[1], z), DB.XYZ(cur[0], cur[1], z))
                self.preview.show_live([seg])
        except Exception:
            return
        self.refresh()

    def stop_live(self):
        self.drawing = False
        self.live_timer.Stop()

    def cleanup(self, uiapp):
        if self.cleaned:
            return
        self.stop_live()
        self.cleaned = True
        try:
            self.app.DocumentChanged -= self._dc
        except Exception:
            pass
        if self.preview is not None:
            self.preview.unregister()
        try:
            uiapp.ActiveUIDocument.RefreshActiveView()
        except Exception:
            pass

    def on_closed(self, sender, args):
        self.timer.Stop()
        self.stop_live()
        if not self.cleaned:
            seeds = list(self.seeds)

            def close_action(uiapp):
                self.cleanup(uiapp)
                delete_ids(uiapp.ActiveUIDocument.Document, seeds)
            self.handler.action = close_action
            self.event.Raise()
            send_escape(self.hwnd)

    def on_cancel(self, sender, args):
        self.Close()

    def start_drawing(self, uiapp):
        uidoc = uiapp.ActiveUIDocument
        self.creating_seed = True
        try:
            seed = create_seed(uidoc)
        finally:
            self.creating_seed = False
        self.anchor = None
        self.last_cursor = None
        self.prev_lbtn = pv.key_down(0x01)
        self.prev_esc = pv.key_down(0x1B)
        self.drawing = True
        self.live_timer.Start()
        if seed is not None:
            self.seeds.append(seed)
            uidoc.Selection.SetElementIds(List[DB.ElementId]([seed]))
            cmd = UI.RevitCommandId.LookupPostableCommandId(UI.PostableCommand.CreateSimilar)
        else:
            cmd = UI.RevitCommandId.LookupPostableCommandId(UI.PostableCommand.DetailLine)
        if uiapp.CanPostCommand(cmd):
            uiapp.PostCommand(cmd)

    def on_draw(self, sender, args):
        self.status.Text = u""
        self.btn_done.IsEnabled = True
        self.handler.action = self.start_drawing
        self.event.Raise()
        focus_revit(self.hwnd)

    def on_done(self, sender, args):
        self.status.Text = u""
        self.stop_live()
        if self.preview is not None:
            self.preview.show_live([])
        self.Hide()
        self.pending = True
        self.retries = 0
        self.handler.action = self.finish
        self.event.Raise()
        send_escape(self.hwnd)
        self.timer.Start()

    def on_tick(self, sender, args):
        if not self.pending or self.retries >= 4:
            self.timer.Stop()
            return
        self.retries += 1
        send_escape(self.hwnd, use_keyboard=True)

    def finish(self, uiapp):
        self.pending = False
        self.timer.Stop()
        uidoc = uiapp.ActiveUIDocument
        doc = uidoc.Document
        if (doc.PathName or doc.Title) != self.doc_path:
            self.Show()
            self.status.Text = u"Volte ao projeto onde as linhas foram desenhadas."
            return
        lines = self.new_lines(doc)
        if not lines:
            self.Show()
            self.status.Text = u"Nenhuma linha nova encontrada. Clique em Desenhar linhas, desenhe e depois em Concluir."
            return
        self.cleanup(uiapp)
        delete_ids(doc, self.seeds)
        self.seeds = []
        self.Close()
        run_build(uidoc, lines)


def main():
    doc = revit.doc
    uidoc = revit.uidoc
    view = uidoc.ActiveView
    if not isinstance(view, DB.ViewPlan):
        forms.alert(u"Abra uma vista de planta para desenhar o piso t\u00e1til.", title=TITLE)
        return

    selected = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    selected = [e for e in selected if isinstance(e, DB.CurveElement)
                and e.CurveElementType in LINE_TYPES]
    if selected:
        use = forms.alert(u"Existem {} linha(s) de modelo selecionada(s).\nUsar essas linhas como eixo do piso t\u00e1til?".format(len(selected)),
                          title=TITLE, yes=True, no=True)
        if use:
            run_build(uidoc, selected)
            return

    known = set(c.Id.Value for c in line_elements(doc))
    handler = Handler()
    event = UI.ExternalEvent.Create(handler)
    win = DrawWindow(doc, view, known, handler, event, __revit__.MainWindowHandle.ToInt64())
    win.show()


main()
