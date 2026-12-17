from . import exporter
from . import gizmos
from . import live
from . import operators
from . import ui

modules = (live, operators, exporter, gizmos, ui)


def register():
    for module in modules:
        module.register()


def unregister():
    for module in reversed(modules):
        module.unregister()
