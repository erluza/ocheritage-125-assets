@echo off
rem ============================================================
rem  OptiCraft Heritage 1.2.5 - Constructor de assets.pak
rem  Abre la ventana clasica (GUI). Necesita Python 3.9+ y ffmpeg.
rem ============================================================
title OptiCraft Heritage 1.2.5 - Constructor de assets.pak
cd /d "%~dp0"
setlocal

set "PYEXE="
where py >nul 2>nul
if %errorlevel%==0 set "PYEXE=py -3"
if not defined PYEXE (
    where python >nul 2>nul
    if %errorlevel%==0 set "PYEXE=python"
)
if not defined PYEXE (
    echo No se encontro Python en el PATH.
    echo Instala Python 3.9 o superior desde https://www.python.org/downloads/
    echo y volve a intentarlo.
    pause
    exit /b 1
)

%PYEXE% "%~dp0build_assets_gui.py" --gui
if errorlevel 1 (
    echo.
    echo El constructor termino con un error ^(codigo %errorlevel%^).
    echo Revisa el mensaje de arriba; tambien podes probar build_assets_cli.bat.
    pause
)
endlocal
