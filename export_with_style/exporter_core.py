# -*- coding: utf-8 -*-
"""Core vector and raster export engine with full symbology, color, and label retention."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCoordinateTransformContext,
    QgsField,
    QgsMapLayer,
    QgsMessageLog,
    QgsProject,
    QgsRasterFileWriter,
    QgsRasterLayer,
    QgsRasterNuller,
    QgsRasterPipe,
    QgsRasterRange,
    QgsRectangle,
    QgsVectorFileWriter,
    QgsVectorLayer,
)
from qgis.PyQt.QtXml import QDomDocument

DB_VECTOR_DRIVERS = {"GPKG", "SQLite"}
DB_RASTER_DRIVERS = {"GPKG"}
OGR_STYLE_DRIVERS = {"KML", "LIBKML", "DXF", "MapInfo File", "MapInfo MIF", "BNA"}


@dataclass
class StyleExportConfig:
    """Options controlling how symbology, colors, and labels are retained."""

    retain_symbology: bool = True
    retain_labels: bool = True
    embed_in_db: bool = True
    save_qml: bool = True
    save_qml_with_db: bool = False
    save_sld: bool = False
    auto_ogr_feature_style: bool = True
    style_name: str = ""


@dataclass
class VectorExportRequest:
    """Parameters for exporting a vector layer (mirrors QgsVectorLayerSaveAsDialog)."""

    output_path: str
    driver_name: str
    layer_name: str = ""
    crs: Optional[QgsCoordinateReferenceSystem] = None
    encoding: str = "UTF-8"
    selected_attributes: Optional[List[int]] = None
    attributes_export_names: Optional[List[str]] = None
    attributes_as_displayed: Optional[List[int]] = None
    only_selected: bool = False
    filter_extent: Optional[QgsRectangle] = None
    force_multi: bool = False
    include_z: bool = False
    override_geometry_type: Optional[Qgis.WkbType] = None
    datasource_options: List[str] = field(default_factory=list)
    layer_options: List[str] = field(default_factory=list)
    persist_metadata: bool = False
    action_on_existing_file: QgsVectorFileWriter.ActionOnExistingFile = (
        QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteFile
    )
    symbology_export: Optional[Qgis.FeatureSymbologyExport] = None
    symbology_scale: float = 1000.0


@dataclass
class RasterExportRequest:
    """Parameters for exporting a raster layer (mirrors QgsRasterLayerSaveAsDialog)."""

    output_path: str
    driver_name: str
    layer_name: str = ""
    rendered_mode: bool = False
    crs: Optional[QgsCoordinateReferenceSystem] = None
    extent: Optional[QgsRectangle] = None
    n_cols: int = 0
    n_rows: int = 0
    create_options: List[str] = field(default_factory=list)
    tile_mode: bool = False
    max_tile_width: int = 0
    max_tile_height: int = 0
    nodata_ranges: Optional[List[QgsRasterRange]] = None
    build_pyramids: Optional[Qgis.RasterBuildPyramids] = None
    pyramids_list: List[int] = field(default_factory=list)
    pyramids_format: Optional[Qgis.RasterPyramidFormat] = None
    pyramids_resampling: str = ""
    pyramids_config_options: List[str] = field(default_factory=list)


@dataclass
class ExportResult:
    """Outcome of a vector or raster styled export operation."""

    success: bool
    output_path: str
    output_layer_name: str = ""
    error_message: str = ""
    style_embedded: bool = False
    qml_path: str = ""
    sld_path: str = ""
    warnings: List[str] = field(default_factory=list)


class _DisplayedFieldValueConverter(QgsVectorFileWriter.FieldValueConverter):
    """Converts selected fields to their QGIS display representation on export."""

    def __init__(self, layer: QgsVectorLayer, displayed_indices: Sequence[int]):
        super().__init__()
        self._layer = layer
        self._displayed_set = set(displayed_indices)

    def fieldDefinition(self, field: QgsField) -> QgsField:
        idx = self._layer.fields().indexOf(field.name())
        if idx in self._displayed_set:
            return QgsField(field.name(), QgsField(field).type())
        return field

    def convert(self, field_idx: int, value):
        if field_idx not in self._displayed_set:
            return value
        setup = self._layer.editorWidgetSetup(field_idx)
        registry = QgsApplication.fieldFormatterRegistry()
        formatter = registry.fieldFormatter(setup.type()) if registry else None
        if formatter is None:
            return value
        return formatter.representValue(
            self._layer, field_idx, setup.config(), None, value
        )

    def clone(self):
        return _DisplayedFieldValueConverter(self._layer, list(self._displayed_set))


def compute_style_categories(
    retain_symbology: bool, retain_labels: bool, is_raster: bool = False
) -> Optional[QgsMapLayer.StyleCategories]:
    """Build the QgsMapLayer.StyleCategories bitmask for the requested options."""
    if is_raster:
        return (
            QgsMapLayer.StyleCategory.AllStyleCategories
            if retain_symbology
            else None
        )

    if retain_symbology and retain_labels:
        return QgsMapLayer.StyleCategory.AllStyleCategories
    if retain_symbology and not retain_labels:
        return QgsMapLayer.StyleCategories(
            QgsMapLayer.StyleCategory.AllStyleCategories
            & ~QgsMapLayer.StyleCategory.Labeling
        )
    if not retain_symbology and retain_labels:
        return QgsMapLayer.StyleCategories(QgsMapLayer.StyleCategory.Labeling)
    return None


def _remap_qml_field_names(qml_path: str, rename_map: Dict[str, str]) -> None:
    """Update exact field references in a QML file after truncation or aliasing."""
    if not rename_map or not os.path.exists(qml_path):
        return

    with open(qml_path, "r", encoding="utf-8") as fh:
        raw_xml = fh.read()

    doc = QDomDocument()
    ok, _err, _line, _col = doc.setContent(raw_xml)
    if not ok:
        return

    target_tags = {
        "renderer-v2",
        "settings",
        "text-style",
        "field",
        "column",
        "labeling",
        "symbolLayer",
        "alias",
        "policy",
        "default",
        "constraint",
    }
    changed = False

    def _walk(node) -> None:
        nonlocal changed
        elem = node.toElement()
        if not elem.isNull():
            tag = elem.tagName()
            if tag in target_tags:
                for attr_key in ("attr", "fieldName", "name", "field"):
                    if elem.hasAttribute(attr_key):
                        val = elem.attribute(attr_key)
                        if val in rename_map:
                            elem.setAttribute(attr_key, rename_map[val])
                            changed = True
            if tag in ("fieldName", "classificationfield"):
                txt = elem.text()
                if txt in rename_map:
                    while elem.firstChild() and not elem.firstChild().isNull():
                        elem.removeChild(elem.firstChild())
                    elem.appendChild(doc.createTextNode(rename_map[txt]))
                    changed = True

        child = node.firstChild()
        while not child.isNull():
            _walk(child)
            child = child.nextSibling()

    _walk(doc.documentElement())
    if changed:
        with open(qml_path, "w", encoding="utf-8") as fh:
            fh.write(doc.toString(2))


def _save_style_to_db(layer: QgsMapLayer, style_name: str, categories) -> Tuple[bool, str]:
    """Persist the layer's style into its backing database (GPKG / SpatiaLite)."""
    desc = "Default style saved by Export with Style"
    if hasattr(layer, "saveStyleToDatabaseV2"):
        _flags, err = layer.saveStyleToDatabaseV2(
            style_name, desc, True, "", categories
        )
        return (not bool(err)), err or ""
    err = layer.saveStyleToDatabase(style_name, desc, True, "", categories)
    return (not bool(err)), err or ""


def _write_sidecar_styles(
    source_layer: QgsMapLayer,
    output_path: str,
    categories,
    save_qml: bool,
    save_sld: bool,
    rename_map: Optional[Dict[str, str]] = None,
) -> Tuple[str, str, List[str]]:
    """Write .qml and/or .sld sidecar files alongside the exported dataset."""
    stem = Path(output_path).with_suffix("")
    qml_out = ""
    sld_out = ""
    warnings: List[str] = []

    if save_qml:
        qml_candidate = f"{stem}.qml"
        msg, ok = source_layer.saveNamedStyle(qml_candidate, categories=categories)
        if ok:
            if rename_map:
                _remap_qml_field_names(qml_candidate, rename_map)
            qml_out = qml_candidate
        else:
            warnings.append(f"Could not write QML sidecar: {msg}")

    if save_sld:
        sld_candidate = f"{stem}.sld"
        msg, ok = source_layer.saveSldStyle(sld_candidate)
        if ok:
            sld_out = sld_candidate
        else:
            warnings.append(f"Could not write SLD sidecar: {msg}")

    return qml_out, sld_out, warnings


def _build_field_rename_map(
    source_layer: QgsVectorLayer,
    selected_indices: Optional[List[int]],
    exported_layer: QgsVectorLayer,
) -> Dict[str, str]:
    """Detect fields renamed by driver limits (e.g. SHP 10-char DBF) or aliases."""
    if not exported_layer or not exported_layer.isValid():
        return {}
    indices = (
        selected_indices
        if selected_indices is not None
        else list(range(len(source_layer.fields())))
    )
    src_names = [
        source_layer.fields().at(i).name()
        for i in indices
        if 0 <= i < len(source_layer.fields())
    ]
    dst_names = exported_layer.fields().names()
    if len(src_names) != len(dst_names):
        return {}
    dst_set = set(dst_names)
    return {
        src: dst
        for src, dst in zip(src_names, dst_names)
        if src != dst and src not in dst_set
    }


def _apply_style_to_exported_db_layer(
    source_layer: QgsMapLayer,
    exported_layer: QgsMapLayer,
    categories,
    style_name: str,
    rename_map: Optional[Dict[str, str]] = None,
) -> Tuple[bool, str]:
    """Transfer filtered style from source_layer onto exported_layer and save to DB."""
    if not exported_layer or not exported_layer.isValid():
        return False, "Exported database layer could not be reopened to embed style."

    fd, tmp_qml = tempfile.mkstemp(suffix=".qml", prefix="export_with_style_")
    os.close(fd)
    try:
        msg, ok = source_layer.saveNamedStyle(tmp_qml, categories=categories)
        if not ok:
            return False, f"Failed to serialize source style: {msg}"
        if rename_map:
            _remap_qml_field_names(tmp_qml, rename_map)
        load_msg, load_ok = exported_layer.loadNamedStyle(tmp_qml)
        if not load_ok:
            return False, f"Failed to apply style to exported layer: {load_msg}"
        return _save_style_to_db(exported_layer, style_name, categories)
    finally:
        if os.path.exists(tmp_qml):
            try:
                os.remove(tmp_qml)
            except OSError as exc:
                QgsMessageLog.logMessage(
                    f"Temporary QML cleanup skipped: {exc}",
                    "Export with Style",
                    Qgis.MessageLevel.Info,
                )


def resolve_output_file_path(
    output_path: str, driver_name: str, is_raster: bool = False
) -> str:
    """Resolve the actual exported file path if the user omitted a file extension."""
    if not output_path or os.path.exists(output_path):
        return output_path
    if is_raster:
        exts = QgsRasterFileWriter.extensionsForFormat(driver_name)
    else:
        ext_map = {
            "GPKG": ["gpkg"],
            "ESRI Shapefile": ["shp"],
            "GeoJSON": ["geojson", "json"],
            "FlatGeobuf": ["fgb"],
            "KML": ["kml"],
            "LIBKML": ["kml", "kmz"],
            "GML": ["gml"],
            "SQLite": ["sqlite", "db"],
            "DXF": ["dxf"],
            "CSV": ["csv"],
        }
        exts = ext_map.get(driver_name, [])
    for ext in exts:
        candidate = f"{output_path}.{ext}"
        if os.path.exists(candidate):
            return candidate
    return output_path


def apply_style_to_vector_output(
    layer: QgsVectorLayer,
    output_path: str,
    driver_name: str,
    style_cfg: StyleExportConfig,
    layer_name: str = "",
    selected_attributes: Optional[List[int]] = None,
) -> ExportResult:
    """Apply retained symbology and labels to an already-exported vector dataset."""
    final_path = resolve_output_file_path(output_path, driver_name, is_raster=False)
    final_layer = layer_name.strip() if layer_name else ""
    if not final_layer and driver_name in DB_VECTOR_DRIVERS:
        final_layer = Path(final_path).stem or layer.name()

    categories = compute_style_categories(
        style_cfg.retain_symbology, style_cfg.retain_labels, is_raster=False
    )
    if categories is None:
        return ExportResult(True, final_path, final_layer)

    uri = f"{final_path}|layername={final_layer}" if final_layer else final_path
    out_vl = QgsVectorLayer(uri, final_layer or Path(final_path).stem, "ogr")
    rename_map = _build_field_rename_map(layer, selected_attributes, out_vl)

    warnings: List[str] = []
    embedded = False
    is_db = driver_name in DB_VECTOR_DRIVERS

    if is_db and style_cfg.embed_in_db:
        style_name = style_cfg.style_name or final_layer or "default"
        embedded, db_err = _apply_style_to_exported_db_layer(
            layer, out_vl, categories, style_name, rename_map=rename_map
        )
        if not embedded and db_err:
            warnings.append(db_err)

    del out_vl

    need_qml = style_cfg.save_qml and (
        not is_db or not embedded or style_cfg.save_qml_with_db
    )
    qml_path, sld_path, sidecar_warnings = _write_sidecar_styles(
        layer,
        final_path,
        categories,
        save_qml=need_qml,
        save_sld=style_cfg.save_sld,
        rename_map=rename_map,
    )
    warnings.extend(sidecar_warnings)

    return ExportResult(
        success=True,
        output_path=final_path,
        output_layer_name=final_layer,
        style_embedded=embedded,
        qml_path=qml_path,
        sld_path=sld_path,
        warnings=warnings,
    )


def apply_style_to_raster_output(
    layer: QgsRasterLayer,
    output_path: str,
    driver_name: str,
    style_cfg: StyleExportConfig,
    layer_name: str = "",
    rendered_mode: bool = False,
) -> ExportResult:
    """Apply retained symbology and color properties to an already-exported raster."""
    final_path = resolve_output_file_path(output_path, driver_name, is_raster=True)
    table_name = layer_name.strip() if layer_name else ""
    if driver_name in DB_RASTER_DRIVERS and not table_name:
        table_name = Path(final_path).stem or layer.name()

    if rendered_mode or not style_cfg.retain_symbology:
        return ExportResult(True, final_path, table_name)

    categories = compute_style_categories(True, False, is_raster=True)
    warnings: List[str] = []
    embedded = False
    is_db = driver_name in DB_RASTER_DRIVERS

    if is_db and style_cfg.embed_in_db:
        gpkg_uri = f"GPKG:{final_path}:{table_name}"
        out_rl = QgsRasterLayer(gpkg_uri, table_name)
        style_name = style_cfg.style_name or table_name or "default"
        embedded, db_err = _apply_style_to_exported_db_layer(
            layer, out_rl, categories, style_name
        )
        if not embedded and db_err:
            warnings.append(db_err)
        del out_rl

    need_qml = style_cfg.save_qml and (
        not is_db or not embedded or style_cfg.save_qml_with_db
    )
    qml_path, sld_path, sidecar_warnings = _write_sidecar_styles(
        layer,
        final_path,
        categories,
        save_qml=need_qml,
        save_sld=style_cfg.save_sld,
    )
    warnings.extend(sidecar_warnings)

    return ExportResult(
        success=True,
        output_path=final_path,
        output_layer_name=table_name,
        style_embedded=embedded,
        qml_path=qml_path,
        sld_path=sld_path,
        warnings=warnings,
    )


def export_vector_with_style(
    layer: QgsVectorLayer,
    request: VectorExportRequest,
    style_cfg: StyleExportConfig,
    transform_context: Optional[QgsCoordinateTransformContext] = None,
) -> ExportResult:
    """Export a vector layer to any OGR format while retaining symbology and labels."""
    if not layer or not layer.isValid():
        return ExportResult(False, request.output_path, error_message="Invalid vector layer.")

    tx_ctx = transform_context or QgsProject.instance().transformContext()
    opts = QgsVectorFileWriter.SaveVectorOptions()
    opts.driverName = request.driver_name
    opts.fileEncoding = request.encoding or "UTF-8"
    opts.onlySelected = request.only_selected
    opts.forceMulti = request.force_multi
    opts.includeZ = request.include_z
    opts.saveMetadata = request.persist_metadata
    opts.actionOnExistingFile = request.action_on_existing_file

    target_layer_name = request.layer_name.strip() if request.layer_name else ""
    if not target_layer_name and request.driver_name in DB_VECTOR_DRIVERS:
        target_layer_name = Path(request.output_path).stem or layer.name()
    if target_layer_name:
        opts.layerName = target_layer_name

    if request.crs and request.crs.isValid() and request.crs != layer.crs():
        opts.ct = QgsCoordinateTransform(layer.crs(), request.crs, tx_ctx)

    if request.selected_attributes is not None:
        opts.attributes = list(request.selected_attributes)
    if request.attributes_export_names:
        opts.attributesExportNames = list(request.attributes_export_names)
    if request.attributes_as_displayed:
        opts.fieldValueConverter = _DisplayedFieldValueConverter(
            layer, request.attributes_as_displayed
        )

    if request.filter_extent and not request.filter_extent.isEmpty():
        opts.filterExtent = request.filter_extent

    if (
        request.override_geometry_type is not None
        and request.override_geometry_type != Qgis.WkbType.Unknown
    ):
        opts.overrideGeometryType = request.override_geometry_type

    if request.datasource_options:
        opts.datasourceOptions = list(request.datasource_options)
    if request.layer_options:
        opts.layerOptions = list(request.layer_options)

    if request.symbology_export is not None:
        opts.symbologyExport = request.symbology_export
    if (
        style_cfg.retain_symbology
        and style_cfg.auto_ogr_feature_style
        and request.driver_name in OGR_STYLE_DRIVERS
        and opts.symbologyExport == Qgis.FeatureSymbologyExport.NoSymbology
    ):
        opts.symbologyExport = Qgis.FeatureSymbologyExport.PerFeature
    opts.symbologyScale = request.symbology_scale or 1000.0

    if request.driver_name == "DXF" and request.selected_attributes is None:
        opts.skipAttributeCreation = True

    os.makedirs(os.path.dirname(os.path.abspath(request.output_path)), exist_ok=True)
    err, err_msg, new_filename, new_layer = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, request.output_path, tx_ctx, opts
    )
    if err != QgsVectorFileWriter.WriterError.NoError:
        return ExportResult(
            False,
            new_filename or request.output_path,
            new_layer or target_layer_name,
            error_message=err_msg or f"Vector export failed with code {err}.",
        )

    final_path = new_filename or request.output_path
    final_layer = new_layer or target_layer_name
    return apply_style_to_vector_output(
        layer,
        final_path,
        request.driver_name,
        style_cfg,
        layer_name=final_layer,
        selected_attributes=request.selected_attributes,
    )


def _upsert_create_option(options: List[str], key: str, value: str) -> List[str]:
    """Ensure key=value exists in GDAL createOptions without duplicating key."""
    prefix = f"{key}="
    filtered = [opt for opt in options if not opt.upper().startswith(prefix.upper())]
    filtered.append(f"{key}={value}")
    return filtered


def export_raster_with_style(
    layer: QgsRasterLayer,
    request: RasterExportRequest,
    style_cfg: StyleExportConfig,
    transform_context: Optional[QgsCoordinateTransformContext] = None,
) -> ExportResult:
    """Export a raster layer (Raw or Rendered) while retaining symbology & color props."""
    if not layer or not layer.isValid() or not layer.dataProvider():
        return ExportResult(False, request.output_path, error_message="Invalid raster layer.")

    tx_ctx = transform_context or QgsProject.instance().transformContext()
    out_crs = request.crs if (request.crs and request.crs.isValid()) else layer.crs()
    out_extent = request.extent
    if out_extent is None or out_extent.isEmpty():
        if out_crs != layer.crs():
            tr = QgsCoordinateTransform(layer.crs(), out_crs, tx_ctx)
            out_extent = tr.transformBoundingBox(layer.extent())
        else:
            out_extent = layer.extent()

    n_cols = request.n_cols if request.n_cols > 0 else layer.width()
    n_rows = request.n_rows if request.n_rows > 0 else layer.height()

    os.makedirs(os.path.dirname(os.path.abspath(request.output_path)), exist_ok=True)
    fw = QgsRasterFileWriter(request.output_path)
    fw.setOutputFormat(request.driver_name)

    create_opts = list(request.create_options)
    table_name = request.layer_name.strip() if request.layer_name else ""
    if request.driver_name in DB_RASTER_DRIVERS:
        if not table_name:
            table_name = Path(request.output_path).stem or layer.name()
        create_opts = _upsert_create_option(create_opts, "RASTER_TABLE", table_name)
        if os.path.exists(request.output_path):
            create_opts = _upsert_create_option(create_opts, "APPEND_SUBDATASET", "YES")

    if create_opts:
        fw.setCreateOptions(create_opts)

    if request.tile_mode:
        fw.setTiledMode(True)
        if request.max_tile_width > 0:
            fw.setMaxTileWidth(request.max_tile_width)
        if request.max_tile_height > 0:
            fw.setMaxTileHeight(request.max_tile_height)

    if request.build_pyramids is not None:
        fw.setBuildPyramidsFlag(request.build_pyramids)
    if request.pyramids_list:
        fw.setPyramidsList(list(request.pyramids_list))
    if request.pyramids_format is not None:
        fw.setPyramidsFormat(request.pyramids_format)
    if request.pyramids_resampling:
        fw.setPyramidsResampling(request.pyramids_resampling)
    if request.pyramids_config_options:
        fw.setPyramidsConfigOptions(list(request.pyramids_config_options))

    pipe = QgsRasterPipe()
    if not pipe.set(layer.dataProvider().clone()):
        return ExportResult(
            False,
            request.output_path,
            table_name,
            error_message="Failed to clone raster data provider.",
        )

    if request.nodata_ranges:
        nuller = QgsRasterNuller()
        for band_idx in range(1, layer.bandCount() + 1):
            nuller.setNoData(band_idx, request.nodata_ranges)
        pipe.set(nuller)

    if request.rendered_mode and layer.renderer():
        if not pipe.set(layer.renderer().clone()):
            return ExportResult(
                False,
                request.output_path,
                table_name,
                error_message="Failed to attach raster renderer for rendered image export.",
            )

    res = fw.writeRaster(pipe, n_cols, n_rows, out_extent, out_crs, tx_ctx)
    if res != QgsRasterFileWriter.WriterError.NoError:
        return ExportResult(
            False,
            request.output_path,
            table_name,
            error_message=f"Raster export failed (error code {int(res)}).",
        )

    return apply_style_to_raster_output(
        layer,
        request.output_path,
        request.driver_name,
        style_cfg,
        layer_name=table_name,
        rendered_mode=request.rendered_mode,
    )
