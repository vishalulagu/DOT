@echo off
setlocal EnableExtensions EnableDelayedExpansion

pushd "%~dp0" || exit /b 1

echo ============================================================
echo   DOT - Automated Windows Setup
echo ============================================================
echo.

call :ensure_uv
if errorlevel 1 (
    echo.
    echo [ERROR] Could not install or locate uv.
    echo         Install manually from https://docs.astral.sh/uv/getting-started/installation/
    goto :fail
)

for /f "delims=" %%V in ('uv --version 2^>nul') do set "UV_VER=%%V"
echo [OK] Found !UV_VER!
echo.

echo [1/2] Installing Python 3.12 (if needed) and syncing dependencies...
call uv sync
if errorlevel 1 (
    echo.
    echo [ERROR] "uv sync" failed. Check your internet connection and retry.
    goto :fail
)

echo.
echo [2/2] Verifying DOT installation...
call uv run python -c "import dot; print('[OK] DOT environment is ready.')"
if errorlevel 1 (
    echo.
    echo [ERROR] Verification failed.
    goto :fail
)

echo.
echo ============================================================
echo   Setup Complete
echo ============================================================
echo   Launch DOT with:
echo     uv run dot
echo.
echo   Or launch windowless:
echo     uv run pythonw src\dot\launch.pyw
echo ============================================================
echo.

call :maybe_pause "%~1"
popd
exit /b 0

:ensure_uv
where uv >nul 2>&1
if not errorlevel 1 exit /b 0

for %%D in (
    "%USERPROFILE%\.local\bin"
    "%USERPROFILE%\.cargo\bin"
    "%LOCALAPPDATA%\Programs\uv"
    "%LOCALAPPDATA%\Microsoft\WinGet\Links"
) do (
    if exist "%%~D\uv.exe" (
        set "PATH=%%~D;!PATH!"
        where uv >nul 2>&1
        if not errorlevel 1 exit /b 0
    )
)

echo [INFO] uv not found. Installing uv automatically...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
if errorlevel 1 (
    where winget >nul 2>&1
    if not errorlevel 1 (
        echo [INFO] PowerShell installer failed. Trying winget...
        winget install --id=astral-sh.uv -e --accept-source-agreements --accept-package-agreements
    )
)

set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\Programs\uv;%LOCALAPPDATA%\Microsoft\WinGet\Links;!PATH!"
where uv >nul 2>&1
if not errorlevel 1 exit /b 0

exit /b 1

:maybe_pause
if /i "%~1"=="--no-pause" exit /b 0
echo !cmdcmdline! | find /i """%~f0""" >nul 2>&1
if not errorlevel 1 pause
exit /b 0

:fail
call :maybe_pause "%~1"
popd
exit /b 1
