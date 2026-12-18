@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PY=py -3"
where py.exe >nul 2>&1
if errorlevel 1 set "PY=python"
%PY% -X utf8 -B -c "import sys; sys.exit(sys.version_info < (3,9))"
if errorlevel 1 (
  echo Install Python 3.12 and reopen this file. See WINDOWS.md.
  goto failed
)
echo [1/3] Verifying all public tasks...
%PY% -X utf8 -B construction\build.py --check || goto failed
echo [2/3] Showing one public example...
%PY% -X utf8 -B construction\build.py --task P1-001 --side A --condition full || goto failed
echo [3/3] Testing local collection and resume with a synthetic reply...
%PY% -X utf8 -B -m unittest tests.test_windows_portability || goto failed
echo Offline checks passed. See WINDOWS.md for the next steps.
set "RESULT=0"
goto finish
:failed
echo Offline check failed. See WINDOWS.md.
set "RESULT=1"
:finish
popd
if /i not "%~1"=="--ci" pause
exit /b %RESULT%
