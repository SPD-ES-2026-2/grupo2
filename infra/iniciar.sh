#!/usr/bin/env bash
# Sobe o Elasticsearch e o RabbitMQ e espera os dois ficarem prontos. Uso (de qualquer pasta):
#   infra/iniciar.sh            -> sobe os containers
#   infra/iniciar.sh --kibana   -> sobe também o Kibana (http://localhost:5601)
# Depois, na raiz:  python -m src.aplicacao.servidor [--forcar]
#   (o servidor inicia a integração contínua; --forcar apaga o Elasticsearch e sincroniza do zero)
set -euo pipefail
cd "$(dirname "$0")"

KIBANA=0
for a in "$@"; do
  case "$a" in
    --kibana) KIBANA=1 ;;
    *) echo "Argumento desconhecido: $a"; exit 1 ;;
  esac
done

if docker compose version >/dev/null 2>&1; then DC="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then DC="docker-compose"
else echo "Docker Compose não encontrado."; exit 1; fi

if [ "$KIBANA" = "1" ]; then
  $DC --profile kibana up -d elasticsearch rabbitmq kibana
else
  $DC up -d elasticsearch rabbitmq
fi

echo "Aguardando o Elasticsearch ficar pronto..."
for i in $(seq 1 60); do
  curl -fs http://localhost:9200 >/dev/null 2>&1 && break
  [ "$i" = "60" ] && { echo "Tempo esgotado esperando o Elasticsearch (veja: docker logs es_auditoria_nf)."; exit 1; }
  sleep 2
done
echo "Elasticsearch pronto em http://localhost:9200"

echo "Aguardando o RabbitMQ ficar pronto..."
for i in $(seq 1 30); do
  docker exec rabbitmq rabbitmq-diagnostics -q ping >/dev/null 2>&1 && break
  [ "$i" = "30" ] && { echo "Tempo esgotado esperando o RabbitMQ (veja: docker logs rabbitmq)."; exit 1; }
  sleep 2
done
echo "RabbitMQ pronto em amqp://localhost:5672 (painel em http://localhost:15672)"
