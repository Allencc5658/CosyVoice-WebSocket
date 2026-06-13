@echo off
chcp 65001 >nul
REM CosyVoice WebSocket 服务启动脚本 (Windows版本)
REM Copyright (c) 2024

setlocal enabledelayedexpansion

REM 获取脚本目录的绝对路径
set SCRIPT_DIR=%~dp0
cd /d "%SCRIPT_DIR%"

REM 设置主项目目录路径（上3级目录）
if not "%COSYVOICE_ROOT%"=="" (
    set PROJECT_DIR=%COSYVOICE_ROOT%
) else (
    set PROJECT_DIR=%SCRIPT_DIR%..\..\..\
)
pushd "%PROJECT_DIR%"
set PROJECT_DIR=%CD%\
popd

REM 默认参数 - 使用绝对路径
set DEFAULT_HOST=0.0.0.0
set DEFAULT_PORT=8765
set DEFAULT_MODEL_DIR=%PROJECT_DIR%pretrained_models\CosyVoice2-0.5B
set DEFAULT_MAX_CONNECTIONS=10

REM 设置参数
if "%HOST%"=="" set HOST=%DEFAULT_HOST%
if "%PORT%"=="" set PORT=%DEFAULT_PORT%
if "%MODEL_DIR%"=="" set MODEL_DIR=%DEFAULT_MODEL_DIR%
if "%MAX_CONNECTIONS%"=="" set MAX_CONNECTIONS=%DEFAULT_MAX_CONNECTIONS%

REM 颜色定义（在某些Windows终端中可能不支持）
set INFO_PREFIX=[INFO]
set SUCCESS_PREFIX=[SUCCESS]
set WARNING_PREFIX=[WARNING]
set ERROR_PREFIX=[ERROR]

:MAIN
echo CosyVoice WebSocket server launcher (Windows)
echo ==================================================

REM 解析命令行参数
if "%1"=="" goto CHECK_ENV
if "%1"=="--help" goto SHOW_HELP
if "%1"=="-h" goto SHOW_HELP
if "%1"=="--check-env" goto CHECK_ENV_ONLY
if "%1"=="--download-model" goto DOWNLOAD_MODEL

REM 处理参数
:PARSE_ARGS
if "%1"=="" goto CHECK_ENV
if "%1"=="-H" (
    set HOST=%2
    shift
    shift
    goto PARSE_ARGS
)
if "%1"=="--host" (
    set HOST=%2
    shift
    shift
    goto PARSE_ARGS
)
if "%1"=="-p" (
    set PORT=%2
    shift
    shift
    goto PARSE_ARGS
)
if "%1"=="--port" (
    set PORT=%2
    shift
    shift
    goto PARSE_ARGS
)
if "%1"=="-m" (
    set MODEL_DIR=%2
    shift
    shift
    goto PARSE_ARGS
)
if "%1"=="--model-dir" (
    set MODEL_DIR=%2
    shift
    shift
    goto PARSE_ARGS
)
if "%1"=="-c" (
    set MAX_CONNECTIONS=%2
    shift
    shift
    goto PARSE_ARGS
)
if "%1"=="--max-connections" (
    set MAX_CONNECTIONS=%2
    shift
    shift
    goto PARSE_ARGS
)

echo %ERROR_PREFIX% Unknown argument: %1
goto SHOW_HELP

:SHOW_HELP
echo CosyVoice WebSocket Server launcher for Windows
echo.
echo Usage: %0 [options]
echo.
echo Options:
echo   -h, --help              Show this help message
echo   -H, --host HOST         Host address, default: %DEFAULT_HOST%
echo   -p, --port PORT         Server port, default: %DEFAULT_PORT%
echo   -m, --model-dir DIR     Model directory, default: %DEFAULT_MODEL_DIR%
echo   -c, --max-connections N Max active connections, default: %DEFAULT_MAX_CONNECTIONS%
echo   --check-env             Check environment only
echo   --download-model        Download CosyVoice2-0.5B model
echo.
echo Environment variables:
echo   COSYVOICE_ROOT          CosyVoice project root
echo   HOST                    Same as --host
echo   PORT                    Same as --port
echo   MODEL_DIR               Same as --model-dir
echo   MAX_CONNECTIONS         Same as --max-connections
echo.
echo Examples:
echo   %0
echo   %0 -p 9000 -m pretrained_models\CosyVoice-300M
echo   set HOST=127.0.0.1 ^& set PORT=8080 ^& %0
goto END

:CHECK_ENV
echo %INFO_PREFIX% Checking Python environment...

REM 检查Python是否安装
python --version >nul 2>&1
if errorlevel 1 (
    echo %ERROR_PREFIX% Python is not installed or not in PATH
    goto END_ERROR
)

REM 获取Python版本
for /f "tokens=2" %%i in ('python --version 2^>^&1') do set PYTHON_VERSION=%%i
echo %INFO_PREFIX% Python version: %PYTHON_VERSION%

REM 检查Python版本（简单检查）
python -c "import sys; exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 (
    echo %ERROR_PREFIX% Python 3.10 or newer is required
    goto END_ERROR
)

echo %INFO_PREFIX% Checking required Python packages...

REM 检查必要包
set MISSING_PACKAGES=
python -c "import torch" >nul 2>&1
if errorlevel 1 set MISSING_PACKAGES=%MISSING_PACKAGES% torch

python -c "import numpy" >nul 2>&1
if errorlevel 1 set MISSING_PACKAGES=%MISSING_PACKAGES% numpy

python -c "import websockets" >nul 2>&1
if errorlevel 1 set MISSING_PACKAGES=%MISSING_PACKAGES% websockets

python -c "import asyncio" >nul 2>&1
if errorlevel 1 set MISSING_PACKAGES=%MISSING_PACKAGES% asyncio

if not "%MISSING_PACKAGES%"=="" (
    echo %ERROR_PREFIX% Missing Python packages:%MISSING_PACKAGES%
    echo %INFO_PREFIX% Install them with:
    echo pip install%MISSING_PACKAGES%
    goto END_ERROR
)

echo %SUCCESS_PREFIX% Python environment check passed

REM 检查CUDA
echo %INFO_PREFIX% Checking CUDA environment...

nvidia-smi >nul 2>&1
if errorlevel 1 (
    echo %WARNING_PREFIX% NVIDIA GPU not detected, CPU mode will be used
) else (
    echo %INFO_PREFIX% NVIDIA GPU detected
    python -c "import torch; print('CUDA_OK' if torch.cuda.is_available() else 'CUDA_NO')" 2>nul | findstr "CUDA_OK" >nul
    if errorlevel 1 (
        echo %WARNING_PREFIX% CUDA is unavailable, CPU mode will be used
    ) else (
        for /f %%i in ('python -c "import torch; print(torch.cuda.device_count())"') do set GPU_COUNT=%%i
        echo %SUCCESS_PREFIX% Detected !GPU_COUNT! CUDA device(s)
    )
)

REM 检查模型文件
echo %INFO_PREFIX% Checking model files...

if not exist "%MODEL_DIR%" (
    echo %ERROR_PREFIX% Model directory does not exist: %MODEL_DIR%
    echo %INFO_PREFIX% Run '%0 --download-model' to download the model
    goto END_ERROR
)

if exist "%MODEL_DIR%\cosyvoice2.yaml" (
    echo %SUCCESS_PREFIX% CosyVoice2 model detected
) else if exist "%MODEL_DIR%\cosyvoice.yaml" (
    echo %SUCCESS_PREFIX% CosyVoice model detected
) else (
    echo %ERROR_PREFIX% Model config file not found
    goto END_ERROR
)

goto START_SERVER

:CHECK_ENV_ONLY
call :CHECK_ENV
echo %SUCCESS_PREFIX% Environment check complete
goto END

:DOWNLOAD_MODEL
echo %INFO_PREFIX% Downloading CosyVoice model...

python -c "import modelscope" >nul 2>&1
if errorlevel 1 (
    echo %ERROR_PREFIX% The modelscope package is required
    echo %INFO_PREFIX% Run: pip install modelscope
    goto END_ERROR
)

if not exist "%PROJECT_DIR%pretrained_models" mkdir "%PROJECT_DIR%pretrained_models"

echo %INFO_PREFIX% Downloading CosyVoice2-0.5B model...
python -c "from modelscope import snapshot_download; snapshot_download('iic/CosyVoice2-0.5B', local_dir='%PROJECT_DIR%pretrained_models\\CosyVoice2-0.5B')"
if errorlevel 1 (
    echo %ERROR_PREFIX% Model download failed
    goto END_ERROR
)

echo %SUCCESS_PREFIX% Model download complete
goto END

:START_SERVER
echo %INFO_PREFIX% Starting CosyVoice WebSocket server...
echo %INFO_PREFIX% Server URI: ws://%HOST%:%PORT%
echo %INFO_PREFIX% Model directory: %MODEL_DIR%
echo %INFO_PREFIX% Max connections: %MAX_CONNECTIONS%

REM 检查端口是否被占用（Windows版本较简单）
netstat -an | findstr ":%PORT% " >nul 2>&1
if not errorlevel 1 (
    echo %ERROR_PREFIX% Port %PORT% is already in use
    goto END_ERROR
)

echo %SUCCESS_PREFIX% Server starting...

REM 启动Python服务器
set COSYVOICE_ROOT=%PROJECT_DIR%
python server.py --host %HOST% --port %PORT% --model_dir "%MODEL_DIR%" --max_connections %MAX_CONNECTIONS%
goto END

:END_ERROR
echo.
echo Startup failed. Check the error messages above.
exit /b 1

:END
echo.
echo Done.
exit /b 0
