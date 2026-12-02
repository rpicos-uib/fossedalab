"""FOSSLab is now FOSSEDAlab (December 2026). This package only keeps the old
name working for scripts written before: ``python3 -m fosslab ...`` and
``import fosslab.simenv`` give the very same modules as ``fossedalab``."""

import importlib
import importlib.abc
import importlib.util
import sys

import fossedalab


class _Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, name, path=None, target=None):
        if name.startswith("fosslab.") and name != "fosslab.__main__":
            return importlib.util.spec_from_loader(name, self)
        return None

    def create_module(self, spec):
        return importlib.import_module("fossedalab" + spec.name[len("fosslab"):])

    def exec_module(self, module):
        pass


sys.meta_path.insert(0, _Alias())
__version__ = fossedalab.__version__
