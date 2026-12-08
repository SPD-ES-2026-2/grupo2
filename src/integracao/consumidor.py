"""
Consumidor FastStream: aplica os eventos incrementais do RabbitMQ no Elasticsearch.
Os dados são gravados como vieram do SQLite (sem normalização).

Execução: python -m src.integracao.consumidor

GARANTIAS
  * ACK só depois de gravar no Elastic. Se a função lançar erro, a mensagem é REJEITADA sem
    voltar para a fila e cai na Dead Letter Queue (notas.elasticsearch.dlq).
  * Erros TRANSITÓRIOS (Elastic fora do ar, timeout, 429/5xx) são tentados de novo com espera
    crescente (1s, 2s, 4s...) antes de ir para a DLQ. Enquanto isso a mensagem fica "em
    processamento" no RabbitMQ: se o consumidor morrer, o RabbitMQ a entrega novamente.
  * Erros PERMANENTES (evento inválido, mapping rejeitado) vão direto para a DLQ.
  * IDEMPOTÊNCIA: ver `aplicar_evento` (event_id já visto + versão externa do Elasticsearch).
  * O resultado volta para o outbox: aplicado (a nota está sincronizada) ou falha (DLQ).
"""
import asyncio
import logging
from collections import OrderedDict
from contextlib import closing

from elasticsearch import ApiError, ConflictError, NotFoundError
from elasticsearch import ConnectionError as ESConnectionError
from elasticsearch import ConnectionTimeout
from faststream import AckPolicy
from faststream.rabbit import RabbitBroker

from src import config
from src.integracao import config_mensageria as cm
from src.integracao import controle, outbox
from src.integracao.eventos import EventoNota, TipoEvento
from src.persistencia import odm

log = logging.getLogger("consumidor")

INTERVALO_SINAL_S = 2.0
broker = RabbitBroker(config.RABBITMQ_URL)


# ---------------------------------------------------------------------------
# Idempotência: memória dos últimos event_id processados
# ---------------------------------------------------------------------------
class EventosVistos:
    """Guarda os últimos N event_id processados com sucesso (descarta reentregas imediatas).
    É só um atalho: a proteção que sobrevive a reinício é a versão externa do Elasticsearch."""

    def __init__(self, capacidade: int = 10_000):
        self._ids: "OrderedDict[str, None]" = OrderedDict()
        self._capacidade = capacidade

    def __contains__(self, event_id: str) -> bool:
        return event_id in self._ids

    def adicionar(self, event_id: str) -> None:
        self._ids[event_id] = None
        self._ids.move_to_end(event_id)
        while len(self._ids) > self._capacidade:
            self._ids.popitem(last=False)


_vistos = EventosVistos()
_indice_ok: set[str] = set()


# ---------------------------------------------------------------------------
# Regra de negócio (síncrona e testável sem RabbitMQ)
# ---------------------------------------------------------------------------
def _garantir_indice(es) -> None:
    """Sem o índice criado pelo odm (mapping strict), o Elastic criaria um com mapping dinâmico."""
    if config.ES_INDEX not in _indice_ok:
        odm.garantir_indice(es)
        _indice_ok.add(config.ES_INDEX)


def aplicar_evento(evento: EventoNota, es=None) -> str:
    """Aplica UM evento no Elasticsearch. Retorna: 'indexado' | 'removido' | 'ja_removido' |
    'ignorado_versao_antiga' | 'duplicado'.

    IDEMPOTENTE: processar o mesmo evento 2x não gera efeito novo.
      1) `event_id` já visto -> 'duplicado'.
      2) `version_type="external"`: o Elastic só aceita escrita com versão MAIOR que a do
         documento. Reentrega (mesma versão) e evento antigo depois de um novo (versão menor)
         geram ConflictError (409) -> descartados. Vale também para exclusões.
      3) `_id` = id_nota -> reindexar sobrescreve, nunca duplica.
    """
    es = es or odm.get_client()
    if evento.event_id in _vistos:
        return "duplicado"
    _garantir_indice(es)
    id_doc = str(evento.aggregate_id)
    try:
        if evento.event_type is TipoEvento.EXCLUIDA:
            es.delete(index=config.ES_INDEX, id=id_doc,
                      version=evento.version, version_type="external")
            resultado = "removido"
        else:
            doc = dict(evento.payload)
            doc.setdefault("id_nota", evento.aggregate_id)
            odm.validar_nota(doc, estrito=False)
            es.index(index=config.ES_INDEX, id=id_doc, document=doc,
                     version=evento.version, version_type="external")
            resultado = "indexado"
    except ConflictError:
        resultado = "ignorado_versao_antiga"
    except NotFoundError:
        resultado = "ja_removido"
    _vistos.adicionar(evento.event_id)
    return resultado


def erro_transitorio(erro: Exception) -> bool:
    """True = vale a pena tentar de novo (Elastic indisponível/sobrecarregado)."""
    if isinstance(erro, (ESConnectionError, ConnectionTimeout)):
        return True
    return isinstance(erro, ApiError) and erro.status_code in (429, 500, 502, 503, 504)


async def processar_com_retentativas(evento: EventoNota, es=None, dormir=asyncio.sleep) -> str:
    espera = cm.ESPERA_INICIAL_S
    for tentativa in range(1, cm.MAX_TENTATIVAS + 1):
        try:
            return await asyncio.to_thread(aplicar_evento, evento, es)
        except Exception as erro:  # noqa: BLE001
            if not erro_transitorio(erro) or tentativa == cm.MAX_TENTATIVAS:
                raise                       # -> REJECT -> Dead Letter Queue
            log.warning("evento %s: tentativa %s/%s falhou (%s); nova tentativa em %.0fs",
                        evento.event_id, tentativa, cm.MAX_TENTATIVAS, erro, espera)
            await dormir(espera)
            espera *= 2
    raise RuntimeError("inalcançável")


# ---------------------------------------------------------------------------
# FastStream
# ---------------------------------------------------------------------------
def registrar_resultado(evento: EventoNota, erro: Exception | None = None, db_path=None) -> None:
    with closing(outbox.conectar(db_path)) as conn:
        if erro is None:
            outbox.marcar_aplicados(conn, evento.aggregate_id, evento.version)
        else:
            outbox.marcar_falha(conn, evento.aggregate_id, evento.version, f"{type(erro).__name__}: {erro}")


async def tratar_evento(evento: EventoNota) -> None:
    """ACK se terminar sem erro; REJECT (sem requeue -> DLQ) se lançar exceção."""
    # Mensagens antigas podem ter uma versão em milissegundos. Só o id do outbox é válido.
    with closing(outbox.conectar()) as conn:
        pendente = conn.execute(
            "SELECT 1 FROM outbox_evento WHERE id = ? AND event_id = ? AND aplicado_em IS NULL",
            (evento.version, evento.event_id),
        ).fetchone()
    if pendente is None:
        return
    try:
        resultado = await processar_com_retentativas(evento)
    except Exception as erro:
        registrar_resultado(evento, erro)
        raise
    registrar_resultado(evento)
    log.debug("%s nota=%s v=%s -> %s", evento.event_type.value, evento.aggregate_id,
              evento.version, resultado)


def _assinar(destino) -> None:
    destino.subscriber(cm.FILA, cm.EXCHANGE, ack_policy=AckPolicy.REJECT_ON_ERROR)(tratar_evento)


_assinar(broker)


async def executar(db_path=None) -> None:
    """Conecta (tentando até conseguir) e mantém o sinal de vida. Se o RabbitMQ cair depois,
    a conexão robusta do aio-pika se refaz sozinha."""
    controle.preparar_banco(db_path)
    atual = None
    while True:
        ok = False
        try:
            if atual is None:
                novo = RabbitBroker(config.RABBITMQ_URL)
                _assinar(novo)
                await asyncio.wait_for(novo.connect(), 5)
                await cm.declarar_topologia(novo)
                await novo.start()
                atual = novo
                log.info("consumindo %s", cm.FILA_NOME)
            ok = await atual.ping(2.0)
        except Exception as erro:  # noqa: BLE001
            log.warning("RabbitMQ indisponível (%s: %s)", type(erro).__name__, erro)
        try:
            controle.registrar_sinal("consumidor", ok, db_path=db_path)
        except Exception as erro:  # noqa: BLE001
            log.warning("sinal de vida: %s", erro)
        await asyncio.sleep(INTERVALO_SINAL_S)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    try:
        asyncio.run(executar())
    except KeyboardInterrupt:
        pass
