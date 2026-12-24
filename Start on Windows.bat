@echo off
rem Starts Haul. The first start downloads what it needs into
rem %LOCALAPPDATA%\Haul. Nothing else on your computer is changed.
setlocal
title Haul
set "ROOT=%~dp0app"
set "BASE=%LOCALAPPDATA%\Haul"
set "SUM=acfde570451cfdb8689fa159a138ee805ba4e241c466432750302c86254b0984"
set "UV_PYTHON_INSTALL_DIR=%BASE%\python"
set "UV_CACHE_DIR=%BASE%\uv-cache"
set "UV_NO_CONFIG=1"
set "HAUL_UV=%BASE%\uv.exe"
set "PY=%BASE%\env\Scripts\python.exe"
set "SYS=%SystemRoot%\System32"

if exist "%ROOT%\app.py" goto unpacked
echo Unpack the ZIP first: right-click it, choose "Extract All", then start this file from the new folder.
goto stop

:unpacked
if not exist "%BASE%" mkdir "%BASE%"
if exist "%BASE%\env\ready-1" goto run
echo Setting up Haul. This happens once and needs a few minutes.
if exist "%HAUL_UV%" goto python

"%SYS%\curl.exe" -fsSL --retry 3 -o "%BASE%\uv.zip" "https://github.com/astral-sh/uv/releases/download/0.11.32/uv-x86_64-pc-windows-msvc.zip"
if errorlevel 1 goto offline
"%SYS%\certutil.exe" -hashfile "%BASE%\uv.zip" SHA256 | "%SYS%\findstr.exe" /i "%SUM%" >nul
if errorlevel 1 goto damaged
"%SYS%\tar.exe" -xf "%BASE%\uv.zip" -C "%BASE%" uv.exe
if errorlevel 1 goto damaged
del "%BASE%\uv.zip"

:python
if exist "%BASE%\env" rmdir /s /q "%BASE%\env"
"%HAUL_UV%" venv --quiet --managed-python --python cpython-3.13-windows-x86_64 "%BASE%\env"
if errorlevel 1 goto offline
"%HAUL_UV%" pip install --python "%PY%" -r "%ROOT%\requirements.txt"
if errorlevel 1 goto offline
echo ready> "%BASE%\env\ready-1"

:run
start "" /d "%ROOT%" "%BASE%\env\Scripts\pythonw.exe" "%ROOT%\app.py"
exit /b 0

:damaged
del "%BASE%\uv.zip" 2>nul
echo The downloaded installer is damaged, so it was not used. Start this file again.
goto stop
:offline
echo The download failed. Check your internet connection, then start this file again.
:stop
echo.
pause
exit /b 1
