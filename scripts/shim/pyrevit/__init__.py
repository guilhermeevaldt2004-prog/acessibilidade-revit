# -*- coding: utf-8 -*-
"""Substituto minimo do pyRevit, usado quando o plugin roda pelo add-in
Acessibilidade (sem o pyRevit instalado). Cobre apenas o que os scripts usam:
revit.doc / revit.uidoc, DB, UI, forms (alert, WPFWindow, ProgressBar) e
script (get_config / save_config)."""
import clr
clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")
from Autodesk.Revit import DB, UI

import __builtin__


class _Revit(object):
    @property
    def uiapp(self):
        return __builtin__.__revit__

    @property
    def uidoc(self):
        return self.uiapp.ActiveUIDocument

    @property
    def doc(self):
        uidoc = self.uidoc
        return uidoc.Document if uidoc is not None else None

    @property
    def active_view(self):
        uidoc = self.uidoc
        return uidoc.ActiveView if uidoc is not None else None


revit = _Revit()

from pyrevit import forms, script  # noqa: E402
