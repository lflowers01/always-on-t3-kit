@echo off
setlocal
set "PYEXE=python"
where python >nul 2>&1 || set "PYEXE=py -3"
%PYEXE% -B "%~dp0..\isolated_agy.py" %*
exit /b %ERRORLEVEL%
