# -*- coding: utf-8 -*-
"""Comprehensive PyQGIS end-to-end test suite for Styled Export Plus."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

from qgis.core import (
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsGraduatedSymbolRenderer,
    QgsMultiBandColorRenderer,
    QgsProject,
    QgsRasterLayer,
    QgsRuleBasedLabeling,
    QgsSingleBandPseudoColorRenderer,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.gui import (
    QgsCollapsibleGroupBox,
    QgsLayerTreeView,
    QgsLayerTreeViewMenuProvider,
    QgsRasterLayerSaveAsDialog,
    QgsVectorLayerSaveAsDialog,
)
from qgis.PyQt.QtWidgets import QAction, QCheckBox, QMainWindow, QMenu

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from export_with_style.dialogs import (
    BatchStyledExportDialog,
    SettingsStore,
    StyledRasterSaveAsDialog,
    StyledVectorSaveAsDialog,
)
from export_with_style.exporter_core import (
    RasterExportRequest,
    StyleExportConfig,
    VectorExportRequest,
    export_raster_with_style,
    export_vector_with_style,
)
from export_with_style.plugin import ExportWithStylePlugin
from tests.create_test_project import build_sample_project


class _MockMessageBar:
    def __init__(self):
        self.messages = []

    def pushInfo(self, title, msg):
        self.messages.append(("info", title, msg))

    def pushSuccess(self, title, msg):
        self.messages.append(("success", title, msg))

    def pushWarning(self, title, msg):
        self.messages.append(("warning", title, msg))

    def pushCritical(self, title, msg):
        self.messages.append(("critical", title, msg))


class _OrigMenuProvider(QgsLayerTreeViewMenuProvider):
    def createContextMenu(self):
        menu = QMenu()
        export_menu = menu.addMenu("Export")
        export_menu.addAction(QAction("Save Features As...", export_menu))
        export_menu.addAction(QAction("Save Selected Features As...", export_menu))
        export_menu.addAction(QAction("Save As...", export_menu))
        export_menu.addAction(QAction("Save as QGIS Layer Style File...", export_menu))
        return menu


class _MockIface:
    def __init__(self, tv, main_win, layer_menu, action_save_as):
        self._tv = tv
        self._win = main_win
        self._layer_menu = layer_menu
        self._action_save_as = action_save_as
        self._active = None
        self._bar = _MockMessageBar()
        from qgis.PyQt.QtCore import QObject, pyqtSignal

        class _SigHost(QObject):
            currentLayerChanged = pyqtSignal(object)

        self._sig_host = _SigHost()
        self.currentLayerChanged = self._sig_host.currentLayerChanged

    def mainWindow(self):
        return self._win

    def layerTreeView(self):
        return self._tv

    def layerMenu(self):
        return self._layer_menu

    def actionLayerSaveAs(self):
        return self._action_save_as

    def activeLayer(self):
        return self._active

    def setActiveLayer(self, layer):
        self._active = layer
        self.currentLayerChanged.emit(layer)

    def mapCanvas(self):
        return None

    def messageBar(self):
        return self._bar

    def addToolBarIcon(self, action):
        pass

    def removeToolBarIcon(self, action):
        pass

    def addPluginToMenu(self, name, action):
        pass

    def removePluginMenu(self, name, action):
        pass


class TestStyledExportPlus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.test_project_dir = ROOT_DIR / "test_project"
        cls.qgs_path = build_sample_project(str(cls.test_project_dir))
        cls.exports_dir = cls.test_project_dir / "exports"
        cls.exports_dir.mkdir(parents=True, exist_ok=True)

        QgsProject.instance().read(cls.qgs_path)
        cls.parcels = QgsProject.instance().mapLayersByName("land_parcels")[0]
        cls.stations = QgsProject.instance().mapLayersByName("monitoring_stations")[0]
        cls.dem = QgsProject.instance().mapLayersByName("dem_elevation")[0]

    @classmethod
    def tearDownClass(cls):
        QgsProject.instance().clear()

    def _assert_parcels_style_and_labels(self, layer: QgsVectorLayer):
        self.assertTrue(layer.isValid(), "Reloaded vector layer must be valid")
        self.assertIsInstance(layer.renderer(), QgsCategorizedSymbolRenderer)
        cats = {c.value(): c.symbol().color().name() for c in layer.renderer().categories()}
        self.assertEqual(cats.get("Forest"), "#2d6a4f")
        self.assertEqual(cats.get("Agriculture"), "#e9c46a")
        self.assertEqual(cats.get("Urban"), "#e76f51")
        self.assertAlmostEqual(layer.opacity(), 0.85, places=2)

        self.assertTrue(layer.labelsEnabled(), "Labels must remain enabled")
        self.assertIsInstance(layer.labeling(), QgsVectorLayerSimpleLabeling)
        pal = layer.labeling().settings()
        self.assertEqual(pal.fieldName, "parcel_name")
        self.assertEqual(pal.format().color().name(), "#1d3557")

    def test_01_vector_geopackage_single_and_multilayer(self):
        out_gpkg = str(self.exports_dir / "test_vectors.gpkg")
        if os.path.exists(out_gpkg):
            os.remove(out_gpkg)

        cfg = StyleExportConfig(retain_symbology=True, retain_labels=True)
        res1 = export_vector_with_style(
            self.parcels,
            VectorExportRequest(
                output_path=out_gpkg,
                driver_name="GPKG",
                layer_name="parcels",
                action_on_existing_file=QgsVectorFileWriter.CreateOrOverwriteFile,
            ),
            cfg,
        )
        self.assertTrue(res1.success, res1.error_message)
        self.assertTrue(res1.style_embedded)

        res2 = export_vector_with_style(
            self.stations,
            VectorExportRequest(
                output_path=out_gpkg,
                driver_name="GPKG",
                layer_name="stations",
                action_on_existing_file=QgsVectorFileWriter.CreateOrOverwriteLayer,
            ),
            cfg,
        )
        self.assertTrue(res2.success, res2.error_message)
        self.assertTrue(res2.style_embedded)

        r_parcels = QgsVectorLayer(f"{out_gpkg}|layername=parcels", "r_parcels", "ogr")
        self._assert_parcels_style_and_labels(r_parcels)

        r_stations = QgsVectorLayer(f"{out_gpkg}|layername=stations", "r_stations", "ogr")
        self.assertTrue(r_stations.isValid())
        self.assertIsInstance(r_stations.renderer(), QgsGraduatedSymbolRenderer)
        self.assertTrue(r_stations.labelsEnabled())
        self.assertIsInstance(r_stations.labeling(), QgsRuleBasedLabeling)
        del r_parcels, r_stations

    def test_02_vector_shapefile_with_field_truncation_remap(self):
        out_shp = str(self.exports_dir / "parcels_export.shp")
        res = export_vector_with_style(
            self.parcels,
            VectorExportRequest(output_path=out_shp, driver_name="ESRI Shapefile"),
            StyleExportConfig(retain_symbology=True, retain_labels=True, save_sld=True),
        )
        self.assertTrue(res.success, res.error_message)
        self.assertTrue(os.path.exists(res.qml_path))
        self.assertTrue(os.path.exists(res.sld_path))

        reloaded = QgsVectorLayer(out_shp, "reloaded_shp", "ogr")
        self.assertTrue(reloaded.isValid())
        self.assertIsInstance(reloaded.renderer(), QgsCategorizedSymbolRenderer)
        # Shapefile truncates 'land_use_category' -> 'land_use_c' and 'parcel_name' -> 'parcel_nam'
        self.assertEqual(reloaded.renderer().classAttribute(), "land_use_c")
        self.assertTrue(reloaded.labelsEnabled())
        self.assertEqual(reloaded.labeling().settings().fieldName, "parcel_nam")
        del reloaded

    def test_03_vector_all_formats_geojson_fgb_kml_gml_sqlite(self):
        formats = [
            ("GeoJSON", "parcels_out.geojson", ""),
            ("FlatGeobuf", "parcels_out.fgb", ""),
            ("KML", "parcels_out.kml", ""),
            ("GML", "parcels_out.gml", ""),
            ("SQLite", "parcels_out.sqlite", "parcels_tbl"),
        ]
        cfg = StyleExportConfig(retain_symbology=True, retain_labels=True)
        for drv, fname, lname in formats:
            with self.subTest(driver=drv):
                out_path = str(self.exports_dir / fname)
                if os.path.exists(out_path):
                    os.remove(out_path)
                res = export_vector_with_style(
                    self.parcels,
                    VectorExportRequest(
                        output_path=out_path, driver_name=drv, layer_name=lname
                    ),
                    cfg,
                )
                self.assertTrue(res.success, f"{drv}: {res.error_message}")
                uri = f"{out_path}|layername={lname}" if lname else out_path
                reloaded = QgsVectorLayer(uri, f"rel_{drv}", "ogr")
                self._assert_parcels_style_and_labels(reloaded)
                if drv == "KML":
                    kml_txt = Path(out_path).read_text(encoding="utf-8", errors="ignore")
                    self.assertIn("<Style", kml_txt)
                del reloaded

    def test_04_vector_selective_symbology_vs_labels(self):
        cfg_sym_only = StyleExportConfig(retain_symbology=True, retain_labels=False)
        out_sym = str(self.exports_dir / "sym_only.geojson")
        res1 = export_vector_with_style(
            self.parcels,
            VectorExportRequest(output_path=out_sym, driver_name="GeoJSON"),
            cfg_sym_only,
        )
        self.assertTrue(res1.success, res1.error_message)
        vl_sym = QgsVectorLayer(out_sym, "sym_only", "ogr")
        self.assertIsInstance(vl_sym.renderer(), QgsCategorizedSymbolRenderer)
        self.assertFalse(vl_sym.labelsEnabled())
        del vl_sym

        cfg_lbl_only = StyleExportConfig(retain_symbology=False, retain_labels=True)
        out_lbl = str(self.exports_dir / "lbl_only.geojson")
        res2 = export_vector_with_style(
            self.parcels,
            VectorExportRequest(output_path=out_lbl, driver_name="GeoJSON"),
            cfg_lbl_only,
        )
        self.assertTrue(res2.success, res2.error_message)
        vl_lbl = QgsVectorLayer(out_lbl, "lbl_only", "ogr")
        self.assertNotIsInstance(vl_lbl.renderer(), QgsCategorizedSymbolRenderer)
        self.assertTrue(vl_lbl.labelsEnabled())
        self.assertEqual(vl_lbl.labeling().settings().fieldName, "parcel_name")
        del vl_lbl

    def test_05_raster_raw_geotiff_and_hfa_and_ehdr(self):
        cfg = StyleExportConfig(retain_symbology=True, save_sld=True)
        for drv, fname in [("GTiff", "dem_raw.tif"), ("HFA", "dem_raw.img"), ("EHdr", "dem_raw.bil")]:
            with self.subTest(driver=drv):
                out_path = str(self.exports_dir / fname)
                res = export_raster_with_style(
                    self.dem,
                    RasterExportRequest(
                        output_path=out_path, driver_name=drv, rendered_mode=False
                    ),
                    cfg,
                )
                self.assertTrue(res.success, f"{drv}: {res.error_message}")
                self.assertTrue(os.path.exists(res.qml_path))
                reloaded = QgsRasterLayer(out_path, f"rel_{drv}")
                self.assertTrue(reloaded.isValid())
                self.assertIsInstance(
                    reloaded.renderer(), QgsSingleBandPseudoColorRenderer
                )
                items = (
                    reloaded.renderer()
                    .shader()
                    .rasterShaderFunction()
                    .colorRampItemList()
                )
                self.assertEqual(len(items), 4)
                self.assertEqual(items[0].color.name(), "#264653")
                self.assertEqual(items[-1].label, "Peak (1000m)")
                self.assertAlmostEqual(reloaded.opacity(), 0.9, places=2)
                del reloaded

    def test_06_raster_rendered_rgb_and_geopackage_and_reproject(self):
        # Rendered RGB GeoTIFF
        ren_tif = str(self.exports_dir / "dem_rendered_rgb.tif")
        res_ren = export_raster_with_style(
            self.dem,
            RasterExportRequest(
                output_path=ren_tif, driver_name="GTiff", rendered_mode=True
            ),
            StyleExportConfig(retain_symbology=True),
        )
        self.assertTrue(res_ren.success, res_ren.error_message)
        self.assertEqual(res_ren.qml_path, "")
        rl_ren = QgsRasterLayer(ren_tif, "rl_ren")
        self.assertTrue(rl_ren.isValid())
        self.assertEqual(rl_ren.bandCount(), 4)
        self.assertIsInstance(rl_ren.renderer(), QgsMultiBandColorRenderer)
        del rl_ren

        # GeoPackage Raster (Raw + embedded layer_styles)
        ras_gpkg = str(self.exports_dir / "test_rasters.gpkg")
        if os.path.exists(ras_gpkg):
            os.remove(ras_gpkg)
        res_gpkg = export_raster_with_style(
            self.dem,
            RasterExportRequest(
                output_path=ras_gpkg,
                driver_name="GPKG",
                layer_name="dem_styled",
                rendered_mode=False,
            ),
            StyleExportConfig(retain_symbology=True, embed_in_db=True),
        )
        self.assertTrue(res_gpkg.success, res_gpkg.error_message)
        self.assertTrue(res_gpkg.style_embedded)
        rl_gpkg = QgsRasterLayer(f"GPKG:{ras_gpkg}:dem_styled", "rl_gpkg")
        self.assertTrue(rl_gpkg.isValid())
        self.assertIsInstance(rl_gpkg.renderer(), QgsSingleBandPseudoColorRenderer)
        del rl_gpkg

        # Reprojected GeoTIFF (EPSG:4326 -> EPSG:3857)
        reproj_tif = str(self.exports_dir / "dem_3857.tif")
        res_rp = export_raster_with_style(
            self.dem,
            RasterExportRequest(
                output_path=reproj_tif,
                driver_name="GTiff",
                crs=QgsCoordinateReferenceSystem("EPSG:3857"),
            ),
            StyleExportConfig(retain_symbology=True),
        )
        self.assertTrue(res_rp.success, res_rp.error_message)
        rl_rp = QgsRasterLayer(reproj_tif, "rl_rp")
        self.assertTrue(rl_rp.isValid())
        self.assertEqual(rl_rp.crs().authid(), "EPSG:3857")
        self.assertIsInstance(rl_rp.renderer(), QgsSingleBandPseudoColorRenderer)
        del rl_rp

    def test_07_dialogs_and_default_hooks(self):
        # Reset settings to verify fresh-install defaults
        SettingsStore.set_default_override_enabled(True)
        cfg = SettingsStore.load_style_config()
        self.assertTrue(cfg.retain_symbology)
        self.assertTrue(cfg.retain_labels)
        self.assertTrue(cfg.embed_in_db)
        self.assertTrue(cfg.save_qml)

        dlg_v = StyledVectorSaveAsDialog(self.parcels)
        self.assertTrue(dlg_v.chk_retain_symbology.isChecked())
        self.assertTrue(dlg_v.chk_retain_labels.isChecked())
        self.assertTrue(dlg_v.grp_style_options.isCollapsed())
        self.assertTrue(dlg_v.chk_embed_db.isChecked())
        self.assertTrue(dlg_v.chk_save_qml.isChecked())
        req_v = dlg_v.to_export_request()
        self.assertEqual(req_v.encoding, dlg_v.encoding())
        dlg_v.close()

        dlg_r = StyledRasterSaveAsDialog(self.dem)
        self.assertTrue(dlg_r.chk_retain_symbology.isChecked())
        self.assertTrue(dlg_r.grp_style_options.isCollapsed())
        self.assertTrue(dlg_r.chk_embed_db.isChecked())
        self.assertTrue(dlg_r.chk_save_qml.isChecked())
        req_r = dlg_r.to_export_request()
        self.assertFalse(req_r.rendered_mode)
        dlg_r.close()

        # Verify Global Native Dialog Interceptor & Clean Unload
        win = QMainWindow()
        layer_menu = win.menuBar().addMenu("Layer")
        orig_save = QAction("Save As...", win)
        layer_menu.addAction(orig_save)
        tv = QgsLayerTreeView()
        orig_provider = _OrigMenuProvider()
        tv.setMenuProvider(orig_provider)

        iface = _MockIface(tv, win, layer_menu, orig_save)
        iface.setActiveLayer(self.parcels)

        plugin = ExportWithStylePlugin(iface)
        plugin.initGui()
        self.assertIsNotNone(plugin._dlg_interceptor)

        # Plain native QgsVectorLayerSaveAsDialog (simulates right-click Export -> Save Features As...)
        native_vec_dlg = QgsVectorLayerSaveAsDialog(self.parcels)
        native_vec_dlg.show()
        QgsApplication.processEvents()
        self.assertTrue(native_vec_dlg.property("_ews_injected"))
        chk_v_sym = native_vec_dlg.findChild(QCheckBox, "mChkRetainSymbology")
        chk_v_lbl = native_vec_dlg.findChild(QCheckBox, "mChkRetainLabels")
        grp_v = native_vec_dlg.findChild(QgsCollapsibleGroupBox, "mStyleOptionsGroupBox")
        self.assertIsNotNone(chk_v_sym)
        self.assertIsNotNone(chk_v_lbl)
        self.assertIsNotNone(grp_v)
        self.assertTrue(chk_v_sym.isChecked())
        self.assertTrue(chk_v_lbl.isChecked())
        self.assertTrue(grp_v.isCollapsed())

        # Simulate native C++ export output + accepted signal -> post-export style application
        native_shp = str(self.exports_dir / "native_intercept_test.shp")
        for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qml"):
            p = str(Path(native_shp).with_suffix(ext))
            if os.path.exists(p):
                os.remove(p)

        from qgis.core import QgsCoordinateTransformContext
        opts = QgsVectorFileWriter.SaveVectorOptions()
        opts.driverName = "ESRI Shapefile"
        QgsVectorFileWriter.writeAsVectorFormatV3(
            self.parcels, native_shp, QgsCoordinateTransformContext(), opts
        )
        # Trigger accepted handler directly with native dialog's filename/format
        from qgis.PyQt.QtWidgets import QLineEdit
        ctrl = plugin._dlg_interceptor._controllers[id(native_vec_dlg)]
        from export_with_style.plugin import _PendingStyleJob
        job = _PendingStyleJob(
            source_layer_id=self.parcels.id(),
            is_raster=False,
            output_path=native_shp,
            driver_name="ESRI Shapefile",
            layer_name="",
            selected_attributes=None,
            rendered_mode=False,
            style_cfg=ctrl.to_style_config(),
            existing_layer_ids=set(QgsProject.instance().mapLayers().keys()),
            seen_task=True,
        )
        plugin._dlg_interceptor._finalize_job(job, native_shp)
        native_vec_dlg.close()

        reloaded_native = QgsVectorLayer(native_shp, "reloaded_native", "ogr")
        self.assertTrue(reloaded_native.isValid())
        self.assertIsInstance(reloaded_native.renderer(), QgsCategorizedSymbolRenderer)
        self.assertEqual(reloaded_native.renderer().classAttribute(), "land_use_c")
        self.assertTrue(reloaded_native.labelsEnabled())
        self.assertEqual(reloaded_native.labeling().settings().fieldName, "parcel_nam")
        del reloaded_native

        # Plain native QgsRasterLayerSaveAsDialog (simulates right-click Export -> Save As...)
        native_ras_dlg = QgsRasterLayerSaveAsDialog(
            self.dem, self.dem.dataProvider(), self.dem.extent(), self.dem.crs(), self.dem.crs()
        )
        native_ras_dlg.show()
        QgsApplication.processEvents()
        self.assertTrue(native_ras_dlg.property("_ews_injected"))
        chk_r_sym = native_ras_dlg.findChild(QCheckBox, "mChkRetainSymbology")
        self.assertIsNotNone(chk_r_sym)
        self.assertTrue(chk_r_sym.isChecked())
        native_ras_dlg.close()

        plugin.unload()
        self.assertIsNone(plugin._dlg_interceptor)

        # After unload, native dialogs must NOT be injected
        after_unload_dlg = QgsVectorLayerSaveAsDialog(self.parcels)
        after_unload_dlg.show()
        QgsApplication.processEvents()
        self.assertFalse(bool(after_unload_dlg.property("_ews_injected")))
        after_unload_dlg.close()

    def test_09_official_qgis_repo_package_metadata(self):
        import configparser
        pkg_dir = ROOT_DIR / "export_with_style"
        self.assertTrue((pkg_dir / "LICENSE").is_file())
        self.assertTrue((pkg_dir / "icons" / "icon.png").is_file())
        cp = configparser.ConfigParser()
        cp.read(str(pkg_dir / "metadata.txt"), encoding="utf-8")
        self.assertIn("general", cp)
        g = cp["general"]
        self.assertEqual(g["name"], "Export with Style")
        for req_key in ("qgisMinimumVersion", "description", "about", "version", "author", "email", "repository", "homepage", "tracker", "license", "icon"):
            self.assertTrue(g.get(req_key, "").strip(), f"Missing {req_key} in metadata.txt")

    def test_08_batch_export_mixed_layers_to_gpkg(self):
        batch_gpkg = str(self.exports_dir / "batch_bundle.gpkg")
        if os.path.exists(batch_gpkg):
            os.remove(batch_gpkg)
        dlg = BatchStyledExportDialog([self.parcels, self.stations, self.dem])
        dlg.rb_single_gpkg.setChecked(True)
        dlg.txt_dest.setText(batch_gpkg)
        count, errors = dlg.run_batch()
        self.assertEqual(errors, [])
        self.assertEqual(count, 3)

        v1 = QgsVectorLayer(f"{batch_gpkg}|layername=land_parcels", "v1", "ogr")
        self._assert_parcels_style_and_labels(v1)
        r1 = QgsRasterLayer(f"GPKG:{batch_gpkg}:dem_elevation", "r1")
        self.assertTrue(r1.isValid())
        self.assertIsInstance(r1.renderer(), QgsSingleBandPseudoColorRenderer)
        del v1, r1


if __name__ == "__main__":
    QgsApplication.setPrefixPath("C:/Program Files/QGIS 3.40.13/apps/qgis-ltr", True)
    qgs = QgsApplication([], True)
    qgs.initQgis()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestStyledExportPlus)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    qgs.exitQgis()
    sys.exit(0 if result.wasSuccessful() else 1)
