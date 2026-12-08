"""
Publicador e coordenador da integração contínua: outbox do SQLite -> RabbitMQ.

A cada ciclo:
  1. registra o sinal de vida;
  2. com a integração desativada ou com algum componente fora do ar, não publica nada
     (os eventos se acumulam no outbox);
  3. ao voltar (início, reativação ou fim de uma falha), prepara o índice, reabre o que não foi
     aplicado, corrige diferenças e só então marca a integração como consistente;
  4. publica os eventos pendentes.

Execução: python -m src.integracao.publicador [--forcar]
"""
import argparse
import asyncio
import logging
from contextlib import closing
from datetime import datetime, timezone

from faststream.rabbit import RabbitBroker

from src import config
from src.integracao import config_mensageria as cm
from src.integracao import carga_massa, controle, integrador, outbox
from src.integracao.eventos import EventoNota, TipoEvento
from src.persistencia import odm

log = logging.getLogger("publicador")
INTERVALO_SINAL_S = 2.0


def montar_evento(conn, grupo: dict) -> EventoNota:
    tipo = TipoEvento(grupo["event_type"])
    payload = None
    if tipo is not TipoEvento.EXCLUIDA:
        payload = outbox.montar_documento_nota(conn, grupo["aggregate_id"])
        if payload is None:               # a nota sumiu antes da publicação -> vale a exclusão
            tipo = TipoEvento.EXCLUIDA
    return EventoNota(
        event_id=grupo["event_id"], event_type=tipo, source="sqlite",
        occurred_at=datetime.fromtimestamp(grupo["criado_em_ms"] / 1000, tz=timezone.utc),
        aggregate_id=grupo["aggregate_id"], version=grupo["versao"], payload=payload)


async def publicar_pendentes(broker, db_path=None, limite: int | None = None) -> int:
    """Publica o que está pendente. Devolve quantos EVENTOS foram publicados.
    Se a publicação falhar, propaga o erro; o que já foi confirmado fica marcado."""
    publicados = 0
    with closing(outbox.conectar(db_path)) as conn:
        grupos = outbox.agrupar_por_nota(outbox.buscar_pendentes(conn, limite or cm.OUTBOX_LOTE))
        for grupo in grupos:
            evento = montar_evento(conn, grupo)
            await broker.publish(
                evento, exchange=cm.EXCHANGE, routing_key=evento.routing_key,
                persist=True, message_id=evento.event_id, correlation_id=evento.event_id,
                headers={"event_type": evento.event_type.value})
            outbox.marcar_publicados(conn, grupo["ids"])   # só após a confirmação do broker
            publicados += 1
    return publicados


async def _limpar_filas(broker) -> None:
    for fila in (cm.FILA, cm.DLQ):
        await (await broker.declare_queue(fila)).purge()


async def sincronizar(broker, db_path=None, es=None) -> None:
    """Passo de consistência (RN16).

    Carga INICIAL (índice criado/recriado agora, `--forcar` ou carga anterior interrompida): a carga
    em massa grava direto do SQLite no Elasticsearch (ver `carga_massa`). Nos demais casos só se
    enfileiram as diferenças e quem grava é o consumidor."""
    es = es or odm.get_client()
    if controle.ler("forcar_carga", db_path=db_path) == "1":
        await _limpar_filas(broker)
        await asyncio.to_thread(integrador.recriar_indice, db_path, es)   # marca carga_em_andamento
        controle.gravar("forcar_carga", 0, db_path)
        log.info("--forcar: índice apagado e filas descartadas")
    else:
        await asyncio.to_thread(integrador.preparar_indice, db_path, es)
    carga = controle.ler("carga_em_andamento", db_path=db_path) == "1"
    if carga:
        resumo = await asyncio.to_thread(carga_massa.executar, db_path, es)
        log.info("carga inicial: %s notas em %ss", resumo["no_elastic"], resumo["segundos"])
    with closing(outbox.conectar(db_path)) as conn:
        if outbox.listar_falhas(conn, 1):
            await (await broker.declare_queue(cm.DLQ)).purge()    # serão republicadas do SQLite
        outbox.reabrir(conn)
    if carga:
        return        # acabou de ser carregado do SQLite: a conferência completa fica para a próxima reativação
    diferencas = await asyncio.to_thread(integrador.reconciliar, db_path, es)
    log.info("consistência: %s", {k: len(v) for k, v in diferencas.items()})


class Coordenador:
    """Um ciclo por chamada de `passo` (testável sem o laço infinito)."""

    def __init__(self, db_path=None, es=None):
        self.db_path, self.es = db_path, es
        self.preparado = False        # sincronizar() já rodou desde a última interrupção?

    async def passo(self, broker) -> int:
        partes = await asyncio.to_thread(controle.componentes, self.db_path, self.es)
        pronto = all(partes[c] for c in ("sqlite", "rabbitmq", "consumidor", "elasticsearch"))
        if not controle.ativada(self.db_path) or not pronto:
            if controle.consistente(self.db_path):
                controle.gravar("consistente", 0, self.db_path)
            self.preparado = False
            return 0
        if "1" in (controle.ler("forcar_carga", db_path=self.db_path), controle.ler("resincronizar", db_path=self.db_path)):
            controle.gravar("resincronizar", 0, self.db_path)
            self.preparado = False
        if not self.preparado:
            controle.gravar("consistente", 0, self.db_path)
            await sincronizar(broker, self.db_path, self.es)
            self.preparado = True
        publicados = await publicar_pendentes(broker, self.db_path)
        if not controle.consistente(self.db_path):
            with closing(outbox.conectar(self.db_path)) as conn:
                if outbox.contar_pendentes(conn) == 0 and controle.ativada(self.db_path):
                    controle.gravar("consistente", 1, self.db_path)
        return publicados


async def _sinal(estado: dict, db_path=None) -> None:
    """Sinal de vida independente do ciclo (uma carga grande não faz o publicador 'sumir')."""
    while True:
        ok = False
        broker = estado.get("broker")
        if broker is not None:
            try:
                ok = await broker.ping(2.0)
            except Exception:  # noqa: BLE001
                ok = False
        try:
            controle.registrar_sinal("publicador", ok, db_path=db_path)
        except Exception as erro:  # noqa: BLE001
            log.warning("sinal de vida: %s", erro)
        await asyncio.sleep(INTERVALO_SINAL_S)


async def executar(db_path=None, intervalo: float | None = None) -> None:
    """Laço infinito; tolera RabbitMQ/SQLite/Elasticsearch indisponíveis."""
    intervalo = intervalo or cm.OUTBOX_INTERVALO_S
    controle.preparar_banco(db_path)
    coordenador = Coordenador(db_path)
    estado: dict = {"broker": None}
    sinal = asyncio.create_task(_sinal(estado, db_path))
    log.info("outbox -> %s:%s (a cada %ss)", config.RABBITMQ_HOST, config.RABBITMQ_PORT, intervalo)
    try:
        while True:
            publicados = 0
            try:
                if estado["broker"] is None:
                    broker = RabbitBroker(config.RABBITMQ_URL)
                    await asyncio.wait_for(broker.connect(), 5)
                    await broker.start()
                    await cm.declarar_topologia(broker)
                    estado["broker"] = broker
                    log.info("conectado ao RabbitMQ")
                publicados = await coordenador.passo(estado["broker"])
                if publicados:
                    log.info("%s evento(s) publicado(s)", publicados)
            except Exception as erro:  # noqa: BLE001  (qualquer falha: tenta no próximo ciclo)
                log.warning("falha (%s: %s); tentando de novo", type(erro).__name__, erro)
                coordenador.preparado = False
                broker, estado["broker"] = estado["broker"], None
                if broker is not None:
                    try:
                        await asyncio.wait_for(broker.stop(), 5)
                    except Exception:  # noqa: BLE001
                        pass
            if publicados < cm.OUTBOX_LOTE:      # lote cheio: continua sem esperar
                await asyncio.sleep(intervalo)
    finally:
        sinal.cancel()
        if estado["broker"] is not None:
            await estado["broker"].stop()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    parser = argparse.ArgumentParser(description="Publica eventos da integração")
    parser.add_argument("--forcar", action="store_true", help="recria o índice e faz a carga em massa")
    args = parser.parse_args()
    if args.forcar:
        controle.preparar_banco()
        if not controle.ativada():
            parser.error("--forcar requer que a integração esteja ativada")
        controle.gravar("consistente", 0)
        controle.gravar("forcar_carga", 1)
    try:
        asyncio.run(executar())
    except KeyboardInterrupt:
        pass
