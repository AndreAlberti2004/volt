@echo off
setlocal EnableExtensions DisableDelayedExpansion
title VOLT
cd /d "%~dp0"

rem VOLT 4 launcher. volt.py uses only the Python standard library, so ANY working Python 3.8+ is fine.
rem Each candidate is tested for real (tiny import test) and the first that passes is used. It NEVER runs pip.
rem Administrator rights are requested by volt.py itself (one UAC prompt, correct quoting); this file does not elevate.
rem To force a specific python: set VOLT_PYTHON=C:\path\python.exe before running this file.

rem The probe arms a 20 s self-destruct timer first, so a python that hangs inside an import cannot freeze this file.
set "PROBE=import threading,os;t=threading.Timer(20,os._exit,[9]);t.daemon=True;t.start();import sys,ctypes,ctypes.wintypes,json,zlib,zipfile,winreg,socket,select,hashlib,secrets,subprocess,urllib.parse,http.server,http.client;assert sys.version_info[:2]>=(3,8);print('VOLT_OK')"
set "PY="

if not defined VOLT_PYTHON goto :after_override
set "VOLT_PY_OVR=%VOLT_PYTHON:"=%"
call :try "%VOLT_PY_OVR%"
:after_override

rem 1) Anaconda / Miniconda / Miniforge base first (your usual python)
for %%P in ("%USERPROFILE%\anaconda3" "%USERPROFILE%\miniconda3" "%USERPROFILE%\miniforge3" "%LOCALAPPDATA%\anaconda3" "%LOCALAPPDATA%\miniconda3" "%ProgramData%\anaconda3" "%ProgramData%\miniconda3" "%ProgramData%\miniforge3") do call :try "%%~P\python.exe"

rem 2) python.org per-user and all-users installs (folder order, not newest first)
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python3*" "%SystemDrive%\Python3*") do call :try "%%~D\python.exe"

rem 3) the py launcher (a Microsoft Store python it reports is skipped too)
if not defined PY for /f "delims=" %%E in ('py -3 -c "import sys;print(sys.executable)" 2^>nul ^| findstr /v /i "WindowsApps"') do call :try "%%E"

rem 4) anything on PATH, skipping the Microsoft Store alias stubs in WindowsApps
if not defined PY for /f "delims=" %%E in ('where python 2^>nul ^| findstr /v /i "WindowsApps"') do call :try "%%E"

if not defined PY goto :nopython

echo VOLT: usando "%PY%"
"%PY%" -I "%~dp0volt.py" --launcher "%~nx0" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :failed
exit /b 0

:failed
echo.
echo VOLT terminou com erro %RC%. Detalhes em volt_data\logs\volt.log
echo Se pedir ajuda ao Claude, rode RELATORIO.bat e mande o arquivo .zip gerado.
echo.
pause
exit /b %RC%

:try
if defined PY exit /b 0
if not exist "%~1" exit /b 0
for /f "delims=" %%R in ('call "%~1" -I -c "%PROBE%" 2^>nul') do if "%%R"=="VOLT_OK" set "PY=%~1"
exit /b 0

:nopython
echo.
echo Nao achei nenhum Python 3.8+ que funcione neste PC.
echo Abra o MANUAL.html, secao Python. Nada foi instalado nem alterado.
echo.
pause
exit /b 1
