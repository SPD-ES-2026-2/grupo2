#!/usr/bin/env bash
# Sobe o Elasticsearch. Uso (de qualquer pasta):
#   infra/iniciar.sh              -> só levanta o container
#   infra/iniciar.sh --popular    -> levanta e já roda o integrador (relacional -> elastic)
#   infra/iniciar.sh --kibana     -> levanta também o Kibana (http://localhost:5601)
set -euo pipefail
cd "$(dirname "$0")"

# [E2 T2.1 CA11] A opção `--popular` (rodar o integrador depois de subir o Elasticsearch) DEIXA DE EXISTIR: a carga inicial passa a ser feita pelo servidor, uma vez, quando o índice é criado
# (`python -m src.aplicacao.servidor`). Remova `--popular`, a variável POPULAR e o bloco que chama `src.integracao.integrador`, e atualize o cabeçalho de uso. REF-A: infra/iniciar.sh.
# O script termina quando Elasticsearch E RabbitMQ respondem (no REF-A há dois laços de espera, com `docker exec rabbitmq rabbitmq-diagnostics -q ping`).
POPULAR=0; KIBANA=0
for a in "$@"; do
  case "$a" in
    --popular) POPULAR=1 ;;
    --kibana)  KIBANA=1 ;;
    *) echo "Argumento desconhecido: $a"; exit 1 ;;
  esac
done

if docker compose version >/dev/null 2>&1; then DC="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then DC="docker-compose"
else echo "Docker Compose não encontrado."; exit 1; fi

if [ "$KIBANA" = "1" ]; then 
  $DC --profile kibana up -d elasticsearch rabbitmq 
  else $DC up -d elasticsearch rabbitmq 
  fi

echo "Aguardando o Elasticsearch ficar pronto..."
for i in $(seq 1 60); do
  # [E2 T2.1] Hoje o script dá `exit 0` assim que o Elasticsearch responde, sem esperar o RabbitMQ. Quem sobe o servidor logo depois pode ver o RabbitMQ ainda inicializando (estado "falha" por alguns segundos).
  # Reestruture como no REF-A: laço do Elasticsearch, depois laço do RabbitMQ, e só então a mensagem final.
  if curl -fs http://localhost:9200 >/dev/null 2>&1; then
    echo "Elasticsearch pronto em http://localhost:9200"
    if [ "$POPULAR" = "1" ]; then
      cd ..
      PY=$(command -v python3 || command -v python)
      "$PY" -m src.integracao.integrador
    fi
    exit 0
  fi
  sleep 2
done

echo "Aguardando o RabbitMQ ficar pronto..."
for i in $(seq 1 30); do
  if docker exec rabbitmq rabbitmq-diagnostics -q ping >/dev/null 2>&1; then
    echo "RabbitMQ pronto em amqp://localhost:5672 (painel em http://localhost:15672)"
    if [ "$POPULAR" = "1" ]; then
      cd ..
      PY=$(command -v python3 || command -v python)
      "$PY" -m src.integracao.integrador
    fi
    exit 0
  fi
  sleep 2
done

echo "Tempo esgotado esperando o Elasticsearch (veja: docker logs es_auditoria_nf)."
exit 1
