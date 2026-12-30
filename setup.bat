@echo off
rem HIKARI-D first-time setup: install dependencies (with dev/test extras) and run doctor
setlocal
chcp 65001 >nul 2>&1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"
where uv >nul 2>&1
if errorlevel 1 goto no_uv
echo [HIKARI-D] 依存関係をセットアップします: uv sync --extra dev
call uv sync --extra dev
if errorlevel 1 goto failed
echo.
echo [HIKARI-D] 状態を確認します...
".venv\Scripts\hikari.exe" doctor
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
    echo [HIKARI-D] セットアップは完了しましたが、doctor が終了コード %RC% を返しました。
    echo           data\*.json のエラーなど、上の表示を確認してください。
) else (
    echo セットアップ完了。hikari.bat をダブルクリックすると TUI が起動します。
)
if not defined HIKARI_NO_PAUSE pause
exit /b %RC%
:no_uv
echo [HIKARI-D] uv が見つかりません。https://docs.astral.sh/uv/ からインストールしてください。
if not defined HIKARI_NO_PAUSE pause
exit /b 1
:failed
echo [HIKARI-D] セットアップに失敗しました。
if not defined HIKARI_NO_PAUSE pause
exit /b 1
