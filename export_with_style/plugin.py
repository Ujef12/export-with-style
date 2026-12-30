# -*- coding: utf-8 -*-
"""Main QGIS plugin class integrating directly into QGIS's native Save-As dialogs."""

from __future__ import annotations

import os
import time
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsMapLayer,
    QgsMessageLog,
    QgsProject,
    QgsRasterLayer,
    QgsTask,
    QgsVectorLayer,
)
from qgis.gui import QgsRasterLayerSaveAsDialog, QgsVectorLayerSaveAsDialog
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QObject, QTimer
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QDialog, QMessageBox

from .dialogs import (
    BatchStyledExportDialog,
    SettingsStore,
    StylePanelController,
    StyledRasterSaveAsDialog,
    StyledVectorSaveAsDialog,
    attach_style_controls_to_dialog,
)
from .exporter_core import (
    DB_RASTER_DRIVERS,
    StyleExportConfig,
    apply_style_to_raster_output,
    apply_style_to_vector_output,
    compute_style_categories,
    export_raster_with_style,
    export_vector_with_style,
    resolve_output_file_path,
)

LOG_TAG = "Export with Style"
_TARGET_CLASSES = {"QgsVectorLayerSaveAsDialog", "QgsRasterLayerSaveAsDialog"}


@dataclass
class _PendingStyleJob:
    """Queued post-export style application for a native QGIS C++ Save-As operation."""

    source_layer_id: str
    is_raster: bool
    output_path: str
    driver_name: str
    layer_name: str
    selected_attributes: Optional[List[int]]
    rendered_mode: bool
    style_cfg: StyleExportConfig
    existing_layer_ids: Set[str] = field(default_factory=set)
    pre_mtime: Optional[float] = None
    created_at: float = field(default_factory=time.monotonic)
    seen_task: bool = False
    task_failed: bool = False


class NativeSaveAsDialogInterceptor(QObject):
    """Injects style/label controls directly into QGIS's native Save-As dialogs."""

    def __init__(self, plugin: "ExportWithStylePlugin"):
        super().__init__()
        self._plugin = plugin
        self._enabled = SettingsStore.default_override_enabled()
        self._controllers: Dict[int, StylePanelController] = {}
        self._pending_jobs: List[_PendingStyleJob] = []
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(150)
        self._poll_timer.timeout.connect(self._process_pending_jobs)

        tm = QgsApplication.taskManager()
        if tm is not None:
            tm.taskAdded.connect(self._on_task_added)
            tm.statusChanged.connect(self._on_task_status_changed)
            tm.allTasksFinished.connect(self._process_pending_jobs)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def cleanup(self) -> None:
        self._poll_timer.stop()
        self._pending_jobs.clear()
        self._controllers.clear()
        tm = QgsApplication.taskManager()
        if tm is not None:
            for sig, slot in (
                (tm.taskAdded, self._on_task_added),
                (tm.statusChanged, self._on_task_status_changed),
                (tm.allTasksFinished, self._process_pending_jobs),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError) as exc:
                    QgsMessageLog.logMessage(
                        f"Signal disconnect skipped during cleanup: {exc}",
                        LOG_TAG,
                        Qgis.MessageLevel.Info,
                    )

    def _on_task_added(self, _task_id: int) -> None:
        for job in self._pending_jobs:
            job.seen_task = True

    def _on_task_status_changed(self, _task_id: int, status: int) -> None:
        if status == QgsTask.TaskStatus.Terminated:
            for job in self._pending_jobs:
                job.task_failed = True

    def eventFilter(self, obj, event) -> bool:
        if (
            not self._enabled
            or event.type() != QEvent.Type.Show
            or not isinstance(obj, QDialog)
            or obj.property("_ews_injected")
        ):
            return False

        meta = obj.metaObject()
        cname = meta.className() if meta is not None else ""
        if cname not in _TARGET_CLASSES:
            return False

        try:
            if cname == "QgsVectorLayerSaveAsDialog":
                typed_dlg = (
                    obj
                    if isinstance(obj, QgsVectorLayerSaveAsDialog)
                    else sip.cast(obj, QgsVectorLayerSaveAsDialog)
                )
                if typed_dlg is not None:
                    self._inject_into_native_dialog(typed_dlg, is_raster=False)
            else:
                typed_dlg = (
                    obj
                    if isinstance(obj, QgsRasterLayerSaveAsDialog)
                    else sip.cast(obj, QgsRasterLayerSaveAsDialog)
                )
                if typed_dlg is not None:
                    self._inject_into_native_dialog(typed_dlg, is_raster=True)
        except Exception as exc:
            QgsMessageLog.logMessage(
                f"Failed to attach Export with Style controls: {exc}",
                LOG_TAG,
                Qgis.MessageLevel.Warning,
            )
        return False

    def _resolve_source_layer(
        self, dialog: QDialog, is_raster: bool
    ) -> Optional[QgsMapLayer]:
        target_cls = QgsRasterLayer if is_raster else QgsVectorLayer
        desired_name = (
            dialog.outputLayerName() if is_raster else dialog.layerName()
        )
        iface = self._plugin.iface
        tv = iface.layerTreeView() if hasattr(iface, "layerTreeView") else None

        candidates: List[QgsMapLayer] = []
        if tv is not None:
            cur = tv.currentLayer()
            if isinstance(cur, target_cls):
                candidates.append(cur)
            for lyr in tv.selectedLayers():
                if isinstance(lyr, target_cls) and lyr not in candidates:
                    candidates.append(lyr)

        active = iface.activeLayer()
        if isinstance(active, target_cls) and active not in candidates:
            candidates.append(active)

        if desired_name:
            for lyr in candidates:
                if lyr.name() == desired_name:
                    return lyr
            for lyr in QgsProject.instance().mapLayersByName(desired_name):
                if isinstance(lyr, target_cls):
                    return lyr

        return candidates[0] if candidates else None

    def _inject_into_native_dialog(
        self, dialog: QDialog, is_raster: Optional[bool] = None
    ) -> None:
        if is_raster is None:
            is_raster = isinstance(dialog, QgsRasterLayerSaveAsDialog)
        source_layer = self._resolve_source_layer(dialog, is_raster=is_raster)
        source_layer_id = source_layer.id() if source_layer is not None else ""
        ctrl = attach_style_controls_to_dialog(dialog, source_layer, is_raster=is_raster)

        key = id(dialog)
        self._controllers[key] = ctrl
        self_ref = weakref.ref(self)

        def _on_destroyed(_obj=None, k=key):
            inst = self_ref()
            if inst is not None and not sip.isdeleted(inst):
                inst._controllers.pop(k, None)

        dialog.destroyed.connect(_on_destroyed)

        if not dialog.property("_ews_python_handled"):
            dialog.accepted.connect(
                lambda d=dialog, c=ctrl, lid=source_layer_id, r=is_raster: self._on_native_accepted(
                    d, c, lid, r
                )
            )

    def _on_native_accepted(
        self,
        dialog: QDialog,
        ctrl: StylePanelController,
        source_layer_id: str,
        is_raster: bool,
    ) -> None:
        if sip.isdeleted(dialog) or sip.isdeleted(ctrl):
            return

        style_cfg = ctrl.to_style_config()
        source_layer = (
            QgsProject.instance().mapLayer(source_layer_id)
            if source_layer_id
            else None
        )
        if source_layer is None or not source_layer.isValid():
            return

        if is_raster:
            rendered = (
                dialog.mode() == QgsRasterLayerSaveAsDialog.Mode.RenderedImageMode
            )
            if rendered or not style_cfg.retain_symbology:
                return
            out_path = dialog.outputFileName().strip()
            drv = dialog.outputFormat()
            lname = dialog.outputLayerName()
            sel_attrs = None
        else:
            if not style_cfg.retain_symbology and not style_cfg.retain_labels:
                return
            out_path = dialog.fileName().strip()
            drv = dialog.format()
            lname = dialog.layerName()
            sel_attrs = dialog.selectedAttributes()
            rendered = False

        if not out_path:
            return

        pre_resolved = resolve_output_file_path(out_path, drv, is_raster=is_raster)
        pre_mtime = (
            os.path.getmtime(pre_resolved)
            if os.path.exists(pre_resolved)
            else None
        )

        tm = QgsApplication.taskManager()
        job = _PendingStyleJob(
            source_layer_id=source_layer_id,
            is_raster=is_raster,
            output_path=out_path,
            driver_name=drv,
            layer_name=lname,
            selected_attributes=sel_attrs,
            rendered_mode=rendered,
            style_cfg=style_cfg,
            existing_layer_ids=set(QgsProject.instance().mapLayers().keys()),
            pre_mtime=pre_mtime,
            seen_task=(tm.countActiveTasks() > 0) if tm is not None else False,
        )
        self._pending_jobs.append(job)
        if not self._poll_timer.isActive():
            self._poll_timer.start()

    def _process_pending_jobs(self) -> None:
        if not self._pending_jobs:
            self._poll_timer.stop()
            return

        tm = QgsApplication.taskManager()
        active_tasks = tm.countActiveTasks() if tm is not None else 0
        if active_tasks > 0:
            for job in self._pending_jobs:
                job.seen_task = True
            return

        now = time.monotonic()
        remaining: List[_PendingStyleJob] = []

        for job in self._pending_jobs:
            if job.task_failed:
                continue

            resolved_path = resolve_output_file_path(
                job.output_path, job.driver_name, is_raster=job.is_raster
            )
            elapsed = now - job.created_at
            file_ready = os.path.exists(resolved_path)

            if not job.seen_task and not file_ready and elapsed < 2.0:
                remaining.append(job)
                continue
            if not job.seen_task and elapsed < 0.35:
                remaining.append(job)
                continue
            if not file_ready and elapsed < 15.0:
                remaining.append(job)
                continue

            if file_ready:
                if job.pre_mtime is not None and not job.seen_task:
                    # Ensure file was actually rewritten if a pre-existing file was overwritten
                    if os.path.getmtime(resolved_path) <= job.pre_mtime and elapsed < 1.5:
                        remaining.append(job)
                        continue
                self._finalize_job(job, resolved_path)

        self._pending_jobs = remaining
        if not self._pending_jobs:
            self._poll_timer.stop()

    def _finalize_job(self, job: _PendingStyleJob, resolved_path: str) -> None:
        try:
            source_layer = QgsProject.instance().mapLayer(job.source_layer_id)
            if source_layer is None or not source_layer.isValid():
                return

            if job.is_raster and isinstance(source_layer, QgsRasterLayer):
                res = apply_style_to_raster_output(
                    source_layer,
                    resolved_path,
                    job.driver_name,
                    job.style_cfg,
                    layer_name=job.layer_name,
                    rendered_mode=job.rendered_mode,
                )
            elif not job.is_raster and isinstance(source_layer, QgsVectorLayer):
                res = apply_style_to_vector_output(
                    source_layer,
                    resolved_path,
                    job.driver_name,
                    job.style_cfg,
                    layer_name=job.layer_name,
                    selected_attributes=job.selected_attributes,
                )
            else:
                return

            self._sync_newly_added_canvas_layers(
                job, source_layer, res.output_path, res.qml_path
            )
            self._plugin._notify_result(res)
        except Exception as exc:
            QgsMessageLog.logMessage(
                f"Post-export style application failed: {exc}",
                LOG_TAG,
                Qgis.MessageLevel.Warning,
            )
            self._plugin.iface.messageBar().pushWarning(
                LOG_TAG, f"Exported file, but style retention hit a warning: {exc}"
            )

    def _sync_newly_added_canvas_layers(
        self,
        job: _PendingStyleJob,
        source_layer: QgsMapLayer,
        output_path: str,
        qml_path: str,
    ) -> None:
        """Apply retained style to any layer QGIS already added to the map canvas."""
        norm_out = os.path.normcase(os.path.normpath(output_path))
        categories = compute_style_categories(
            job.style_cfg.retain_symbology,
            job.style_cfg.retain_labels,
            is_raster=job.is_raster,
        )
        if categories is None:
            return

        for lyr_id, lyr in QgsProject.instance().mapLayers().items():
            if lyr_id in job.existing_layer_ids or lyr_id == source_layer.id():
                continue
            src_file = lyr.source().split("|")[0]
            if src_file.upper().startswith("GPKG:"):
                parts = src_file.split(":")
                if len(parts) >= 3:
                    src_file = ":".join(parts[1:-1])
            if os.path.normcase(os.path.normpath(src_file)) != norm_out:
                continue

            if qml_path and os.path.exists(qml_path):
                lyr.loadNamedStyle(qml_path)
            else:
                lyr.loadDefaultStyle()
            lyr.triggerRepaint()


class ExportWithStylePlugin:
    """QGIS plugin integrating style & label retention directly into native Export dialogs."""

    PLUGIN_MENU_NAME = "&Export with Style"

    def __init__(self, iface):
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)
        icon_path = os.path.join(self.plugin_dir, "icons", "icon.png")
        if not os.path.exists(icon_path):
            icon_path = os.path.join(self.plugin_dir, "icons", "icon.svg")
        self._icon = QIcon(icon_path)

        self._actions: List[QAction] = []
        self._act_export: Optional[QAction] = None
        self._act_batch: Optional[QAction] = None
        self._act_default_toggle: Optional[QAction] = None
        self._dlg_interceptor: Optional[NativeSaveAsDialogInterceptor] = None

    def icon(self) -> QIcon:
        return self._icon

    def initGui(self) -> None:
        self._act_export = QAction(
            self._icon,
            "Export Active Layer with Style...",
            self.iface.mainWindow(),
        )
        self._act_export.triggered.connect(self.export_active_layer)
        self.iface.addToolBarIcon(self._act_export)
        self.iface.addPluginToMenu(self.PLUGIN_MENU_NAME, self._act_export)
        self._actions.append(self._act_export)

        self._act_batch = QAction(
            self._icon,
            "Batch Export Layers with Style...",
            self.iface.mainWindow(),
        )
        self._act_batch.triggered.connect(lambda: self.open_batch_export(None))
        self.iface.addPluginToMenu(self.PLUGIN_MENU_NAME, self._act_batch)
        self._actions.append(self._act_batch)

        self._act_default_toggle = QAction(
            "Enable in Default QGIS Export Dialog", self.iface.mainWindow()
        )
        self._act_default_toggle.setCheckable(True)
        self._act_default_toggle.setChecked(SettingsStore.default_override_enabled())
        self._act_default_toggle.toggled.connect(self._on_toggle_default_override)
        self.iface.addPluginToMenu(self.PLUGIN_MENU_NAME, self._act_default_toggle)
        self._actions.append(self._act_default_toggle)

        self.iface.currentLayerChanged.connect(self._sync_action_states)
        self._sync_action_states(self.iface.activeLayer())

        if SettingsStore.default_override_enabled():
            self._install_global_dialog_hook()

    def unload(self) -> None:
        self._uninstall_global_dialog_hook()
        try:
            self.iface.currentLayerChanged.disconnect(self._sync_action_states)
        except (RuntimeError, TypeError) as exc:
            QgsMessageLog.logMessage(
                f"currentLayerChanged disconnect skipped on unload: {exc}",
                LOG_TAG,
                Qgis.MessageLevel.Info,
            )

        for act in self._actions:
            self.iface.removeToolBarIcon(act)
            self.iface.removePluginMenu(self.PLUGIN_MENU_NAME, act)
        self._actions.clear()

    def _on_toggle_default_override(self, enabled: bool) -> None:
        SettingsStore.set_default_override_enabled(enabled)
        if enabled:
            self._install_global_dialog_hook()
            if self._dlg_interceptor is not None:
                self._dlg_interceptor.set_enabled(True)
            self.iface.messageBar().pushInfo(
                LOG_TAG,
                "Style & label options are now enabled in QGIS's default Export dialog.",
            )
        else:
            self._uninstall_global_dialog_hook()
            self.iface.messageBar().pushInfo(
                LOG_TAG,
                "Disabled automatic injection in QGIS's default Export dialog.",
            )

    def _install_global_dialog_hook(self) -> None:
        if self._dlg_interceptor is not None:
            return
        app = QgsApplication.instance()
        if app is not None:
            self._dlg_interceptor = NativeSaveAsDialogInterceptor(self)
            app.installEventFilter(self._dlg_interceptor)

    def _uninstall_global_dialog_hook(self) -> None:
        if self._dlg_interceptor is None:
            return
        app = QgsApplication.instance()
        if app is not None:
            app.removeEventFilter(self._dlg_interceptor)
        self._dlg_interceptor.cleanup()
        self._dlg_interceptor.deleteLater()
        self._dlg_interceptor = None

    def _sync_action_states(self, layer: Optional[QgsMapLayer]) -> None:
        is_exportable = isinstance(layer, (QgsVectorLayer, QgsRasterLayer))
        if self._act_export is not None:
            self._act_export.setEnabled(is_exportable)

    def export_active_layer(self) -> None:
        layer = self.iface.activeLayer()
        if not isinstance(layer, (QgsVectorLayer, QgsRasterLayer)):
            QMessageBox.information(
                self.iface.mainWindow(),
                LOG_TAG,
                "Please select a Vector or Raster layer to export.",
            )
            return
        self.export_layer(layer, selected_only=False)

    def export_layer(self, layer: QgsMapLayer, selected_only: bool = False) -> None:
        if isinstance(layer, QgsVectorLayer):
            self._export_vector_ui(layer, selected_only=selected_only)
        elif isinstance(layer, QgsRasterLayer):
            self._export_raster_ui(layer)

    def _export_vector_ui(
        self, layer: QgsVectorLayer, selected_only: bool = False
    ) -> None:
        canvas = self.iface.mapCanvas() if hasattr(self.iface, "mapCanvas") else None
        dlg = StyledVectorSaveAsDialog(
            layer,
            selected_only=selected_only,
            map_canvas=canvas,
            parent=self.iface.mainWindow(),
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        req = dlg.to_export_request()
        cfg = dlg.to_style_config()
        if not req.output_path.strip():
            self.iface.messageBar().pushWarning(
                LOG_TAG, "No output file path was specified."
            )
            return

        res = export_vector_with_style(
            layer, req, cfg, QgsProject.instance().transformContext()
        )
        if not res.success:
            self.iface.messageBar().pushCritical(
                LOG_TAG, f"Export failed: {res.error_message}"
            )
            return

        if dlg.addToCanvas():
            uri = (
                f"{res.output_path}|layername={res.output_layer_name}"
                if res.output_layer_name
                else res.output_path
            )
            display_name = res.output_layer_name or Path(res.output_path).stem
            out_vl = QgsVectorLayer(uri, display_name, "ogr")
            if out_vl.isValid():
                QgsProject.instance().addMapLayer(out_vl)

        self._notify_result(res)

    def _export_raster_ui(self, layer: QgsRasterLayer) -> None:
        canvas = self.iface.mapCanvas() if hasattr(self.iface, "mapCanvas") else None
        extent = canvas.extent() if canvas else layer.extent()
        crs = canvas.mapSettings().destinationCrs() if canvas else layer.crs()
        dlg = StyledRasterSaveAsDialog(
            layer,
            current_extent=extent,
            current_crs=crs,
            parent=self.iface.mainWindow(),
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        req = dlg.to_export_request()
        cfg = dlg.to_style_config()
        if not req.output_path.strip():
            self.iface.messageBar().pushWarning(
                LOG_TAG, "No output file path was specified."
            )
            return

        res = export_raster_with_style(
            layer, req, cfg, QgsProject.instance().transformContext()
        )
        if not res.success:
            self.iface.messageBar().pushCritical(
                LOG_TAG, f"Export failed: {res.error_message}"
            )
            return

        if dlg.addToCanvas():
            if req.driver_name in DB_RASTER_DRIVERS and res.output_layer_name:
                uri = f"GPKG:{res.output_path}:{res.output_layer_name}"
                name = res.output_layer_name
            else:
                uri = res.output_path
                name = Path(res.output_path).stem
            out_rl = QgsRasterLayer(uri, name)
            if out_rl.isValid():
                QgsProject.instance().addMapLayer(out_rl)

        self._notify_result(res)

    def open_batch_export(
        self, layers: Optional[List[QgsMapLayer]] = None
    ) -> None:
        dlg = BatchStyledExportDialog(
            layers=layers, parent=self.iface.mainWindow()
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        count, errors = dlg.run_batch()
        if errors:
            self.iface.messageBar().pushWarning(
                LOG_TAG,
                f"Exported {count} layer(s) with {len(errors)} error(s): {'; '.join(errors)}",
            )
        else:
            self.iface.messageBar().pushSuccess(
                LOG_TAG,
                f"Successfully exported {count} layer(s) with symbology & labels retained.",
            )

    def _notify_result(self, res) -> None:
        details = []
        if res.style_embedded:
            details.append("embedded in database")
        if res.qml_path:
            details.append(f"QML: {os.path.basename(res.qml_path)}")
        if res.sld_path:
            details.append(f"SLD: {os.path.basename(res.sld_path)}")
        style_info = f" ({', '.join(details)})" if details else ""
        self.iface.messageBar().pushSuccess(
            LOG_TAG,
            f"Exported '{res.output_path}'{style_info}",
        )
        for w in res.warnings:
            self.iface.messageBar().pushWarning(LOG_TAG, w)
