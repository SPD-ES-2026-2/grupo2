"""
Publicador: lê o outbox do SQLite e publica no RabbitMQ (FastStream).

Só marca um evento como publicado DEPOIS que o RabbitMQ confirmou o recebimento. Se o RabbitMQ
estiver fora do ar, as linhas continuam pendentes e saem quando ele voltar (nada se perde).

Rodar (processo separado, fica em loop):   python -m src.integracao.publicador
"""
# [E2 T7.3 T7.4 T7.5 T7.11 RN12 RN13 RN16 · MAPA DESTE ARQUIVO] REF-A: src/integracao/publicador.py (177 linhas contra 90) + src/integracao/controle.py
# (162 linhas no REF-A). Já existe aqui uma parte, entregue pelo integrante 1 (T1.2): `preparar_banco`, `ler`, `gravar`, `registrar_sinal`, `ler_sinais` e as tabelas; falta `ativar`, `desativar`, `componentes` e `situacao` (T7.3). O publicador deixa de ser "só publica" e vira o COORDENADOR da integração:
# a cada ciclo registra o sinal de vida, confere os componentes, (re)sincroniza quando preciso e só então publica.
# ORDEM DE TRABALHO: 1) outbox (T7.2)  2) controle.py (T1.2/T7.3)  3) este arquivo (`Coordenador`, `sincronizar`, `_sinal`)  4) carga em massa (T7.11).
# `preparar_banco` JÁ está pronta (não copie a do REF-A: ela copia `DB_BASE_PATH -> DB_LOCAL_PATH`, desenho que este repositório NÃO adota; ver src/config.py). Ela: criar a cópia via `inicializar_banco.garantir_banco` quando o caminho é o padrão e não
# existe; `outbox.instalar`; `PRAGMA journal_mode = WAL`; criar as tabelas `integracao_estado` e `processo_sinal`; e semear (INSERT OR IGNORE)
# `ativada=1`, `consistente=0`, `forcar_carga=0`, `resincronizar=0`, `banco_id=<uuid>` e, NOVO, `carga_em_andamento=0`.
# Todo o resto de controle.py (ler, gravar, ativar, desativar, registrar_sinal, componentes, situacao) pode ser copiado como está.
import asyncio
from datetime import datetime, timezone

from faststream.rabbit import RabbitBroker

from src import config
from src.integracao import config_mensageria as cm
from src.integracao import outbox
from src.integracao.eventos import EventoNota, TipoEvento


# [E2 T7.2 RN23] Trocar `version=grupo["criado_em_ms"]` por `version=grupo["versao"]` (id do outbox; vem de `outbox.agrupar_por_nota`).
# Se esquecer esta troca, as versões continuam em milissegundos (~1,7 trilhão). Misturar os dois esquemas quebra a ordem: uma versão em ms nunca é
# superada por um id pequeno, e o Elasticsearch passaria a descartar eventos NOVOS como "versão antiga" (e a carga em massa, com V0 pequeno, perderia para eles).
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


# [E2 T7.3 RN12] No REF-A a conexão é aberta com `with closing(outbox.conectar(db_path)) as conn` (fecha sempre, também em erro). Quem decide
# se PODE publicar é o `Coordenador.passo`, não esta função: desativada ou com componente fora do ar, `passo` nem chama isto (o outbox acumula: RN12/RN14).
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


# [E2 T7.3 T7.4 T7.5 T7.11 · PEÇAS QUE FALTAM ANTES DE `executar` (REF-A, linhas 61 a 130)]
#   async def _limpar_filas(broker)   purge da FILA e da DLQ (`await (await broker.declare_queue(fila)).purge()`).
#   async def sincronizar(broker, db_path=None, es=None)   passo de consistência. Versão da entrega 2 (difere do REF-A):
#         a) `--forcar` (controle.ler("forcar_carga") == "1"): 1º descartar as filas (_limpar_filas). Só DEPOIS a carga lê V0: assim toda linha do
#            outbox já publicada (e agora perdida na fila) tem id <= V0 e é coberta pela carga. Nunca o contrário.
#         b) decidir se há carga em massa: forcar OU marcador `carga_em_andamento == "1"` OU índice inexistente/de outro banco (`banco_id`)
#            OU (proposta) índice vazio com notas no SQLite. Nesse caso: `await asyncio.to_thread(integrador.carga_em_massa, ...)`.
#            ARMADILHA: `to_thread` é obrigatório; a carga leva minutos e, no laço de eventos, derrubaria o sinal de vida e o servidor.
#         c) sem carga: só `integrador.reconciliar` (correção de diferenças, RN16/RN21). Com carga: NÃO reconciliar (já está igual e custa caro).
#         d) antes de tudo, `controle.gravar("consistente", 0)`: durante a carga o estado é `sincronizando` e o /crud fica somente leitura (RN26).
#            O REF-A não faz isso em `sincronizar`; numa reinicialização rápida o sinal antigo ainda vale e o /crud liberaria a escrita no meio da carga.
#         e) `outbox.reabrir(conn)` SÓ DEPOIS da carga (as linhas <= V0 já estão como aplicadas e ficam de fora); e a DLQ é esvaziada se houver falhas
#            (serão republicadas do SQLite). No REF-A as linhas de `--forcar` são todas marcadas aplicadas ANTES: na entrega 2 isso passa a ser o passo 5 da carga.
#   class Coordenador   `passo(broker)`: um ciclo (testável sem laço infinito). Só prossegue se SQLite, RabbitMQ, consumidor e Elasticsearch
#                       estão no ar e a integração está ativada; senão zera `consistente` e devolve 0 (RN13/RN14). Marca `consistente=1` quando
#                       `outbox.contar_pendentes == 0` (RN16: o /crud só libera escrita ao terminar).
#   async def _sinal(estado, db_path)   tarefa SEPARADA que grava o sinal de vida a cada 2 s e faz `broker.ping`. Precisa ser independente do ciclo,
#                       senão uma carga longa faz o publicador "sumir" e o estado vira falha.
async def executar(db_path=None, intervalo: float | None = None) -> None:
    """Loop infinito; tolera RabbitMQ/SQLite indisponíveis (tenta de novo no próximo ciclo)."""
    intervalo = intervalo or cm.OUTBOX_INTERVALO_S
    # [E2 T7.3] Trocar por `controle.preparar_banco(db_path)` (instala outbox + tabelas de controle + WAL + cópia local). Depois crie o `Coordenador` e a tarefa `_sinal`,
    # como no REF-A (publicador.py::executar). ARMADILHA: o ciclo do REF-A só dorme `intervalo` quando o lote NÃO veio cheio (`if publicados < cm.OUTBOX_LOTE`),
    # para esvaziar uma fila grande sem pausas. Mantenha isso.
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
