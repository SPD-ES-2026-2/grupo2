@echo off
rem Sobe o Elasticsearch e o RabbitMQ. Uso: infra\iniciar.bat [--kibana]
rem Depois, na raiz:  python -m src.aplicacao.servidor [--forcar]
setlocal
cd /d "%~dp0"
set KIBANA=0
:args
if "%~1"=="" goto fim_args
if /I "%~1"=="--kibana" set KIBANA=1
shift
goto args
:fim_args
docker compose version >nul 2>&1
if errorlevel 1 (set "DC=docker-compose") else (set "DC=docker compose")
if "%KIBANA%"=="1" (%DC% --profile kibana up -d elasticsearch rabbitmq kibana) else (%DC% up -d elasticsearch rabbitmq)
echo Aguardando o Elasticsearch ficar pronto...
set /a TENT=0
:espera
curl -fs http://localhost:9200 >nul 2>&1 && goto es_pronto
set /a TENT+=1
if %TENT% GEQ 60 (
  echo Tempo esgotado esperando o Elasticsearch.
  exit /b 1
)
timeout /t 2 >nul
goto espera
:es_pronto
echo Elasticsearch pronto em http://localhost:9200
echo Aguardando o RabbitMQ ficar pronto...
set /a TENT=0
:espera_rabbit
docker exec rabbitmq rabbitmq-diagnostics -q ping >nul 2>&1 && goto fim
set /a TENT+=1
if %TENT% GEQ 30 (
  echo Tempo esgotado esperando o RabbitMQ.
  exit /b 1
)
timeout /t 2 >nul
goto espera_rabbit
:fim
echo RabbitMQ pronto em amqp://localhost:5672
endlocal
