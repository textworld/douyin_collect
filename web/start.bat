@echo off
REM 一键启动 douyin-collect web 服务（Windows）
REM 用法：start.bat            前台运行
REM       start.bat --bg       后台运行（默认）
REM       start.bat stop       停止后台服务
REM       start.bat status     查看状态
REM       start.bat dev        开发模式

setlocal

set SCRIPT_DIR=%~dp0
set PYTHON_BIN=python

REM 让 ANSI 转义码在 cmd 里显示（win10+）
for /F "tokens=*" %%i in ('"prompt $E | cmd"') do set "ESC=%%i"
set GREEN=%ESC%[0;32m
set YELLOW=%ESC%[1;33m
set RED=%ESC%[0;31m
set CYAN=%ESC%[0;36m
set NC=%ESC%[0m

set ARG=%1
if "%ARG%"=="" set ARG=--bg
if "%ARG%"=="-h" goto :help
if "%ARG%"=="--help" goto :help
if "%ARG%"=="stop" (
    echo %YELLOW%[!]%NC% 调用 python run.py stop
    "%PYTHON_BIN%" "%SCRIPT_DIR%run.py" stop
    goto :eof
)
if "%ARG%"=="status" (
    "%PYTHON_BIN%" "%SCRIPT_DIR%run.py" status
    goto :eof
)
if "%ARG%"=="dev" (
    "%PYTHON_BIN%" "%SCRIPT_DIR%run.py" dev
    goto :eof
)

REM 否则作为 start
"%PYTHON_BIN%" "%SCRIPT_DIR%run.py" start %ARG% %2 %3
goto :eof

:help
echo 用法：start.bat [start^|--bg^|stop^|status^|dev]
exit /b 0