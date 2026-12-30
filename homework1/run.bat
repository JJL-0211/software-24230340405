@echo off
chcp 65001 >nul
setlocal EnableExtensions

cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
set "CLI_MODE=0"

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 Python，请先安装 Python 3.10 或以上版本并勾选 Add to PATH。
    if "%~1"=="" pause
    exit /b 1
)

if not "%~1"=="" set "CLI_MODE=1"
if /I "%~1"=="web" goto :run_web
if /I "%~1"=="cli" goto :run_cli
if /I "%~1"=="demo" goto :run_demo
if /I "%~1"=="test" goto :run_test
if /I "%~1"=="install" goto :install_deps

:menu
echo.
echo ============================================================
echo   Homework 1 : 智能代码审查助手 (Code Agent · 通义千问)
echo ============================================================
echo.
echo   [1] 启动网页版界面（推荐，自动打开浏览器 http://127.0.0.1:8001）
echo   [2] 启动命令行多轮对话（CLI 交互模式）
echo   [3] 一键演示：自动审查 examples\buggy_calculator.py 中的 Bug
echo   [4] 运行全部自动化测试（单元测试 + 通义千问真实联网测试）
echo   [5] 安装 Python 依赖（首次运行如果提示缺包请选此项）
echo   [0] 退出
echo.
set "choice="
set /p "choice=请输入选项数字并按回车 [默认 1]: "
if "%choice%"=="" set "choice=1"

if "%choice%"=="1" goto :run_web
if "%choice%"=="2" goto :run_cli
if "%choice%"=="3" goto :run_demo
if "%choice%"=="4" goto :run_test
if "%choice%"=="5" goto :install_deps
if "%choice%"=="0" exit /b 0

echo.
echo 无效选项，请重新输入。
pause
goto :menu

:run_web
echo.
echo 正在清理可能残留的 8001 端口旧进程并启动最新版 Code Agent...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8001 " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>nul
echo 网页地址: http://127.0.0.1:8001 （按 Ctrl+C 可停止服务）
echo.
start "" /b cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8001"
python -m code_agent.web
if "%CLI_MODE%"=="1" exit /b %errorlevel%
pause
goto :menu

:run_cli
echo.
echo 正在启动命令行多轮对话模式（输入 /exit 可退出）...
echo.
python -m code_agent.cli
if "%CLI_MODE%"=="1" exit /b %errorlevel%
pause
goto :menu

:run_demo
echo.
echo 正在运行一键演示：让 Code Agent 自动读取并审查 examples\buggy_calculator.py ...
echo.
python -m code_agent.cli -p "请读取并分析 examples/buggy_calculator.py，指出其中的所有 Bug 与安全隐患，并给出通俗易懂的修复建议。"
set "RC=%errorlevel%"
if "%CLI_MODE%"=="1" exit /b %RC%
echo.
pause
goto :menu

:run_test
echo.
echo 正在运行全部测试（pytest）...
echo.
python -m pytest -v
set "RC=%errorlevel%"
if "%CLI_MODE%"=="1" exit /b %RC%
echo.
pause
goto :menu

:install_deps
echo.
echo 正在安装依赖包（requirements.txt）...
echo.
python -m pip install -r requirements.txt
set "RC=%errorlevel%"
if "%CLI_MODE%"=="1" exit /b %RC%
echo.
pause
goto :menu
