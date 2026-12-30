# -*- coding: utf-8 -*-
"""Native-styled Save-As dialog extensions and settings store for Export with Style."""

from __future__ import annotations

import os
from typing import List, Optional

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsMapLayer,
    QgsProject,
    QgsRasterFileWriter,
    QgsRasterLayer,
    QgsRectangle,
    QgsSettings,
    QgsVectorFileWriter,
    QgsVectorLayer,
)
from qgis.gui import (
    QgsCollapsibleGroupBox,
    QgsRasterLayerSaveAsDialog,
    QgsVectorLayerSaveAsDialog,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from .exporter_core import (
    DB_RASTER_DRIVERS,
    DB_VECTOR_DRIVERS,
    OGR_STYLE_DRIVERS,
    RasterExportRequest,
    StyleExportConfig,
    VectorExportRequest,
    export_raster_with_style,
    export_vector_with_style,
)

SETTINGS_PREFIX = "ExportWithStyle"


class SettingsStore:
    """Persists Export with Style defaults in QgsSettings."""

    @staticmethod
    def _get_bool(key: str, default: bool) -> bool:
        val = QgsSettings().value(f"{SETTINGS_PREFIX}/{key}", default)
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            return val.strip().lower() in ("true", "1", "yes", "on")
        return bool(val)

    @staticmethod
    def _set_bool(key: str, value: bool) -> None:
        QgsSettings().setValue(f"{SETTINGS_PREFIX}/{key}", bool(value))

    @classmethod
    def default_override_enabled(cls) -> bool:
        return cls._get_bool("default_override_enabled", True)

    @classmethod
    def set_default_override_enabled(cls, enabled: bool) -> None:
        cls._set_bool("default_override_enabled", enabled)

    @classmethod
    def load_style_config(cls) -> StyleExportConfig:
        return StyleExportConfig(
            retain_symbology=cls._get_bool("retain_symbology", True),
            retain_labels=cls._get_bool("retain_labels", True),
            embed_in_db=cls._get_bool("embed_in_db", True),
            save_qml=cls._get_bool("save_qml", True),
            save_qml_with_db=cls._get_bool("save_qml_with_db", False),
            save_sld=cls._get_bool("save_sld", False),
            auto_ogr_feature_style=cls._get_bool("auto_ogr_feature_style", True),
        )

    @classmethod
    def save_style_config(cls, cfg: StyleExportConfig) -> None:
        cls._set_bool("retain_symbology", cfg.retain_symbology)
        cls._set_bool("retain_labels", cfg.retain_labels)
        cls._set_bool("embed_in_db", cfg.embed_in_db)
        cls._set_bool("save_qml", cfg.save_qml)
        cls._set_bool("save_qml_with_db", cfg.save_qml_with_db)
        cls._set_bool("save_sld", cfg.save_sld)
        cls._set_bool("auto_ogr_feature_style", cfg.auto_ogr_feature_style)


def _create_native_style_section(
    parent: QWidget,
    cfg: StyleExportConfig,
    include_labels: bool,
    labels_active: bool = False,
) -> tuple[QWidget, dict]:
    """Build a native-looking QGIS checkbox bar + collapsed Style options section."""
    container = QWidget(parent)
    container.setObjectName("mExportWithStyleSection")
    outer = QVBoxLayout(container)
    outer.setContentsMargins(8, 4, 8, 6)
    outer.setSpacing(6)

    top_row = QHBoxLayout()
    top_row.setContentsMargins(0, 0, 0, 0)
    top_row.setSpacing(14)

    chk_sym = QCheckBox("Retain Symbology && Color", container)
    chk_sym.setObjectName("mChkRetainSymbology")
    chk_sym.setChecked(cfg.retain_symbology)
    chk_sym.setToolTip(
        "Keep layer colors, symbol styles, color ramps, opacity, and blending on export."
    )
    top_row.addWidget(chk_sym)

    chk_lbl = None
    if include_labels:
        lbl_text = "Retain Labels" if labels_active else "Retain Labels (inactive)"
        chk_lbl = QCheckBox(lbl_text, container)
        chk_lbl.setObjectName("mChkRetainLabels")
        chk_lbl.setChecked(cfg.retain_labels)
        chk_lbl.setToolTip(
            "Keep label font, color, buffers, and placement settings on export."
        )
        top_row.addWidget(chk_lbl)

    top_row.addStretch(1)
    outer.addLayout(top_row)

    adv_box = QgsCollapsibleGroupBox("Style options", container)
    adv_box.setObjectName("mStyleOptionsGroupBox")
    adv_box.setCollapsed(True)
    adv_layout = QVBoxLayout(adv_box)
    adv_layout.setContentsMargins(8, 6, 8, 6)
    adv_layout.setSpacing(4)

    opt_row = QHBoxLayout()
    chk_db = QCheckBox("Embed in GeoPackage / SpatiaLite", adv_box)
    chk_db.setObjectName("mChkEmbedDb")
    chk_db.setChecked(cfg.embed_in_db)

    chk_qml = QCheckBox("Save QGIS style (.qml)", adv_box)
    chk_qml.setObjectName("mChkSaveQml")
    chk_qml.setChecked(cfg.save_qml)
    chk_qml.setToolTip(
        "Writes a standard .qml sidecar file so colors and labels load automatically in any QGIS installation."
    )

    chk_sld = QCheckBox("Also save .sld", adv_box)
    chk_sld.setObjectName("mChkSaveSld")
    chk_sld.setChecked(cfg.save_sld)

    opt_row.addWidget(chk_db)
    opt_row.addWidget(chk_qml)
    opt_row.addWidget(chk_sld)
    opt_row.addStretch(1)
    adv_layout.addLayout(opt_row)

    lbl_hint = QLabel("", adv_box)
    lbl_hint.setWordWrap(True)
    lbl_hint.setEnabled(False)
    adv_layout.addWidget(lbl_hint)

    outer.addWidget(adv_box)

    widgets = {
        "chk_sym": chk_sym,
        "chk_lbl": chk_lbl,
        "adv_box": adv_box,
        "chk_db": chk_db,
        "chk_qml": chk_qml,
        "chk_sld": chk_sld,
        "lbl_hint": lbl_hint,
    }
    return container, widgets


class StylePanelController(QWidget):
    """Manages injected style/label checkboxes inside any Save-As dialog."""

    def __init__(
        self,
        dialog: QDialog,
        source_layer: Optional[QgsMapLayer],
        is_raster: bool,
    ):
        super().__init__(dialog)
        self._dialog = dialog
        self._source_layer = source_layer
        self._is_raster = is_raster

        cfg = SettingsStore.load_style_config()
        labels_active = bool(
            not is_raster
            and isinstance(source_layer, QgsVectorLayer)
            and source_layer.labelsEnabled()
        )
        container, w = _create_native_style_section(
            dialog, cfg, include_labels=(not is_raster), labels_active=labels_active
        )
        self.container = container
        self.chk_retain_symbology: QCheckBox = w["chk_sym"]
        self.chk_retain_labels: Optional[QCheckBox] = w["chk_lbl"]
        self.grp_style_options: QgsCollapsibleGroupBox = w["adv_box"]
        self.chk_embed_db: QCheckBox = w["chk_db"]
        self.chk_save_qml: QCheckBox = w["chk_qml"]
        self.chk_save_sld: QCheckBox = w["chk_sld"]
        self.lbl_style_hint: QLabel = w["lbl_hint"]

        layout = dialog.layout()
        if layout is not None:
            idx = 1 if layout.count() >= 1 else 0
            layout.insertWidget(idx, container)

        self.chk_retain_symbology.toggled.connect(self._sync_ui_state)
        if self.chk_retain_labels is not None:
            self.chk_retain_labels.toggled.connect(self._sync_ui_state)
        self.chk_embed_db.toggled.connect(self._sync_ui_state)
        self.chk_save_qml.toggled.connect(self._sync_ui_state)

        fmt_combo = dialog.findChild(QComboBox, "mFormatComboBox")
        if fmt_combo is not None:
            fmt_combo.currentIndexChanged.connect(self._on_format_changed)

        if is_raster:
            for rb_name in ("mRawModeRadioButton", "mRenderedModeRadioButton"):
                rb = dialog.findChild(QRadioButton, rb_name)
                if rb is not None:
                    rb.toggled.connect(self._sync_ui_state)

        self._sync_ui_state()

    def _on_format_changed(self) -> None:
        self._sync_ui_state()
        if not self._is_raster and self.chk_retain_symbology.isChecked():
            fmt = self._dialog.format()
            if fmt in OGR_STYLE_DRIVERS:
                sym_cb = self._dialog.findChild(
                    QComboBox, "mSymbologyExportComboBox"
                )
                if (
                    sym_cb is not None
                    and sym_cb.currentIndex() == 0
                    and sym_cb.count() > 1
                ):
                    sym_cb.setCurrentIndex(1)

    def _sync_ui_state(self) -> None:
        if self._is_raster:
            is_rendered = (
                self._dialog.mode()
                == QgsRasterLayerSaveAsDialog.Mode.RenderedImageMode
            )
            retain = self.chk_retain_symbology.isChecked()
            style_controls_enabled = retain and not is_rendered
            self.chk_embed_db.setEnabled(style_controls_enabled)
            self.chk_save_qml.setEnabled(style_controls_enabled)
            self.chk_save_sld.setEnabled(style_controls_enabled)

            fmt = self._dialog.outputFormat()
            if is_rendered:
                self.lbl_style_hint.setText(
                    "Rendered image mode bakes RGB/RGBA colors directly into output pixels."
                )
            elif not retain:
                self.lbl_style_hint.setText(
                    "Style retention disabled — exporting raw pixel values only."
                )
            elif fmt in DB_RASTER_DRIVERS and self.chk_embed_db.isChecked():
                self.lbl_style_hint.setText(
                    f"Format '{fmt}': Pixel values and color ramp are saved inside GeoPackage (layer_styles)."
                )
            else:
                self.lbl_style_hint.setText(
                    f"Format '{fmt}': Raw pixels + standard .qml sidecar preserve color ramp and class labels."
                )
            return

        any_style = self.chk_retain_symbology.isChecked() or (
            self.chk_retain_labels is not None
            and self.chk_retain_labels.isChecked()
        )
        self.chk_embed_db.setEnabled(any_style)
        self.chk_save_qml.setEnabled(any_style)
        self.chk_save_sld.setEnabled(any_style)

        fmt = self._dialog.format()
        if not any_style:
            self.lbl_style_hint.setText(
                "Style retention disabled — exporting raw geometry and attributes only."
            )
        elif fmt in DB_VECTOR_DRIVERS and self.chk_embed_db.isChecked():
            self.lbl_style_hint.setText(
                f"Format '{fmt}': Symbology and labels are saved inside the database (layer_styles)."
            )
        elif fmt in OGR_STYLE_DRIVERS:
            self.lbl_style_hint.setText(
                f"Format '{fmt}': OGR feature styles + .qml sidecar preserve colors and labels."
            )
        else:
            self.lbl_style_hint.setText(
                f"Format '{fmt}': Standard .qml sidecar preserves colors and labels in any QGIS."
            )

    def to_style_config(self) -> StyleExportConfig:
        prev = SettingsStore.load_style_config()
        retain_labels = (
            self.chk_retain_labels.isChecked()
            if self.chk_retain_labels is not None
            else prev.retain_labels
        )
        cfg = StyleExportConfig(
            retain_symbology=self.chk_retain_symbology.isChecked(),
            retain_labels=retain_labels,
            embed_in_db=self.chk_embed_db.isChecked(),
            save_qml=self.chk_save_qml.isChecked(),
            save_qml_with_db=False,
            save_sld=self.chk_save_sld.isChecked(),
            auto_ogr_feature_style=prev.auto_ogr_feature_style,
        )
        SettingsStore.save_style_config(cfg)
        return cfg


def attach_style_controls_to_dialog(
    dialog: QDialog,
    source_layer: Optional[QgsMapLayer],
    is_raster: bool,
) -> StylePanelController:
    """Attach native style/label checkboxes to an existing QGIS Save-As dialog."""
    ctrl = StylePanelController(dialog, source_layer, is_raster=is_raster)
    dialog.setProperty("_ews_injected", True)
    return ctrl


class StyledVectorSaveAsDialog(QgsVectorLayerSaveAsDialog):
    """Native QGIS Vector Save-As panel with inline Symbology & Labels checkboxes."""

    def __init__(
        self,
        layer: QgsVectorLayer,
        selected_only: bool = False,
        map_canvas=None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(layer, QgsVectorLayerSaveAsDialog.Option.AllOptions, parent)
        self._source_layer = layer
        self.setProperty("_ews_python_handled", True)
        if map_canvas is not None:
            self.setMapCanvas(map_canvas)
        if selected_only:
            self.setOnlySelected(True)

        self._ctrl = attach_style_controls_to_dialog(self, layer, is_raster=False)
        self.chk_retain_symbology = self._ctrl.chk_retain_symbology
        self.chk_retain_labels = self._ctrl.chk_retain_labels
        self.grp_style_options = self._ctrl.grp_style_options
        self.chk_embed_db = self._ctrl.chk_embed_db
        self.chk_save_qml = self._ctrl.chk_save_qml
        self.chk_save_sld = self._ctrl.chk_save_sld
        self.lbl_style_hint = self._ctrl.lbl_style_hint

    def to_style_config(self) -> StyleExportConfig:
        return self._ctrl.to_style_config()

    def to_export_request(self) -> VectorExportRequest:
        return VectorExportRequest(
            output_path=self.fileName(),
            driver_name=self.format(),
            layer_name=self.layerName(),
            crs=self.crs(),
            encoding=self.encoding(),
            selected_attributes=self.selectedAttributes(),
            attributes_export_names=self.attributesExportNames(),
            attributes_as_displayed=self.attributesAsDisplayedValues(),
            only_selected=self.onlySelected(),
            filter_extent=self.filterExtent() if self.hasFilterExtent() else None,
            force_multi=self.forceMulti(),
            include_z=self.includeZ(),
            override_geometry_type=(
                None if self.automaticGeometryType() else self.geometryType()
            ),
            datasource_options=self.datasourceOptions(),
            layer_options=self.layerOptions(),
            persist_metadata=self.persistMetadata(),
            action_on_existing_file=self.creationActionOnExistingFile(),
            symbology_export=self.symbologyExport(),
            symbology_scale=self.scale(),
        )


class StyledRasterSaveAsDialog(QgsRasterLayerSaveAsDialog):
    """Native QGIS Raster Save-As panel with inline Symbology & Color checkbox."""

    def __init__(
        self,
        layer: QgsRasterLayer,
        current_extent: Optional[QgsRectangle] = None,
        current_crs: Optional[QgsCoordinateReferenceSystem] = None,
        parent: Optional[QWidget] = None,
    ):
        extent = (
            current_extent
            if (current_extent and not current_extent.isEmpty())
            else layer.extent()
        )
        crs = current_crs if (current_crs and current_crs.isValid()) else layer.crs()
        super().__init__(
            layer, layer.dataProvider(), extent, layer.crs(), crs, parent
        )
        self._source_layer = layer
        self.setProperty("_ews_python_handled", True)

        self._ctrl = attach_style_controls_to_dialog(self, layer, is_raster=True)
        self.chk_retain_symbology = self._ctrl.chk_retain_symbology
        self.grp_style_options = self._ctrl.grp_style_options
        self.chk_embed_db = self._ctrl.chk_embed_db
        self.chk_save_qml = self._ctrl.chk_save_qml
        self.chk_save_sld = self._ctrl.chk_save_sld
        self.lbl_style_hint = self._ctrl.lbl_style_hint

    def to_style_config(self) -> StyleExportConfig:
        return self._ctrl.to_style_config()

    def to_export_request(self) -> RasterExportRequest:
        return RasterExportRequest(
            output_path=self.outputFileName(),
            driver_name=self.outputFormat(),
            layer_name=self.outputLayerName(),
            rendered_mode=(
                self.mode() == QgsRasterLayerSaveAsDialog.Mode.RenderedImageMode
            ),
            crs=self.outputCrs(),
            extent=self.outputRectangle(),
            n_cols=self.nColumns(),
            n_rows=self.nRows(),
            create_options=self.createOptions(),
            tile_mode=self.tileMode(),
            max_tile_width=self.maximumTileSizeX(),
            max_tile_height=self.maximumTileSizeY(),
            nodata_ranges=self.noData(),
            build_pyramids=self.buildPyramidsFlag(),
            pyramids_list=self.pyramidsList(),
            pyramids_format=self.pyramidsFormat(),
            pyramids_resampling=self.pyramidsResamplingMethod(),
            pyramids_config_options=self.pyramidsConfigOptions(),
        )


class BatchStyledExportDialog(QDialog):
    """Batch export multiple vector and raster layers retaining symbology & labels."""

    def __init__(
        self,
        layers: Optional[List[QgsMapLayer]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Batch Export with Style — Vector & Raster")
        self.resize(580, 480)
        self._layers = layers or [
            lyr
            for lyr in QgsProject.instance().mapLayers().values()
            if isinstance(lyr, (QgsVectorLayer, QgsRasterLayer))
        ]
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        root.addWidget(QLabel("Select layers to export with symbology & labels:"))
        self.list_layers = QListWidget(self)
        self.list_layers.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        for lyr in self._layers:
            kind = "Vector" if isinstance(lyr, QgsVectorLayer) else "Raster"
            item = QListWidgetItem(f"[{kind}] {lyr.name()}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, lyr.id())
            self.list_layers.addItem(item)
        root.addWidget(self.list_layers)

        form = QFormLayout()
        self.rb_single_gpkg = QRadioButton(
            "Single GeoPackage (.gpkg) with embedded styles for all layers", self
        )
        self.rb_folder = QRadioButton("Output folder (separate files + styles)", self)
        self.rb_single_gpkg.setChecked(True)
        root.addWidget(self.rb_single_gpkg)
        root.addWidget(self.rb_folder)

        path_row = QHBoxLayout()
        self.txt_dest = QLineEdit(self)
        self.txt_dest.setPlaceholderText("Choose destination .gpkg file or folder...")
        btn_browse = QPushButton("Browse...", self)
        btn_browse.clicked.connect(self._browse)
        path_row.addWidget(self.txt_dest)
        path_row.addWidget(btn_browse)
        form.addRow("Destination:", path_row)

        self.cmb_vec_fmt = QComboBox(self)
        for drv in QgsVectorFileWriter.ogrDriverList():
            self.cmb_vec_fmt.addItem(f"{drv.longName} ({drv.driverName})", drv.driverName)
        idx_shp = self.cmb_vec_fmt.findData("ESRI Shapefile")
        if idx_shp >= 0:
            self.cmb_vec_fmt.setCurrentIndex(idx_shp)
        form.addRow("Vector format (folder mode):", self.cmb_vec_fmt)

        self.cmb_ras_fmt = QComboBox(self)
        for fmt in QgsRasterFileWriter.supportedFiltersAndFormats():
            self.cmb_ras_fmt.addItem(fmt.driverName, fmt.driverName)
        idx_tif = self.cmb_ras_fmt.findData("GTiff")
        if idx_tif >= 0:
            self.cmb_ras_fmt.setCurrentIndex(idx_tif)
        form.addRow("Raster format (folder mode):", self.cmb_ras_fmt)

        self.chk_rendered_raster = QCheckBox(
            "Bake Rendered RGB colors for rasters (instead of Raw + QML/GPKG)", self
        )
        form.addRow("", self.chk_rendered_raster)

        self.chk_retain_labels = QCheckBox("Retain vector labels", self)
        self.chk_retain_labels.setChecked(True)
        self.chk_save_sld = QCheckBox("Also save .sld sidecars", self)
        form.addRow("", self.chk_retain_labels)
        form.addRow("", self.chk_save_sld)
        root.addLayout(form)

        self.rb_single_gpkg.toggled.connect(self._sync_mode)
        self._sync_mode()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            Qt.Orientation.Horizontal,
            self,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _sync_mode(self) -> None:
        folder_mode = self.rb_folder.isChecked()
        self.cmb_vec_fmt.setEnabled(folder_mode)
        self.cmb_ras_fmt.setEnabled(folder_mode)

    def _browse(self) -> None:
        if self.rb_single_gpkg.isChecked():
            path, _ = QFileDialog.getSaveFileName(
                self, "Save Batch GeoPackage", "", "GeoPackage (*.gpkg)"
            )
        else:
            path = QFileDialog.getExistingDirectory(self, "Select Output Folder")
        if path:
            self.txt_dest.setText(path)

    def _on_accept(self) -> None:
        if not self.txt_dest.text().strip():
            QMessageBox.warning(
                self, "Missing Destination", "Please select a destination path."
            )
            return
        self.accept()

    def run_batch(self) -> tuple[int, List[str]]:
        """Execute batch export for all checked layers."""
        dest = self.txt_dest.text().strip()
        single_gpkg = self.rb_single_gpkg.isChecked()
        cfg = StyleExportConfig(
            retain_symbology=True,
            retain_labels=self.chk_retain_labels.isChecked(),
            embed_in_db=True,
            save_qml=True,
            save_sld=self.chk_save_sld.isChecked(),
        )
        vec_fmt = self.cmb_vec_fmt.currentData()
        ras_fmt = self.cmb_ras_fmt.currentData()
        vec_exts = {
            "GPKG": "gpkg",
            "ESRI Shapefile": "shp",
            "GeoJSON": "geojson",
            "FlatGeobuf": "fgb",
            "KML": "kml",
            "GML": "gml",
            "DXF": "dxf",
            "CSV": "csv",
            "SQLite": "sqlite",
        }

        exported = 0
        errors: List[str] = []
        gpkg_first_vec = True

        for i in range(self.list_layers.count()):
            item = self.list_layers.item(i)
            if item.checkState() != Qt.CheckState.Checked:
                continue
            lyr = QgsProject.instance().mapLayer(item.data(Qt.ItemDataRole.UserRole))
            if lyr is None:
                continue
            safe_name = (
                "".join(c if (c.isalnum() or c in ("_", "-")) else "_" for c in lyr.name())
                .strip("_")
                or f"layer_{i}"
            )

            if isinstance(lyr, QgsVectorLayer):
                if single_gpkg:
                    action = (
                        QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteFile
                        if (gpkg_first_vec and not os.path.exists(dest))
                        else QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
                    )
                    gpkg_first_vec = False
                    req = VectorExportRequest(
                        output_path=dest,
                        driver_name="GPKG",
                        layer_name=safe_name,
                        action_on_existing_file=action,
                    )
                else:
                    ext = vec_exts.get(vec_fmt, "gpkg")
                    req = VectorExportRequest(
                        output_path=os.path.join(dest, f"{safe_name}.{ext}"),
                        driver_name=vec_fmt,
                        layer_name=safe_name,
                    )
                res = export_vector_with_style(lyr, req, cfg)
            elif isinstance(lyr, QgsRasterLayer):
                if single_gpkg:
                    req = RasterExportRequest(
                        output_path=dest,
                        driver_name="GPKG",
                        layer_name=safe_name,
                        rendered_mode=self.chk_rendered_raster.isChecked(),
                    )
                else:
                    exts = QgsRasterFileWriter.extensionsForFormat(ras_fmt)
                    ext = exts[0] if exts else "tif"
                    req = RasterExportRequest(
                        output_path=os.path.join(dest, f"{safe_name}.{ext}"),
                        driver_name=ras_fmt,
                        layer_name=safe_name,
                        rendered_mode=self.chk_rendered_raster.isChecked(),
                    )
                res = export_raster_with_style(lyr, req, cfg)
            else:
                continue

            if res.success:
                exported += 1
            else:
                errors.append(f"{lyr.name()}: {res.error_message}")

        return exported, errors
