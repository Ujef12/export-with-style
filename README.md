# Export with Style — QGIS Plugin

A lightweight QGIS 3 plugin that adds native **Retain Symbology & Color** and **Retain Labels** checkboxes directly inside QGIS's default **Export (Save Features As... / Save As...)** panel across all vector and raster formats.

## Key Features

- **Native Default Export Integration**: Installing and enabling the plugin automatically augments **Right-click Layer → Export → Save Features As... / Save As...** and **Layer → Save As...** with native checkboxes — no separate workflow required.
- **Universal Compatibility (No Plugin Required to View)**:
  - **GeoPackage (`.gpkg`) & SpatiaLite (`.sqlite`)**: Embeds symbology, color ramps, opacity, and labels directly inside the database (`layer_styles`), so a single `.gpkg` file preserves everything in any QGIS installation.
  - **Shapefile, GeoJSON, FlatGeobuf, KML, GeoTIFF, IMG, etc.**: Writes standard `.qml` sidecars (auto-loaded by any QGIS installation, even without this plugin) and automatically remaps Shapefile 10-character DBF-truncated field names in `.qml`.
  - **Rendered Raster Option**: Supports both lossless Raw Data + QML/GPKG style and baked RGB/RGBA Rendered Image export.
- **Clean Collapsible Options**: Advanced choices (`Embed in GeoPackage / SpatiaLite`, `Save QGIS style (.qml)`, `Also save .sld`) stay tucked inside a collapsed `Style options` section.
- **Batch Export**: Export multiple layers at once via **Plugins → Export with Style → Batch Export Layers with Style...**.

## Installing Locally

- **From ZIP in QGIS**: **Plugins → Manage and Install Plugins... → Install from ZIP** → select `export_with_style.zip`.
- **Via PowerShell**: Run `.\install_plugin.ps1`, then restart QGIS and enable **Export with Style**.

## Uploading to Official QGIS Plugin Repository (`plugins.qgis.org`)

Before uploading `export_with_style.zip` to `https://plugins.qgis.org`:
1. Edit `export_with_style/metadata.txt` to replace `author`, `email`, `homepage`, `repository`, and `tracker` with your real details and public GitHub/GitLab URL.
2. Rebuild `export_with_style.zip` (excluding `__pycache__`).
3. Log in to `https://plugins.qgis.org` with an OSGeo account and upload `export_with_style.zip`.

## Running Tests

```powershell
& "C:\Program Files\QGIS 3.40.13\bin\python-qgis-ltr.bat" "tests\run_tests.py"
```
