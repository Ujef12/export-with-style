@echo off
setlocal
set "SRC=%~dp0export_with_style"
set "DEST=%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\export_with_style"
set "LEGACY=%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\styled_export_plus"

if exist "%LEGACY%" rmdir /s /q "%LEGACY%"
if exist "%DEST%" rmdir /s /q "%DEST%"
xcopy "%SRC%" "%DEST%\" /E /I /Y /Q >nul
echo Installed Export with Style to: %DEST%
echo Restart QGIS and enable "Export with Style" in Plugins -^> Manage and Install Plugins.
pause
