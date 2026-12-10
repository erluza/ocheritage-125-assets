@echo off
rem ============================================================
rem  OptiCraft Heritage 1.2.5 - Constructor de assets.pak (CLI)
rem  Igual que build_assets.bat pero sin ventana: deja los .pak
rem  en la carpeta salida\ junto a este archivo.
rem ============================================================
title OptiCraft Heritage 1.2.5 - Constructor de assets.pak (consola)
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
    pause
    exit /b 1
)

%PYEXE% "%~dp0build_assets_gui.py" --cli --out "%~dp0salida"
if errorlevel 1 (
    echo.
    echo El constructor termino con un error ^(codigo %errorlevel%^).
    pause
) else (
    echo.
    echo Listo: los .pak estan en la carpeta salida\.
    pause
)
endlocal
