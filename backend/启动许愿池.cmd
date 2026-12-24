@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "WISH_POOL_PYTHON="
for /d %%R in ("%ProgramFiles%\WindowsApps\OpenAI.CodexPrimaryRuntime.*_x64__3k8sg7r9htsxt") do (
    if exist "%%~fR\dependencies\python\python.exe" (
        set "WISH_POOL_PYTHON=%%~fR\dependencies\python\python.exe"
    )
)

echo Site:  http://127.0.0.1:8775/
echo Admin: http://127.0.0.1:8775/admin
echo Press Ctrl+C to stop the server.
if defined WISH_POOL_PYTHON (
    "%WISH_POOL_PYTHON%" -u server.py --port 8775
) else (
    py -3 -u server.py --port 8775
)
set "WISH_POOL_EXIT=%ERRORLEVEL%"
popd
if not "%WISH_POOL_EXIT%"=="0" pause
exit /b %WISH_POOL_EXIT%
