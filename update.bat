@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================================
echo   PromptBeast / Script Beanie - One-Click GitHub Updater
echo ============================================================
echo.

set "REPO_URL=https://github.com/mianshahid-official/master-promptbeast"
set "ZIP_URL=https://github.com/mianshahid-official/master-promptbeast/archive/refs/heads/main.zip"

:: Check if this folder is a git repo and git is available
if exist ".git" (
    where git >nul 2>nul
    if !errorlevel! equ 0 (
        echo [1/2] Git repository detected. Fetching latest updates from GitHub...
        git fetch origin main
        if !errorlevel! neq 0 (
            echo [WARN] Git fetch failed. Falling back to direct GitHub ZIP download...
            goto :zip_update
        )
        echo [2/2] Updating local tracked files to origin/main...
        echo       ^(Preserving local API keys, user_settings.json, and projects/^)
        git reset --hard origin/main
        if !errorlevel! neq 0 (
            echo [ERROR] Git reset failed.
            pause
            exit /b 1
        )
        echo.
        echo [OK] Local files updated cleanly from GitHub ^(git^)!
        pause
        exit /b 0
    )
)

:zip_update
echo [1/3] Downloading latest release archive from GitHub...
set "TMP_DIR=%TEMP%\promptbeast_update_%RANDOM%"
set "ZIP_FILE=%TMP_DIR%\main.zip"
mkdir "%TMP_DIR%" >nul 2>nul

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ProgressPreference = 'SilentlyContinue'; Invoke-WebRequest -Uri '%ZIP_URL%' -OutFile '%ZIP_FILE%' -UseBasicParsing"
if not exist "%ZIP_FILE%" (
    echo [ERROR] Failed to download %ZIP_URL%. Check your internet connection.
    rmdir /s /q "%TMP_DIR%" >nul 2>nul
    pause
    exit /b 1
)

echo [2/3] Extracting archive...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ProgressPreference = 'SilentlyContinue'; Expand-Archive -Path '%ZIP_FILE%' -DestinationPath '%TMP_DIR%\extracted' -Force"
if not exist "%TMP_DIR%\extracted\master-promptbeast-main" (
    echo [ERROR] Failed to extract archive.
    rmdir /s /q "%TMP_DIR%" >nul 2>nul
    pause
    exit /b 1
)

echo [3/3] Updating files ^(preserving local API keys, settings, and projects^)...
robocopy "%TMP_DIR%\extracted\master-promptbeast-main" "%CD%" /E /XD ".git" ".venv" "venv" "projects" "__pycache__" /XF "groq api.txt" "gemini api.txt" "user_settings.json" ".env" /NFL /NDL /NJH /NJS /NC /NS
set "RC=!errorlevel!"

rmdir /s /q "%TMP_DIR%" >nul 2>nul

:: robocopy exit codes 0-7 indicate success
if !RC! leq 7 (
    echo.
    echo [OK] All application files updated cleanly from GitHub!
    pause
    exit /b 0
) else (
    echo.
    echo [ERROR] File copy finished with robocopy code !RC!.
    pause
    exit /b 1
)
