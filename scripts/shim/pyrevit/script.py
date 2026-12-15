# -*- coding: utf-8 -*-
"""Configuracoes de cada botao no lugar de pyrevit.script.

As opcoes ficam em %APPDATA%\\Acessibilidade\\config.json. Na primeira vez,
se o pyRevit ja tiver guardado opcoes para o botao (pyRevit_config.ini),
elas sao importadas."""
import io
import json
import os
import sys

import __builtin__

_APPDATA = os.environ.get("APPDATA") or os.path.expanduser("~")
CONFIG_DIR = os.path.join(_APPDATA, "Acessibilidade")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
PYREVIT_INI = os.path.join(_APPDATA, "pyRevit", "pyRevit_config.ini")

_data = None


def _load():
    global _data
    if _data is None:
        _data = {}
        try:
            with io.open(CONFIG_FILE, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                _data = loaded
        except Exception:
            _data = {}
    return _data


def _ini_value(text):
    text = text.strip()
    if text.lower() == "true":
        return True
    if text.lower() == "false":
        return False
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _from_pyrevit(section):
    values = {}
    try:
        with io.open(PYREVIT_INI, "r", encoding="utf-8") as fh:
            current = None
            for line in fh:
                line = line.strip()
                if line.startswith("[") and line.endswith("]"):
                    current = line[1:-1]
                    continue
                if current == section and "=" in line:
                    key, _, val = line.partition("=")
                    values[key.strip()] = _ini_value(val)
    except Exception:
        pass
    return values


class _Config(object):
    def __init__(self, values):
        object.__setattr__(self, "_values", values)

    def get_option(self, name, default_value=None):
        return self._values.get(name, default_value)

    def set_option(self, name, value):
        self._values[name] = value

    def has_option(self, name):
        return name in self._values

    def remove_option(self, name):
        self._values.pop(name, None)

    def __getattr__(self, name):
        values = object.__getattribute__(self, "_values")
        if name in values:
            return values[name]
        raise AttributeError(name)

    def __setattr__(self, name, value):
        self._values[name] = value


def _command_name():
    # Procura na pilha o script do botao (pasta "<Nome>.pushbutton"). Assim a
    # secao certa e usada mesmo quando uma janela nao modal de um botao chama
    # get_config depois que outro botao ja foi executado.
    try:
        frame = sys._getframe(1)
        while frame is not None:
            path = frame.f_globals.get("__file__") or ""
            folder = os.path.basename(os.path.dirname(path))
            if folder.lower().endswith(".pushbutton"):
                return folder[:-len(".pushbutton")]
            frame = frame.f_back
    except Exception:
        pass
    return getattr(__builtin__, "__commandname__", None) or "Acessibilidade"


def get_config(section=None):
    data = _load()
    section = section or _command_name()
    if section not in data:
        data[section] = _from_pyrevit(section + "_config")
    return _Config(data[section])


def save_config():
    data = _load()
    try:
        if not os.path.isdir(CONFIG_DIR):
            os.makedirs(CONFIG_DIR)
        text = json.dumps(data, indent=2, sort_keys=True)
        with io.open(CONFIG_FILE, "w", encoding="utf-8") as fh:
            fh.write(unicode(text))
    except Exception:
        pass
