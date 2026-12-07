"""
Consumidor FastStream: RabbitMQ -> normalização -> Elasticsearch.

Rodar:   python -m src.integracao.consumidor        (ou: faststream run src.integracao.consumidor:app)

GARANTIAS
  * ACK só depois de gravar no Elastic. Se a função lançar erro, a mensagem é REJEITADA sem
    voltar para a fila e cai na Dead Letter Queue (notas.elasticsearch.dlq).
  * Erros TRANSITÓRIOS (Elastic fora do ar, timeout, 429/5xx) são tentados de novo com espera
    crescente (1s, 2s, 4s...) antes de ir para a DLQ. Enquanto isso a mensagem fica "em
    processamento" no RabbitMQ: se o consumidor morrer, o RabbitMQ a entrega novamente.
  * Erros PERMANENTES (evento inválido, mapping rejeitado) vão direto para a DLQ.
  * IDEMPOTÊNCIA: ver `aplicar_evento` (event_id já visto + versão externa do Elasticsearch).
"""
# [E2 T7.1 T7.3 T7.6 · MAPA DESTE ARQUIVO] REF-A: src/integracao/consumidor.py (194 linhas contra 148). Quatro mudanças:
#   1. sem normalização (RN19): o documento vai como veio do SQLite;
#   2. o resultado volta para o outbox (`registrar_resultado`: aplicado ou falha), que alimenta `contar_pendentes`, `/integracao` e o aviso "sincronizando" do /crud;
#   3. sinal de vida e reconexão (`executar`), em vez de `FastStream.run()`;
#   4. a assinatura da fila passa para `_assinar(broker)`, reutilizável quando a conexão é refeita.
import asyncio
import logging
from collections import OrderedDict

from elasticsearch import ApiError, ConflictError, NotFoundError
from elasticsearch import ConnectionError as ESConnectionError
from elasticsearch import ConnectionTimeout
from faststream import AckPolicy, FastStream
from faststream.rabbit import RabbitBroker

from src import config
from src.integracao import config_mensageria as cm
from src.integracao.eventos import EventoNota, TipoEvento
# [E2 T7.1] REMOVER este import (a função deixa de existir). Acrescente `from contextlib import closing` e `from src.integracao import controle, outbox` (REF-A).
from src.integracao.integrador import normalizar_nota
from src.persistencia import odm

log = logging.getLogger("consumidor")

# [E2 T7.3] REF-A remove `app = FastStream(broker)` e o `@app.after_startup` (a topologia é declarada dentro de `executar`). Se mantiver o FastStream
# app, o processo não emite sinal de vida e `controle.componentes()` o dará como fora do ar.
broker = RabbitBroker(config.RABBITMQ_URL)
app = FastStream(broker)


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
            # [E2 T7.1 RN19 CA12] Trocar por `doc = dict(evento.payload)` (cópia rasa basta; REF-A). Nenhuma conversão de documento, GTIN, nome, número ou data.
            # O restante do bloco (setdefault de id_nota, `validar_nota(estrito=False)`, `es.index(..., version=evento.version, version_type="external")`) fica igual.
            doc = normalizar_nota(evento.payload, desativar_normalizacao=False)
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
# [E2 T7.6 RN18 CA14] Antes desta função, crie `registrar_resultado(evento, erro=None, db_path=None)` (REF-A, linha 136): sem erro -> `outbox.marcar_aplicados(conn,
# aggregate_id, version)`; com erro -> `outbox.marcar_falha(...)`. Em `tratar_evento`: `try: processar_com_retentativas` / `except Exception as erro: registrar_resultado(evento, erro); raise`
# (o `raise` mantém o REJECT -> DLQ) / depois `registrar_resultado(evento)`. Troque o decorador por `_assinar(destino)` chamado para o broker global e para cada broker novo em `executar`.
# Uma mensagem na DLQ NÃO bloqueia nada (RN18): a nota aparece em /integracao e é reenviada pelo botão ou na reativação.
@broker.subscriber(cm.FILA, cm.EXCHANGE, ack_policy=AckPolicy.REJECT_ON_ERROR)
async def tratar_evento(evento: EventoNota) -> None:
    """ACK se terminar sem erro; REJECT (sem requeue -> DLQ) se lançar exceção."""
    resultado = await processar_com_retentativas(evento)
    log.info("%s nota=%s v=%s -> %s", evento.event_type.value, evento.aggregate_id,
             evento.version, resultado)


@app.after_startup
async def _declarar_dlq() -> None:
    await cm.declarar_topologia(broker)


# [E2 T7.3] Fim do arquivo: crie `async def executar(db_path=None)` (REF-A, linha 163): `controle.preparar_banco`; laço que conecta (`wait_for(connect, 5)`), declara a topologia,
# inicia e a cada 2 s grava `controle.registrar_sinal("consumidor", rabbitmq_ok)` com `broker.ping(2.0)`. O `__main__` passa a ser `asyncio.run(executar())`.
# Se o RabbitMQ cair depois, a conexão robusta do aio-pika se refaz sozinha; se NUNCA conectou, o laço tenta de novo. Nunca deixe a exceção de conexão derrubar o processo.
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    asyncio.run(app.run())
