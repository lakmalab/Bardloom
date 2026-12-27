@echo off
setlocal
cd /d "%~dp0"
echo.
echo  Building BardLoom for Windows. This takes a few minutes.
echo.
where python >nul 2>nul
if errorlevel 1 goto nopython
if not exist .venv-build python -m venv .venv-build
call .venv-build\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt pyinstaller
if errorlevel 1 goto fail
pyinstaller clapboard.spec --noconfirm
if errorlevel 1 goto fail
dist\Clapboard\Clapboard.exe --selftest
if errorlevel 1 goto fail
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" goto noinno
"%ISCC%" installer.iss
if errorlevel 1 goto fail
echo.
echo  Done. The installer is in the installer_out folder.
goto end
:noinno
echo.
echo  The program is built in the folder dist\Clapboard. Run Clapboard.exe there.
echo  To also make the installer, install Inno Setup 6 from https://jrsoftware.org/isdl.php and run this file again.
goto end
:nopython
echo  Python is not installed, or it is not on PATH. Install Python 3 and tick Add Python to PATH.
goto end
:fail
echo.
echo  Something went wrong. Copy the last lines above and send them to the developer.
:end
pause
