@echo off
rem Sobe o Elasticsearch. Uso: infra\iniciar.bat [--popular] [--kibana]
setlocal
cd /d "%~dp0"
set POPULAR=0
set KIBANA=0
:args
if "%~1"=="" goto fim_args
if /I "%~1"=="--popular" set POPULAR=1
if /I "%~1"=="--kibana" set KIBANA=1
shift
goto args
:fim_args
docker compose version >nul 2>&1
if errorlevel 1 (set "DC=docker-compose") else (set "DC=docker compose")
if "%KIBANA%"=="1" (%DC% --profile kibana up -d) else (%DC% up -d elasticsearch)
echo Aguardando o Elasticsearch ficar pronto...
set /a TENT=0
:espera
curl -fs http://localhost:9200 >nul 2>&1 && goto pronto
set /a TENT+=1
if %TENT% GEQ 60 (
  echo Tempo esgotado esperando o Elasticsearch.
  exit /b 1
)
timeout /t 2 >nul
goto espera
:pronto
echo Elasticsearch pronto em http://localhost:9200
if "%POPULAR%"=="1" (
  cd /d "%~dp0.."
  python -m src.integracao.integrador
)
endlocal
