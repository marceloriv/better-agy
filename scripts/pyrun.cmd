: << 'CMDBLOCK'
@echo off
setlocal
set "PY_BIN="
set "PY_ARG="
if "%~1"=="" exit /b 1
if defined BETTER_AGY_PYTHON if not "%BETTER_AGY_PYTHON%"=="" if exist "%BETTER_AGY_PYTHON%" if not exist "%BETTER_AGY_PYTHON%\*" (
    "%BETTER_AGY_PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PY_BIN=%BETTER_AGY_PYTHON%"
)
set "DATA_DIR="
if defined BETTER_AGY_DATA_DIR set "DATA_DIR=%BETTER_AGY_DATA_DIR%"
if not defined DATA_DIR if defined PLUGIN_DATA set "DATA_DIR=%PLUGIN_DATA%"
set "CACHE_DIR=%LOCALAPPDATA%\better-agy"
if not defined LOCALAPPDATA set "CACHE_DIR=%USERPROFILE%\AppData\Local\better-agy"
if not defined DATA_DIR if exist "%CACHE_DIR%\plugin_data_dir" set /p DATA_DIR=<"%CACHE_DIR%\plugin_data_dir"
if not defined DATA_DIR set "DATA_DIR=%CACHE_DIR%"
set "PY_FILE_CAND="
if not defined PY_BIN if exist "%DATA_DIR%\python_path" set /p PY_FILE_CAND=<"%DATA_DIR%\python_path"
if not defined PY_BIN if defined PY_FILE_CAND if exist "%PY_FILE_CAND%" if not exist "%PY_FILE_CAND%\*" (
    "%PY_FILE_CAND%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PY_BIN=%PY_FILE_CAND%"
)
set "PY_CACHE_CAND="
if not defined PY_BIN if not defined BETTER_AGY_DATA_DIR if defined PLUGIN_DATA if exist "%CACHE_DIR%\python_path" set /p PY_CACHE_CAND=<"%CACHE_DIR%\python_path"
if not defined PY_BIN if defined PY_CACHE_CAND if exist "%PY_CACHE_CAND%" if not exist "%PY_CACHE_CAND%\*" (
    "%PY_CACHE_CAND%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PY_BIN=%PY_CACHE_CAND%"
)
if not defined PY_BIN if defined SystemRoot for /f "delims=" %%P in ('"%SystemRoot%\System32\where.exe" $PATH:python3 2^>nul') do if not defined PY_BIN if /i not "%%~dpP"=="%LOCALAPPDATA%\Microsoft\WindowsApps\" (
    "%%P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PY_BIN=%%P"
)
if not defined PY_BIN if defined SystemRoot for /f "delims=" %%P in ('"%SystemRoot%\System32\where.exe" $PATH:python 2^>nul') do if not defined PY_BIN if /i not "%%~dpP"=="%LOCALAPPDATA%\Microsoft\WindowsApps\" (
    "%%P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PY_BIN=%%P"
)
if not defined PY_BIN if defined SystemRoot for /f "delims=" %%P in ('"%SystemRoot%\System32\where.exe" $PATH:py 2^>nul') do if not defined PY_BIN (
    "%%P" -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && (set "PY_BIN=%%P" & set "PY_ARG=-3")
)
if not defined PY_BIN exit /b 1
if defined PY_ARG (
    "%PY_BIN%" %PY_ARG% "%~1" %2 %3 %4 %5 %6 %7 %8 %9
) else (
    "%PY_BIN%" "%~1" %2 %3 %4 %5 %6 %7 %8 %9
)
exit /b %ERRORLEVEL%
CMDBLOCK

set -eu
[ "$#" -ge 1 ] || exit 1
data_dir="${BETTER_AGY_DATA_DIR:-${PLUGIN_DATA:-}}"
cache_dir="${XDG_CACHE_HOME:-$HOME/.cache}/better-agy"
if [ -z "$data_dir" ] && [ -f "$cache_dir/plugin_data_dir" ]; then
  IFS= read -r data_dir < "$cache_dir/plugin_data_dir" || true
fi
[ -n "$data_dir" ] || data_dir="$cache_dir"
py_bin=""
check_py() {
  [ -n "${1:-}" ] && [ -f "$1" ] && [ -x "$1" ] && "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}
if [ -n "${BETTER_AGY_PYTHON:-}" ] && check_py "$BETTER_AGY_PYTHON"; then
  py_bin="$BETTER_AGY_PYTHON"
elif [ -f "$data_dir/python_path" ]; then
  IFS= read -r cand < "$data_dir/python_path" || true
  if check_py "$cand"; then py_bin="$cand"; fi
fi
if [ -z "$py_bin" ] && [ -z "${BETTER_AGY_DATA_DIR:-}" ] && [ -n "${PLUGIN_DATA:-}" ] && [ -f "$cache_dir/python_path" ]; then
  IFS= read -r cand < "$cache_dir/python_path" || true
  if check_py "$cand"; then py_bin="$cand"; fi
fi
if [ -z "$py_bin" ]; then
  for name in python3 python; do
    cand="$(command -v "$name" 2>/dev/null || true)"
    if check_py "$cand"; then py_bin="$cand"; break; fi
  done
fi
[ -n "$py_bin" ] || exit 1
exec "$py_bin" "$@"
