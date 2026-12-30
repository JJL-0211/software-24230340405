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
if /I "%~1"=="demo-fix" goto :run_demo_fix
if /I "%~1"=="demo-se" goto :run_demo_se
if /I "%~1"=="test" goto :run_test
if /I "%~1"=="install" goto :install_deps

:menu
echo.
echo ============================================================
echo   Homework 2 : 多 Agent 代码协作工作流 (Workflow MVP · 通义千问)
echo ============================================================
echo.
echo   [1] 启动可视化流程图网页界面（推荐，自动打开 http://127.0.0.1:8002）
echo   [2] 一键演示：自动审查并修复 Bug 代码（examples\buggy_inventory.py）
echo   [3] 一键演示：从需求自动写代码 -^> 审查 -^> 修复 -^> 跑测试 -^> 写文档
echo   [4] 运行全部自动化测试（单元测试 + 通义千问真实联网测试）
echo   [5] 安装 Python 依赖（首次运行如果提示缺包请选此项）
echo   [0] 退出
echo.
set "choice="
set /p "choice=请输入选项数字并按回车 [默认 1]: "
if "%choice%"=="" set "choice=1"

if "%choice%"=="1" goto :run_web
if "%choice%"=="2" goto :run_demo_fix
if "%choice%"=="3" goto :run_demo_se
if "%choice%"=="4" goto :run_test
if "%choice%"=="5" goto :install_deps
if "%choice%"=="0" exit /b 0

echo.
echo 无效选项，请重新输入。
pause
goto :menu

:run_web
echo.
echo 正在清理可能残留的 8002 端口旧进程并启动最新版 Workflow 网页平台...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8002 " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>nul
echo 网页地址: http://127.0.0.1:8002 （按 Ctrl+C 可停止服务）
echo.
start "" /b cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8002"
python -m workflow_mvp.web
if "%CLI_MODE%"=="1" exit /b %errorlevel%
pause
goto :menu

:run_demo_fix
echo.
echo 正在运行一键演示：审查 -^> 修复 -^> 并行(自动测试 + 生成文档) ...
echo 目标文件: examples\buggy_inventory.py
echo.
python -m workflow_mvp.cli --file examples\buggy_inventory.py
set "RC=%errorlevel%"
if "%CLI_MODE%"=="1" exit /b %RC%
echo.
pause
goto :menu

:run_demo_se
echo.
echo 正在运行全流程演示（编码 -^> 审查 -^> 修复 -^> 并行测试与文档）...
echo.
set "user_task="
if "%CLI_MODE%"=="0" set /p "user_task=请输入你想实现的 Python 小模块需求（直接回车使用默认银行账户示例）: "
if "%user_task%"=="" (
    python -m workflow_mvp.cli --module-name bank_account
) else (
    python -m workflow_mvp.cli --module-name custom_module --task "%user_task%"
)
set "RC=%errorlevel%"
if "%CLI_MODE%"=="1" exit /b %RC%
echo.
pause
goto :menu

:run_test
echo.
echo 正在运行全部测试（pytest，包含真实多 Agent 联网测试，约需 2-3 分钟）...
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
