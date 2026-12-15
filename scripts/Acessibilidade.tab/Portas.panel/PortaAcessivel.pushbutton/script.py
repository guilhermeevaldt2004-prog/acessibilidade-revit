# -*- coding: utf-8 -*-
"""Adapta a porta clicada para porta acessivel (NBR 9050:2020): confere, adequa e coloca puxador, revestimento e placas."""
import os
import traceback

import clr
clr.AddReference("WindowsBase")
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
import System.Windows as SW
from System.Windows.Controls import TextBlock
from System.Windows.Media import SolidColorBrush, Color, Brushes, FontFamily

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException

import barras_pcd as bp
bp = reload(bp)
import porta_acessivel as pa
pa = reload(pa)
import pisotatil_preview as pv

HERE = os.path.dirname(__file__)
TITLE = u"Porta Acess\u00edvel (NBR 9050)"
MODES = ["sanit", "todas", "nenhuma"]


def num(text, name, lo, hi):
    try:
        v = float(text.strip().replace(u",", u"."))
    except Exception:
        raise ValueError(u"Valor inv\u00e1lido em \"{}\": {}".format(name, text))
    if v < lo - 1e-9 or v > hi + 1e-9:
        raise ValueError(u"\"{}\" deve estar entre {} e {}.".format(name, lo, hi))
    return v


class PortaWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, os.path.join(HERE, "porta.xaml"))
        self.params = None
        self.cfg = script.get_config()
        c = self.cfg
        self.cb_width.SelectedIndex = 1 if c.get_option("width", "0.90") == "1.00" else 0
        self.chk_flip.IsChecked = c.get_option("flip", True)
        self.chk_shift.IsChecked = c.get_option("shift", True)
        self.cb_pux.SelectedIndex = MODES.index(c.get_option("pux_mode", "sanit"))
        self.tb_pux_h.Text = c.get_option("pux_h", "0,90")
        self.tb_pux_d.Text = c.get_option("pux_d", "30")
        self.chk_kick.IsChecked = c.get_option("kick", True)
        self.chk_kick_both.IsChecked = c.get_option("kick_both", False)
        self.cb_sign.SelectedIndex = MODES.index(c.get_option("sign_mode", "sanit"))
        self.chk_door_sign.IsChecked = c.get_option("door_sign", True)
        self.chk_replace.IsChecked = c.get_option("replace", True)
        self.btn_ok.Click += self.on_ok
        self.btn_cancel.Click += self.on_cancel

    def on_cancel(self, sender, args):
        self.Close()

    def on_ok(self, sender, args):
        try:
            pux_h = num(self.tb_pux_h.Text, u"altura do puxador", 0.80, 1.10)
            pux_d = num(self.tb_pux_d.Text, u"di\u00e2metro do puxador", 25, 35)
        except ValueError as ex:
            forms.alert(ex.args[0], title=TITLE)
            return
        prm = pa.Params()
        prm.width_target = (1.00 if self.cb_width.SelectedIndex == 1 else 0.90) * bp.M
        prm.flip_sanit = bool(self.chk_flip.IsChecked)
        prm.shift = bool(self.chk_shift.IsChecked)
        prm.pux_mode = MODES[max(0, self.cb_pux.SelectedIndex)]
        prm.pux_h = pux_h * bp.M
        prm.pux_d = pux_d * bp.MM
        prm.kick = bool(self.chk_kick.IsChecked)
        prm.kick_both = prm.kick and bool(self.chk_kick_both.IsChecked)
        prm.sign_mode = MODES[max(0, self.cb_sign.SelectedIndex)]
        prm.door_sign = bool(self.chk_door_sign.IsChecked)
        prm.replace = bool(self.chk_replace.IsChecked)
        c = self.cfg
        c.width = "1.00" if self.cb_width.SelectedIndex == 1 else "0.90"
        c.flip = prm.flip_sanit
        c.shift = prm.shift
        c.pux_mode = prm.pux_mode
        c.pux_h = self.tb_pux_h.Text
        c.pux_d = self.tb_pux_d.Text
        c.kick = prm.kick
        c.kick_both = bool(self.chk_kick_both.IsChecked)
        c.sign_mode = prm.sign_mode
        c.door_sign = prm.door_sign
        c.replace = prm.replace
        script.save_config()
        self.params = prm
        self.Close()


class DoorFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, el):
        try:
            return isinstance(el, DB.FamilyInstance) and el.Category is not None and \
                bp.idval(el.Category.Id) == int(DB.BuiltInCategory.OST_Doors)
        except Exception:
            return False

    def AllowReference(self, ref, pt):
        return False


def bullets(items):
    return u"\n".join(u"\u2022 " + s for s in items)


def door_label(da):
    return u"{} ({} / {})".format(DB.Element.Name.GetValue(da.door.Symbol), da.labels[1], da.labels[-1])


def ask(da, pf, pk):
    """Mostra o diagnostico e pergunta o que fazer. Retorna 'adequar', 'manter' ou None."""
    td = UI.TaskDialog(TITLE)
    td.MainInstruction = u"Porta {}".format(door_label(da))
    txt = []
    if pf.issues:
        txt.append(u"FORA DA NORMA:")
        txt.append(bullets(pf.issues))
    else:
        txt.append(u"Porta dentro da norma.")
    if pf.fixes:
        txt.append(u"")
        txt.append(u"Para adequar:")
        txt.append(bullets(pf.fixes))
    warns = pf.warns
    if warns:
        txt.append(u"")
        txt.append(u"ATEN\u00c7\u00c3O:")
        txt.append(bullets(warns))
    if pf.items:
        txt.append(u"")
        txt.append(u"A porta passa a usar uma nova fam\u00edlia (c\u00f3pia da atual com o nome \"... - Acess\u00edvel NBR 9050\") "
                   u"com os acess\u00f3rios dentro dela. A fam\u00edlia original n\u00e3o \u00e9 alterada.")
    td.MainContent = u"\n".join(txt)
    det = [u"Medi\u00e7\u00f5es:", bullets(pf.info), u"", u"Acess\u00f3rios que v\u00e3o dentro da nova porta:",
           bullets(pf.items) if pf.items else u"(nenhum, pelas op\u00e7\u00f5es escolhidas)"]
    td.ExpandedContent = u"\n".join(det)
    if pf.fixes:
        td.AddCommandLink(UI.TaskDialogCommandLinkId.CommandLink1, u"Adequar \u00e0 norma e colocar os acess\u00f3rios",
                          u"Altera a porta como acima e coloca {} acess\u00f3rio(s).".format(len(pf.items)))
        td.AddCommandLink(UI.TaskDialogCommandLinkId.CommandLink2, u"S\u00f3 colocar os acess\u00f3rios",
                          u"N\u00e3o mexe na porta; {} acess\u00f3rio(s) na posi\u00e7\u00e3o atual.".format(len(pk.items)))
    else:
        td.AddCommandLink(UI.TaskDialogCommandLinkId.CommandLink1, u"Colocar os acess\u00f3rios",
                          u"{} acess\u00f3rio(s).".format(len(pk.items)))
    td.AddCommandLink(UI.TaskDialogCommandLinkId.CommandLink3, u"Pular esta porta")
    res = td.Show()
    if res == UI.TaskDialogResult.CommandLink1:
        return "adequar" if pf.fixes else "manter"
    if res == UI.TaskDialogResult.CommandLink2:
        return "manter"
    return None


def process(doc, door, prm, view=None):
    da = pa.analyze(doc, door, view)
    label = door_label(da)
    pf = pa.design(da, prm, True)
    pk = pa.design(da, prm, False)
    if not pf.fixes and not pk.items:
        forms.alert(u"Porta {}:\n\n{}\n\nNada a colocar com as op\u00e7\u00f5es escolhidas.{}".format(
            label, bullets(pf.issues) if pf.issues else u"Dentro da norma.",
            (u"\n\n" + bullets(pf.warns)) if pf.warns else u""), title=TITLE)
        return {"ok": False, "nome": label, "msg": u"nada a colocar"}
    choice = ask(da, pf, pk)
    if choice is None:
        return {"ok": False, "nome": label, "msg": u"pulada"}
    adequar = choice == "adequar"
    plan = pf if adequar else pk
    tg = DB.TransactionGroup(doc, u"Porta acess\u00edvel - {}".format(label))
    tg.Start()
    try:
        res = pa.apply(doc, door, plan, prm, view, adequar)
        tg.Assimilate()
    except Exception:
        if tg.HasStarted() and not tg.HasEnded():
            tg.RollBack()
        raise
    pend = []
    if not adequar:
        pend = pf.issues
    else:
        done_flip = plan.flip and res["ajustes"]
        for s in pf.issues:
            if res["ajustes"] and ((u"V\u00e3o" in s or u"Altura" in s) and plan.newW or
                                   (u"abre para dentro" in s and done_flip) or
                                   (u"ma\u00e7aneta" in s and abs(plan.shift) > 0)):
                continue
            pend.append(s)
    res.update({"ok": True, "nome": label, "adequou": adequar and bool(res["ajustes"]),
                "pendentes": pend, "avisos": [w for w in plan.warns if not w.startswith(u"Confira a ma\u00e7aneta")] + res["avisos"]})
    return res


def _cancel_pick(hwnd):
    """Encerra o PickObject do Revit como se fosse ESC."""
    try:
        u = pv._user32()
        u.SetForegroundWindow(hwnd)
        u.keybd_event(0x1B, 0, 0, 0)
        u.keybd_event(0x1B, 0, 2, 0)
    except Exception:
        pass


class DoneBar(object):
    """Janelinha flutuante com o botao Concluido enquanto o usuario clica nas portas."""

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
        self.txt.Text = u"Clique em cada porta (ela fica destacada ao passar o mouse). Portas feitas: {}.\nAo terminar, clique em Conclu\u00eddo.".format(n)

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


def _run_one(doc, door, prm, view, results):
    try:
        r = process(doc, door, prm, view)
    except Exception as ex:
        r = {"ok": False, "nome": bp.el_name(door), "msg": u"{}".format(ex)}
        print(traceback.format_exc())
    results.append(r)
    return r


def main():
    doc = revit.doc
    uidoc = revit.uidoc
    view = uidoc.ActiveView
    dlg = PortaWindow()
    dlg.ShowDialog()
    prm = dlg.params
    if prm is None:
        return

    flt = DoorFilter()
    doors = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    doors = [d for d in doors if flt.AllowElement(d)]
    results = []
    if doors:
        for d in doors:
            _run_one(doc, d, prm, view, results)
    else:
        prompt = u"Porta Acess\u00edvel: clique na porta que vai virar acess\u00edvel (Conclu\u00eddo para terminar)"
        hwnd = __revit__.MainWindowHandle.ToInt64()
        bar = DoneBar(hwnd)
        done = set()
        try:
            bar.show()
            while not bar.finished:
                try:
                    ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, flt, prompt)
                except OperationCanceledException:
                    break
                if bar.finished:
                    break
                door = doc.GetElement(ref.ElementId)
                bar.hide()
                r = _run_one(doc, door, prm, view, results)
                if r.get("ok"):
                    done.add(bp.idval(door.Id))
                bar.set_count(len(done))
                bar.unhide()
        finally:
            bar.close()
    if not results:
        return

    lines = []
    created = []
    for r in results:
        if not r.get("ok"):
            lines.append(u"{}: n\u00e3o alterada ({}).".format(r.get("nome"), r.get("msg")))
            continue
        t = u"{}: ".format(r["nome"])
        if r.get("familia"):
            t += u"agora \u00e9 \"{}\" com {}".format(r["familia"], u", ".join(r["itens"]))
        else:
            t += u"nenhum acess\u00f3rio"
        if r["removidos"]:
            t += u" ({} pe\u00e7a(s) solta(s) da vers\u00e3o anterior apagada(s))".format(r["removidos"])
        lines.append(t + u".")
        for s in r["ajustes"]:
            lines.append(u"   Adequado: " + s)
        for s in r["erros"]:
            lines.append(u"   ERRO: " + s)
        for s in r["pendentes"]:
            lines.append(u"   CONTINUA FORA DA NORMA: " + s)
        for s in r["avisos"]:
            lines.append(u"   Aten\u00e7\u00e3o: " + s)
        created += r.get("criadas") or []
    if created:
        lines.append(u"")
        lines.append(u"Fam\u00edlias criadas: " + u", ".join(created))
    lines.append(u"")
    lines.append(u"Confira em todas: ma\u00e7aneta tipo alavanca entre 0,80 e 1,10 m (4.6.6.1) e o texto das placas (relevo + Braille).")
    lines.append(u"Os acess\u00f3rios fazem parte da fam\u00edlia: acompanham a porta ao mover, espelhar ou copiar. Portas iguais reaproveitam a mesma fam\u00edlia.")
    lines.append(u"Para desfazer: Ctrl+Z (um passo por porta).")
    forms.alert(u"\n".join(lines), title=TITLE)


main()
