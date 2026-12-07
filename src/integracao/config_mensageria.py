"""
Topologia e parâmetros do RabbitMQ (um só lugar para publicador e consumidor não divergirem).

    notas.eventos (topic, durável) --"nota.*"--> notas.elasticsearch (fila durável)
        |  mensagem rejeitada / esgotou tentativas
        v
    notas.eventos.dlx (direct) --"dlq"--> notas.elasticsearch.dlq   (Dead Letter Queue)
"""
import os

from faststream.rabbit import ExchangeType, RabbitExchange, RabbitQueue

from src import config

EXCHANGE_NOME = os.getenv("RABBITMQ_EXCHANGE", "notas.eventos")
FILA_NOME = os.getenv("RABBITMQ_FILA", "notas.elasticsearch")
DLX_NOME = EXCHANGE_NOME + ".dlx"
DLQ_NOME = FILA_NOME + ".dlq"

EXCHANGE = RabbitExchange(EXCHANGE_NOME, type=ExchangeType.TOPIC, durable=True)
DLX = RabbitExchange(DLX_NOME, type=ExchangeType.DIRECT, durable=True)

FILA = RabbitQueue(
    FILA_NOME, durable=True, routing_key="nota.*",
    arguments={"x-dead-letter-exchange": DLX_NOME, "x-dead-letter-routing-key": "dlq"},
)
DLQ = RabbitQueue(DLQ_NOME, durable=True, routing_key="dlq")

# Reentrega: erros transitórios (Elastic fora do ar) são tentados de novo com espera crescente.
MAX_TENTATIVAS = int(os.getenv("MAX_TENTATIVAS", "5"))
ESPERA_INICIAL_S = float(os.getenv("ESPERA_INICIAL_S", "1"))   # 1, 2, 4, 8... segundos

# Publicador (outbox -> RabbitMQ)
OUTBOX_INTERVALO_S = float(os.getenv("OUTBOX_INTERVALO_S", "2"))
OUTBOX_LOTE = int(os.getenv("OUTBOX_LOTE", "500"))


def url_rabbit() -> str:
    return config.RABBITMQ_URL


# [E2 T7.5 T7.11] A topologia não muda. Atenção a dois usos novos: (1) `--forcar` esvazia FILA e DLQ com `purge()` (publicador._limpar_filas); só declare
# a fila antes de esvaziar (esta função garante isso). (2) `OUTBOX_LOTE` (500) é também o gatilho de "lote cheio, não dorme" no ciclo do publicador.
async def declarar_topologia(broker) -> None:
    """Cria exchanges, filas e bindings (idempotente). O publicador chama antes de publicar,
    para nenhum evento ser descartado por falta de fila."""
    ex = await broker.declare_exchange(EXCHANGE)
    dlx = await broker.declare_exchange(DLX)
    fila = await broker.declare_queue(FILA)
    dlq = await broker.declare_queue(DLQ)
    await fila.bind(ex, routing_key=FILA.routing_key)
    await dlq.bind(dlx, routing_key=DLQ.routing_key)
