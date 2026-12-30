# -*- coding: utf-8 -*-
"""Export with Style QGIS plugin entry point."""


def classFactory(iface):
    """Instantiate the Export with Style plugin."""
    from .plugin import ExportWithStylePlugin
    return ExportWithStylePlugin(iface)
