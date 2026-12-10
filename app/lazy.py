"""Load a heavy module the first time it's used, not when the file that
needs it is imported: keeps the first window quick to appear."""
from __future__ import annotations

import importlib


class LazyModule:
    def __init__(self, name: str):
        self.__dict__["_name"] = name

    def __getattr__(self, attr):
        value = getattr(importlib.import_module(self.__dict__["_name"]), attr)
        self.__dict__[attr] = value          # next time it's a plain attribute
        return value
