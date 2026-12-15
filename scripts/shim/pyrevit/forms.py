# -*- coding: utf-8 -*-
"""Janelas e mensagens no lugar de pyrevit.forms."""
import sys

import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")
clr.AddReference("System.Xml")

import System
from System import Action, IntPtr
from System.IO import StringReader
from System.Xml import XmlReader
from System.Windows import (Window, Thickness, SizeToContent, WindowStyle,
                            WindowStartupLocation, ResizeMode, LogicalTreeHelper,
                            DependencyObject, FrameworkElement)
from System.Windows.Controls import StackPanel, TextBlock
from System.Windows.Controls import ProgressBar as _WpfProgressBar
from System.Windows.Input import Key
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Markup import XamlReader
from System.Windows.Threading import DispatcherPriority

from Autodesk.Revit import UI

import __builtin__

try:
    import wpf
except Exception:
    try:
        clr.AddReference("IronPython.Wpf")
        import wpf
    except Exception:
        wpf = None

DEFAULT_TITLE = u"Acessibilidade"


def _revit_hwnd():
    try:
        return __builtin__.__revit__.MainWindowHandle
    except Exception:
        return IntPtr.Zero


def _set_owner(window):
    try:
        hwnd = _revit_hwnd()
        if hwnd != IntPtr.Zero:
            WindowInteropHelper(window).Owner = hwnd
    except Exception:
        pass


_COPY_PROPS = ("Title", "Width", "Height", "MinWidth", "MinHeight", "MaxWidth",
               "MaxHeight", "SizeToContent", "ResizeMode", "WindowStyle",
               "WindowStartupLocation", "ShowInTaskbar", "Topmost", "Background",
               "Foreground", "FontFamily", "FontSize", "Padding", "Left", "Top",
               "AllowsTransparency", "Opacity")


def _load_without_wpf_module(window, xaml_text):
    """Alternativa ao wpf.LoadComponent: carrega o XAML numa janela
    temporaria, passa o conteudo e as propriedades para `window` e cria um
    atributo para cada elemento com x:Name."""
    tmp = XamlReader.Load(XmlReader.Create(StringReader(xaml_text)))
    for name in _COPY_PROPS:
        try:
            dp_field = getattr(Window, name + "Property", None)
            if dp_field is not None and tmp.ReadLocalValue(dp_field) == System.Windows.DependencyProperty.UnsetValue:
                continue
            setattr(window, name, getattr(tmp, name))
        except Exception:
            pass
    try:
        for key in list(tmp.Resources.Keys):
            window.Resources[key] = tmp.Resources[key]
        for d in list(tmp.Resources.MergedDictionaries):
            window.Resources.MergedDictionaries.Add(d)
    except Exception:
        pass
    content = tmp.Content
    tmp.Content = None
    window.Content = content

    def walk(node):
        if isinstance(node, FrameworkElement) and node.Name:
            try:
                setattr(window, node.Name, node)
            except Exception:
                pass
        if isinstance(node, DependencyObject):
            for child in LogicalTreeHelper.GetChildren(node):
                walk(child)

    walk(content)


class WPFWindow(Window):
    """Janela WPF carregada de um arquivo XAML, com dono = janela do Revit
    e ESC fechando a janela (mesmo comportamento do pyRevit)."""

    def __init__(self, xaml_source, literal_string=False, handle_esc=True, set_owner=True):
        if literal_string:
            xaml_text = xaml_source
        else:
            with open(xaml_source, "rb") as fh:
                xaml_text = fh.read().decode("utf-8-sig")
        loaded = False
        if wpf is not None:
            try:
                wpf.LoadComponent(self, StringReader(xaml_text))
                loaded = True
            except Exception:
                loaded = False
        if not loaded:
            _load_without_wpf_module(self, xaml_text)
        if set_owner:
            _set_owner(self)
        if handle_esc:
            self.PreviewKeyDown += self._handle_esc

    def _handle_esc(self, sender, args):
        if args.Key == Key.Escape:
            self.Close()

    def show(self, modal=False):
        if modal:
            return self.ShowDialog()
        self.Show()

    def show_dialog(self):
        return self.ShowDialog()


def alert(msg, title=None, sub_msg=None, expanded=None, footer="",
          ok=True, cancel=False, yes=False, no=False, retry=False,
          warn_icon=True, options=None, exitscript=False):
    """Mensagem com TaskDialog do Revit. Retorna True para OK/Sim/Repetir
    (ou o texto da opcao escolhida, quando `options` e usado)."""
    td = UI.TaskDialog(title or DEFAULT_TITLE)
    td.TitleAutoPrefix = False
    td.MainInstruction = msg
    if sub_msg:
        td.MainContent = sub_msg
    if expanded:
        td.ExpandedContent = expanded
    if footer:
        td.FooterText = footer
    if warn_icon:
        td.MainIcon = UI.TaskDialogIcon.TaskDialogIconWarning

    links = [UI.TaskDialogCommandLinkId.CommandLink1, UI.TaskDialogCommandLinkId.CommandLink2,
             UI.TaskDialogCommandLinkId.CommandLink3, UI.TaskDialogCommandLinkId.CommandLink4]
    results = [UI.TaskDialogResult.CommandLink1, UI.TaskDialogResult.CommandLink2,
               UI.TaskDialogResult.CommandLink3, UI.TaskDialogResult.CommandLink4]
    if options:
        for link, text in zip(links, options):
            td.AddCommandLink(link, text)
        ok = False

    buttons = getattr(UI.TaskDialogCommonButtons, "None")
    if yes or no:
        ok = False
    if ok:
        buttons |= UI.TaskDialogCommonButtons.Ok
    if cancel:
        buttons |= UI.TaskDialogCommonButtons.Cancel
    if yes:
        buttons |= UI.TaskDialogCommonButtons.Yes
    if no:
        buttons |= UI.TaskDialogCommonButtons.No
    if retry:
        buttons |= UI.TaskDialogCommonButtons.Retry
    td.CommonButtons = buttons

    res = td.Show()
    if options:
        for r, text in zip(results, options):
            if res == r:
                return text
        result = None
    else:
        result = res in (UI.TaskDialogResult.Ok, UI.TaskDialogResult.Yes, UI.TaskDialogResult.Retry)
    if exitscript and not result:
        sys.exit()
    return result


class ProgressBar(object):
    """Barra de progresso simples, usada com `with`:
        with ProgressBar(title="... ({value} de {max_value})") as pb:
            pb.update_progress(i, n)"""

    def __init__(self, title="{value}/{max_value}", height=None, indeterminate=False,
                 cancellable=False, step=0, **kwargs):
        self.title = title
        self.indeterminate = indeterminate
        self.cancellable = cancellable
        self.cancelled = False
        self.step = step
        self._win = None
        self._bar = None
        self._text = None
        self._last = -1

    def __enter__(self):
        w = Window()
        w.Title = DEFAULT_TITLE
        w.Width = 440
        w.SizeToContent = SizeToContent.Height
        w.ResizeMode = ResizeMode.NoResize
        w.WindowStyle = WindowStyle.ToolWindow
        w.WindowStartupLocation = WindowStartupLocation.CenterOwner
        w.ShowInTaskbar = False
        panel = StackPanel()
        panel.Margin = Thickness(14)
        self._text = TextBlock()
        self._text.Margin = Thickness(0, 0, 0, 8)
        self._bar = _WpfProgressBar()
        self._bar.Height = 16
        self._bar.Minimum = 0
        self._bar.Maximum = 1
        self._bar.IsIndeterminate = bool(self.indeterminate)
        panel.Children.Add(self._text)
        panel.Children.Add(self._bar)
        w.Content = panel
        _set_owner(w)
        if _revit_hwnd() == IntPtr.Zero:
            w.WindowStartupLocation = WindowStartupLocation.CenterScreen
        self._win = w
        self._set_text(0, 1)
        w.Show()
        self._pump()
        return self

    def __exit__(self, exc_type, exc_value, tb):
        try:
            if self._win is not None:
                self._win.Close()
        except Exception:
            pass
        self._win = None
        return False

    def _set_text(self, value, max_value):
        try:
            self._text.Text = self.title.format(value=value, max_value=max_value)
        except Exception:
            self._text.Text = u"{} / {}".format(value, max_value)

    def _pump(self):
        try:
            self._win.Dispatcher.Invoke(Action(lambda: None), DispatcherPriority.Background)
        except Exception:
            pass

    def update_progress(self, new_value, max_value=1):
        if self._win is None:
            return
        if self.step and new_value != max_value and (new_value - self._last) < self.step:
            return
        self._last = new_value
        self._bar.Maximum = max(max_value, 1)
        self._bar.Value = min(new_value, max_value)
        self._set_text(new_value, max_value)
        self._pump()

    def reset(self):
        self.update_progress(0, 1)

    @property
    def indeterminate_mode(self):
        return self._bar.IsIndeterminate if self._bar else False

    @indeterminate_mode.setter
    def indeterminate_mode(self, value):
        if self._bar:
            self._bar.IsIndeterminate = bool(value)
            self._pump()
