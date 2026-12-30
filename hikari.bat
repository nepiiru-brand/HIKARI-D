@echo off
rem HIKARI-D launcher for cmd.exe
rem   Double-click           : TUI + in-process REST/MCP server
rem   With arguments         : any hikari command (e.g. hikari.bat serve --port 9000)
setlocal
chcp 65001 >nul 2>&1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"
set "EXE=%~dp0.venv\Scripts\hikari.exe"
if exist "%EXE%" goto run
where uv >nul 2>&1
if errorlevel 1 goto no_uv
echo [HIKARI-D] 初回セットアップ: uv sync を実行します...
call uv sync
if errorlevel 1 goto failed
:run
if not exist "%EXE%" goto failed
"%EXE%" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo [HIKARI-D] 終了コード %RC% で終了しました。
    if not defined HIKARI_NO_PAUSE pause
)
exit /b %RC%
:no_uv
echo [HIKARI-D] .venv が見つからず、uv コマンドも見つかりません。
echo           https://docs.astral.sh/uv/ から uv をインストールしてから再実行してください。
if not defined HIKARI_NO_PAUSE pause
exit /b 1
:failed
echo [HIKARI-D] セットアップまたは起動に失敗しました。
if not defined HIKARI_NO_PAUSE pause
exit /b 1
