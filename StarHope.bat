@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul 2>&1
cd /d "%~dp0"

if exist "StarHope-Portable.zip" goto upgrade
goto choose_mode

:upgrade
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\upgrade_portable.ps1"
if errorlevel 1 goto upgrade_failed
goto choose_mode

:upgrade_failed
if "%STARHOPE_NO_PAUSE%"=="1" exit /b 1
pause
exit /b 1

:choose_mode
if not exist "main.py" goto missing_main
if exist "runtime" goto use_runtime
if exist "RELEASE-MANIFEST.json" goto use_release
goto use_source

:use_runtime
if not exist "runtime\win-x64\python\python.exe" goto missing_runtime
set "STARHOPE_PORTABLE_RUNTIME=1"
"%~dp0runtime\win-x64\python\python.exe" -B -m scripts.portable_launcher %*
goto launcher_result

:use_release
if not exist "python\python.exe" goto missing_legacy_runtime
goto use_portable

:use_portable
set "MISSING_DLL="
for %%d in (msvcp140.dll vcruntime140.dll vcruntime140_1.dll) do if not exist "python\%%d" set "MISSING_DLL=%%d"
if defined MISSING_DLL goto missing_dll
set "PYTHON_EXE=%CD%\python\python.exe"
"%PYTHON_EXE%" -c "import sys;raise SystemExit(0 if sys.version_info[:2] == (3,14) else 1)" >nul 2>&1
if errorlevel 1 goto unsupported_portable_python
set "STARHOPE_PORTABLE_RUNTIME=1"
goto launch

:use_source
set "STARHOPE_PORTABLE_RUNTIME="
if exist ".venv\Scripts\python.exe" goto use_uv_venv
if exist "venv\Scripts\python.exe" goto use_source_venv
if not exist "python\python.exe" goto find_source_python
set "MISSING_DLL="
for %%d in (msvcp140.dll vcruntime140.dll vcruntime140_1.dll) do if not exist "python\%%d" set "MISSING_DLL=%%d"
if not defined MISSING_DLL goto use_portable

:find_source_python
set "BOOTSTRAP_CMD="
where python >nul 2>&1
if errorlevel 1 goto try_python3
python -c "import sys;raise SystemExit(0 if sys.version_info[:2] == (3,14) else 1)" >nul 2>&1
if errorlevel 1 goto try_python3
set "BOOTSTRAP_CMD=python"
goto create_source_venv

:try_python3
where python3 >nul 2>&1
if errorlevel 1 goto try_py
python3 -c "import sys;raise SystemExit(0 if sys.version_info[:2] == (3,14) else 1)" >nul 2>&1
if errorlevel 1 goto try_py
set "BOOTSTRAP_CMD=python3"
goto create_source_venv

:try_py
where py >nul 2>&1
if errorlevel 1 goto missing_source_python
py -3.14 -c "import sys;raise SystemExit(0 if sys.version_info[:2] == (3,14) else 1)" >nul 2>&1
if errorlevel 1 goto missing_source_python
set "BOOTSTRAP_CMD=py -3.14"

:create_source_venv
%BOOTSTRAP_CMD% -B -m scripts.windows_launcher --check-write-access
if errorlevel 1 goto bootstrap_error
echo [setup] Creating the project Python environment...
%BOOTSTRAP_CMD% -m venv "%CD%\venv"
if errorlevel 1 goto source_venv_failed
goto use_source_venv

:use_uv_venv
set "PYTHON_EXE=%CD%\.venv\Scripts\python.exe"
goto check_source_version

:use_source_venv
set "PYTHON_EXE=%CD%\venv\Scripts\python.exe"
:check_source_version
"%PYTHON_EXE%" -c "import sys;raise SystemExit(0 if sys.version_info[:2] == (3,14) else 1)" >nul 2>&1
if errorlevel 1 goto unsupported_source_python

:launch
"%PYTHON_EXE%" -B -m scripts.windows_launcher %*
:launcher_result
set "LAUNCHER_EXIT=%ERRORLEVEL%"
if "%LAUNCHER_EXIT%"=="0" goto launcher_done
if "%STARHOPE_NO_PAUSE%"=="1" goto launcher_done
pause

:launcher_done
exit /b %LAUNCHER_EXIT%

:missing_main
echo [E_PROJECT_ROOT] main.py was not found beside this launcher.
echo Extract or clone the complete StarHope project before running this file.
goto bootstrap_error

:missing_runtime
echo [E_RUNTIME] runtime\win-x64\python\python.exe is missing.
echo Extract the complete StarHope portable package before running this file.
goto bootstrap_error

:missing_legacy_runtime
echo [E_RUNTIME] The embedded python\python.exe runtime is missing.
echo Use the complete StarHope-Windows-x64.zip package.
goto bootstrap_error

:missing_dll
echo [E_RUNTIME_DLL] Missing python\%MISSING_DLL%.
echo Copy every file from the complete Windows package over this folder.
goto bootstrap_error

:unsupported_portable_python
echo [E_PYTHON_VERSION] The embedded Python runtime cannot run or is unsupported.
goto bootstrap_error

:missing_source_python
echo [E_SOURCE_PYTHON] Python 3.14 was not found.
echo Install Python from python.org, then run this launcher again.
goto bootstrap_error

:source_venv_failed
echo [E_SOURCE_VENV] The project Python environment could not be created.
goto bootstrap_error

:unsupported_source_python
echo [E_SOURCE_PYTHON_VERSION] The selected .venv or venv requires Python 3.14.
echo Preserve the old environment before rebuilding it with Python 3.14.

:bootstrap_error
if "%STARHOPE_NO_PAUSE%"=="1" exit /b 1
pause
exit /b 1
