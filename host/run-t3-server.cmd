@echo off
setlocal EnableExtensions DisableDelayedExpansion

if not defined T3CODE_HOME set "T3CODE_HOME=%USERPROFILE%\.t3"
if not defined T3CODE_CLI_PATH set "T3CODE_CLI_PATH=%T3CODE_HOME%\bin\t3.cmd"
if not defined T3CODE_HOST set "T3CODE_HOST=127.0.0.1"
if not defined T3CODE_PORT set "T3CODE_PORT=3773"
if not defined T3CODE_LOG set "T3CODE_LOG=%T3CODE_HOME%\t3-server.log"

set "RESOLVED_T3_EXE=%T3CODE_EXE%"
if not defined RESOLVED_T3_EXE (
    for /d %%D in ("%T3CODE_HOME%\cli-*") do (
        for /d %%S in ("%%~fD\t3-*-win32-x64") do (
            if exist "%%~fS\t3.exe" set "RESOLVED_T3_EXE=%%~fS\t3.exe"
        )
    )
)
if not defined RESOLVED_T3_EXE (
    if exist "%T3CODE_CLI_PATH%" (
        set "RESOLVED_T3_EXE=%T3CODE_CLI_PATH%"
    ) else (
        set "RESOLVED_T3_EXE=t3"
    )
)

"%RESOLVED_T3_EXE%" serve --host "%T3CODE_HOST%" --port "%T3CODE_PORT%" --no-browser %T3CODE_EXTRA_ARGS% >> "%T3CODE_LOG%" 2>&1
