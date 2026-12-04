"""
Publicador: lê o outbox do SQLite e publica no RabbitMQ (FastStream).

Só marca um evento como publicado DEPOIS que o RabbitMQ confirmou o recebimento. Se o RabbitMQ
estiver fora do ar, as linhas continuam pendentes e saem quando ele voltar (nada se perde).

Rodar (processo separado, fica em loop):   python -m src.integracao.publicador
"""
import asyncio
from datetime import datetime, timezone

from faststream.rabbit import RabbitBroker

from src import config
from src.integracao import config_mensageria as cm
from src.integracao import outbox
from src.integracao.eventos import EventoNota, TipoEvento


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
        aggregate_id=grupo["aggregate_id"], version=grupo["criado_em_ms"], payload=payload)


async def publicar_pendentes(broker, db_path=None, limite: int | None = None) -> int:
    """Publica o que está pendente. Devolve quantos EVENTOS foram publicados.
    Se a publicação falhar, propaga o erro; o que já foi confirmado fica marcado."""
    conn = outbox.conectar(db_path)
    publicados = 0
    try:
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
    finally:
        conn.close()


async def executar(db_path=None, intervalo: float | None = None) -> None:
    """Loop infinito; tolera RabbitMQ/SQLite indisponíveis (tenta de novo no próximo ciclo)."""
    intervalo = intervalo or cm.OUTBOX_INTERVALO_S
    outbox.instalar(db_path)
    broker = RabbitBroker(config.RABBITMQ_URL)
    conectado = False
    print(f"[publicador] outbox -> {config.RABBITMQ_HOST}:{config.RABBITMQ_PORT} (a cada {intervalo}s)")
    try:
        while True:
            try:
                if not conectado:
                    await broker.start()
                    await cm.declarar_topologia(broker)
                    conectado = True
                    print("[publicador] conectado ao RabbitMQ")
                n = await publicar_pendentes(broker, db_path)
                if n:
                    print(f"[publicador] {n} evento(s) publicado(s)")
            except Exception as erro:  # noqa: BLE001  (qualquer falha: tenta de novo no próximo ciclo)
                print(f"[publicador] falha ({type(erro).__name__}: {erro}); tentando de novo")
                if conectado:
                    try:
                        await broker.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    broker = RabbitBroker(config.RABBITMQ_URL)
                    conectado = False
            await asyncio.sleep(intervalo)
    finally:
        if conectado:
            await broker.stop()


if __name__ == "__main__":
    try:
        asyncio.run(executar())
    except KeyboardInterrupt:
        pass
