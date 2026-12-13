@echo off
REM Startup script for MAESTRO backend on Windows
REM This script runs database migrations before starting the FastAPI server

echo 🚀 Starting MAESTRO Backend...

REM Run database migrations
echo 📊 Running database migrations...
python -m database.run_migrations

REM Check if migrations were successful
if errorlevel 1 (
    echo ❌ Database migrations failed!
    exit /b 1
) else (
    echo ✅ Database migrations completed successfully!
)

REM Start the FastAPI server
echo 🌐 Starting FastAPI server...
REM Convert LOG_LEVEL to lowercase for uvicorn
for /f "tokens=*" %%i in ('echo %LOG_LEVEL% ^| powershell -Command "$input = Read-Host; $input.ToLower()"') do set UVICORN_LOG_LEVEL=%%i
if "%UVICORN_LOG_LEVEL%"=="" set UVICORN_LOG_LEVEL=error

REM Auto-reload is development only; opt in with UVICORN_RELOAD=true
set RELOAD_ARG=
if /i "%UVICORN_RELOAD%"=="true" set RELOAD_ARG=--reload --reload-dir api --reload-dir services --reload-dir ai_researcher --reload-dir database --reload-dir auth --reload-dir config --reload-dir utils

uvicorn main:app --host 0.0.0.0 --port 8000 %RELOAD_ARG% --log-level %UVICORN_LOG_LEVEL% 