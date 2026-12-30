# -*- coding: utf-8 -*-
"""Creates a self-contained QGIS sample project with styled & labeled vector/raster layers."""

from __future__ import annotations

import os
import struct
from pathlib import Path

from osgeo import gdal
from qgis.core import (
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsColorRampShader,
    QgsCoordinateTransformContext,
    QgsFeature,
    QgsFillSymbol,
    QgsGeometry,
    QgsGraduatedSymbolRenderer,
    QgsMarkerSymbol,
    QgsPalLayerSettings,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRasterShader,
    QgsRendererCategory,
    QgsRendererRange,
    QgsRuleBasedLabeling,
    QgsSingleBandPseudoColorRenderer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtGui import QColor


def build_sample_project(project_dir: str) -> str:
    """Populate project_dir with styled sample data and return path to sample_project.qgs."""
    data_dir = Path(project_dir) / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (Path(project_dir) / "exports").mkdir(parents=True, exist_ok=True)

    # 1. Vector Polygons (with >10-char field name 'land_use_category' to test SHP truncation too)
    poly_mem = QgsVectorLayer(
        "Polygon?crs=EPSG:4326&field=parcel_name:string&field=land_use_category:string&field=area_ha:double",
        "land_parcels",
        "memory",
    )
    pr = poly_mem.dataProvider()
    parcels = [
        ("North Forest", "Forest", 12.5, [(77.0, 28.0), (77.1, 28.0), (77.1, 28.1), (77.0, 28.1), (77.0, 28.0)]),
        ("River Farm", "Agriculture", 8.2, [(77.12, 28.0), (77.22, 28.0), (77.22, 28.1), (77.12, 28.1), (77.12, 28.0)]),
        ("Town Center", "Urban", 5.4, [(77.0, 28.12), (77.1, 28.12), (77.1, 28.22), (77.0, 28.22), (77.0, 28.12)]),
    ]
    feats = []
    for name, cat, area, ring in parcels:
        f = QgsFeature(poly_mem.fields())
        f.setGeometry(QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in ring]]))
        f.setAttributes([name, cat, area])
        feats.append(f)
    pr.addFeatures(feats)
    poly_mem.updateExtents()

    parcels_path = str(data_dir / "land_parcels.geojson")
    opts = QgsVectorFileWriter.SaveVectorOptions()
    opts.driverName = "GeoJSON"
    QgsVectorFileWriter.writeAsVectorFormatV3(
        poly_mem, parcels_path, QgsCoordinateTransformContext(), opts
    )
    parcels_vl = QgsVectorLayer(parcels_path, "land_parcels", "ogr")
    cat_styles = [
        ("Forest", "#2d6a4f", "#1b4332"),
        ("Agriculture", "#e9c46a", "#b58328"),
        ("Urban", "#e76f51", "#9b2226"),
    ]
    categories = []
    for val, fill_hex, stroke_hex in cat_styles:
        sym = QgsFillSymbol.createSimple(
            {
                "color": fill_hex,
                "outline_color": stroke_hex,
                "outline_width": "0.6",
            }
        )
        categories.append(QgsRendererCategory(val, sym, val))
    parcels_vl.setRenderer(QgsCategorizedSymbolRenderer("land_use_category", categories))
    parcels_vl.setOpacity(0.85)

    pal = QgsPalLayerSettings()
    pal.fieldName = "parcel_name"
    tf = QgsTextFormat()
    tf.setColor(QColor("#1d3557"))
    tf.setSize(11)
    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    buf.setSize(1.2)
    buf.setColor(QColor("#ffffff"))
    tf.setBuffer(buf)
    pal.setFormat(tf)
    parcels_vl.setLabeling(QgsVectorLayerSimpleLabeling(pal))
    parcels_vl.setLabelsEnabled(True)
    parcels_vl.saveDefaultStyle(QgsVectorLayer.AllStyleCategories)

    # 2. Vector Points with Graduated symbology + Rule-based labeling
    pts_mem = QgsVectorLayer(
        "Point?crs=EPSG:4326&field=station_id:string&field=elevation_m:double",
        "monitoring_stations",
        "memory",
    )
    pts_pr = pts_mem.dataProvider()
    pts_data = [
        ("ST-01", 120.0, 77.05, 28.05),
        ("ST-02", 450.0, 77.17, 28.05),
        ("ST-03", 890.0, 77.05, 28.17),
    ]
    pts_feats = []
    for sid, elev, x, y in pts_data:
        f = QgsFeature(pts_mem.fields())
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
        f.setAttributes([sid, elev])
        pts_feats.append(f)
    pts_pr.addFeatures(pts_feats)
    pts_mem.updateExtents()

    pts_path = str(data_dir / "monitoring_stations.geojson")
    QgsVectorFileWriter.writeAsVectorFormatV3(
        pts_mem, pts_path, QgsCoordinateTransformContext(), opts
    )
    pts_vl = QgsVectorLayer(pts_path, "monitoring_stations", "ogr")
    ranges = [
        QgsRendererRange(0, 300, QgsMarkerSymbol.createSimple({"name": "circle", "color": "#00b4d8", "size": "4"}), "Low"),
        QgsRendererRange(300, 600, QgsMarkerSymbol.createSimple({"name": "triangle", "color": "#f77f00", "size": "5"}), "Mid"),
        QgsRendererRange(600, 1200, QgsMarkerSymbol.createSimple({"name": "diamond", "color": "#d62828", "size": "6"}), "High"),
    ]
    pts_vl.setRenderer(QgsGraduatedSymbolRenderer("elevation_m", ranges))

    root_rule = QgsRuleBasedLabeling.Rule(QgsPalLayerSettings())
    high_pal = QgsPalLayerSettings()
    high_pal.fieldName = "station_id"
    high_tf = QgsTextFormat()
    high_tf.setColor(QColor("#9b2226"))
    high_tf.setSize(10)
    high_pal.setFormat(high_tf)
    rule_high = QgsRuleBasedLabeling.Rule(high_pal)
    rule_high.setFilterExpression('"elevation_m" >= 300')
    root_rule.appendChild(rule_high)
    pts_vl.setLabeling(QgsRuleBasedLabeling(root_rule))
    pts_vl.setLabelsEnabled(True)
    pts_vl.saveDefaultStyle(QgsVectorLayer.AllStyleCategories)

    # 3. Singleband Float32 Raster DEM with PseudoColor Ramp
    dem_path = str(data_dir / "dem_elevation.tif")
    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(dem_path, 40, 40, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((77.0, 0.006, 0, 28.24, 0, -0.006))
    ds.SetProjection("EPSG:4326")
    vals = [float((r * 25 + c * 10) % 1000) for r in range(40) for c in range(40)]
    ds.GetRasterBand(1).WriteRaster(0, 0, 40, 40, struct.pack("f" * 1600, *vals))
    ds.GetRasterBand(1).SetNoDataValue(-9999.0)
    ds = None

    dem_rl = QgsRasterLayer(dem_path, "dem_elevation")
    shader = QgsRasterShader()
    ramp = QgsColorRampShader()
    ramp.setColorRampType(QgsColorRampShader.Interpolated)
    ramp.setColorRampItemList(
        [
            QgsColorRampShader.ColorRampItem(0.0, QColor("#264653"), "Valley (0m)"),
            QgsColorRampShader.ColorRampItem(350.0, QColor("#2a9d8f"), "Plains (350m)"),
            QgsColorRampShader.ColorRampItem(700.0, QColor("#e9c46a"), "Hills (700m)"),
            QgsColorRampShader.ColorRampItem(1000.0, QColor("#e76f51"), "Peak (1000m)"),
        ]
    )
    shader.setRasterShaderFunction(ramp)
    dem_rl.setRenderer(QgsSingleBandPseudoColorRenderer(dem_rl.dataProvider(), 1, shader))
    dem_rl.setOpacity(0.9)
    dem_rl.saveDefaultStyle(QgsRasterLayer.AllStyleCategories)

    # 4. Save QGIS Project
    proj_path = str(Path(project_dir) / "sample_project.qgs")
    proj = QgsProject.instance()
    proj.clear()
    proj.addMapLayers([parcels_vl, pts_vl, dem_rl])
    proj.write(proj_path)
    proj.clear()

    del parcels_vl, pts_vl, dem_rl
    return proj_path


if __name__ == "__main__":
    QgsApplication.setPrefixPath("C:/Program Files/QGIS 3.40.13/apps/qgis-ltr", True)
    qgs = QgsApplication([], False)
    qgs.initQgis()
    root_proj = str(Path(__file__).resolve().parent.parent / "test_project")
    qgs_file = build_sample_project(root_proj)
    print("Created sample project:", qgs_file)
    qgs.exitQgis()
