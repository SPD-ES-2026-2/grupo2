"""
Controle da integração no SQLite: tabelas de controle, modo WAL e preparo do banco (T1.2, integrante 1).

O estado da integração fica NO BANCO (RN12), não na memória de um processo: assim o servidor, o publicador, o
consumidor e o desktop enxergam o mesmo valor.

TABELAS DE CONTROLE
  integracao_estado  chave/valor (texto). Chaves semeadas por `preparar_banco`, sem sobrescrever o que já existe:
                       ativada=1            integração ligada (RN12); desativada = 0
                       consistente=0        1 quando não há pendências e o /crud pode gravar (RN16)
                       forcar_carga=0       pedido de `--forcar` gravado pelo servidor e executado pelo publicador
                       resincronizar=0      pedido de correção de diferenças na reativação
                       carga_em_andamento=0 marcador da carga em massa; 1 = carga incompleta, refazer (RN21)
                       banco_id=<uuid>      identifica ESTA cópia do banco (um índice de outro banco é recriado)
  processo_sinal     sinal de vida de cada processo (`publicador`, `consumidor`, ...), com a última vez em que foi
                     visto e se o RabbitMQ respondia. Alimenta o estado "em falha" (RN13).
  outbox_evento      (criada por `outbox.instalar`) guarda também as FALHAS DE ENVIO: colunas `falhou_em` e `erro`,
                     além de `aplicado_em`. Uma mensagem na DLQ vira uma linha com falha, listável e reenviável (RN18).

CONCORRÊNCIA
  `preparar_banco` liga o modo WAL (gravado no arquivo; leitores não bloqueiam o escritor) e todas as conexões
  esperam até `config.SQLITE_TIMEOUT_S` (30 s) por um bloqueio antes de falhar.

O estado é calculado a partir dos sinais de vida e das pendências: ativa, desativada, falha ou sincronizando.
"""
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

from database.scripts import inicializar_banco
from src import config
from src.integracao import outbox

_AGORA_ISO = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"

VALIDADE_SINAL_S = 8.0

DDL_CONTROLE = [
    f"""CREATE TABLE IF NOT EXISTS integracao_estado (
          chave          TEXT PRIMARY KEY,
          valor          TEXT NOT NULL,
          atualizado_em  TEXT NOT NULL DEFAULT ({_AGORA_ISO}))""",
    """CREATE TABLE IF NOT EXISTS processo_sinal (
          processo     TEXT PRIMARY KEY,
          rabbitmq_ok  INTEGER NOT NULL DEFAULT 0,
          visto_em_ms  INTEGER NOT NULL)""",
]

# Valores iniciais. `banco_id` é gerado na primeira preparação desta cópia (ver `preparar_banco`).
ESTADO_INICIAL = {
    "ativada": "1",
    "consistente": "0",
    "forcar_carga": "0",
    "resincronizar": "0",
    "carga_em_andamento": "0",
}


def ativar_wal(conn) -> str:
    """Liga o modo WAL e devolve o modo em vigor. É idempotente (o modo fica gravado no arquivo).

    Se o SQLite não conseguir (por exemplo, arquivo em unidade de rede), o modo anterior continua valendo e o
    sistema segue funcionando; o chamador pode comparar o retorno com "wal" para avisar.
    """
    return str(conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]).lower()


def preparar_banco(db_path=None) -> Path:
    """Deixa o SQLite pronto para a integração. Chamada a cada start do servidor, do publicador e do consumidor.

    1. Cópia local: sem `db_path` (ou com o caminho padrão), cria `database/db_relacional` se ela não existe, a
       partir de `carga_inicial.sql.gz`. Com `DB_RELACIONAL_PATH` apontando para um arquivo inexistente, falha
       com `FileNotFoundError`, sem criar nada.
    2. Outbox: tabela, colunas de falha, índices e triggers (`outbox.instalar`).
    3. Modo WAL.
    4. Tabelas de controle e valores iniciais (só o que falta: nunca sobrescreve o estado salvo).

    Tudo é idempotente: pode rodar quantas vezes for preciso, inclusive com outros processos usando o banco.
    """
    if db_path is None or config.usa_banco_padrao(db_path):
        inicializar_banco.garantir_banco(db_path)
    caminho = config.exigir_banco_relacional(db_path)

    outbox.instalar(caminho)
    with closing(outbox.conectar(caminho)) as conn:
        if ativar_wal(conn) != "wal":
            print(f"[controle] aviso: o modo WAL não pôde ser ativado em {caminho}; seguindo no modo atual.")
        with conn:
            for comando in DDL_CONTROLE:
                conn.execute(comando)
            conn.execute("INSERT OR IGNORE INTO integracao_estado (chave, valor) VALUES ('banco_id', ?)",
                         (uuid.uuid4().hex,))
            conn.executemany("INSERT OR IGNORE INTO integracao_estado (chave, valor) VALUES (?, ?)",
                             ESTADO_INICIAL.items())
    return caminho


# ---------------------------------------------------------------------------
# Acesso básico às tabelas
# ---------------------------------------------------------------------------
def _como_texto(valor) -> str:
    if isinstance(valor, bool):          # True/False viram "1"/"0", como as chaves semeadas
        return "1" if valor else "0"
    return str(valor)


def ler(chave: str, padrao: str | None = None, db_path=None) -> str | None:
    """Valor (texto) da chave de `integracao_estado`, ou `padrao` se ela não existe."""
    with closing(outbox.conectar(db_path)) as conn:
        linha = conn.execute("SELECT valor FROM integracao_estado WHERE chave = ?", (chave,)).fetchone()
    return padrao if linha is None else linha["valor"]


def gravar(chave: str, valor, db_path=None) -> None:
    """Grava (ou troca) o valor da chave. O valor é guardado como texto: `gravar("ativada", 1)` -> "1"."""
    with closing(outbox.conectar(db_path)) as conn, conn:
        conn.execute(
            f"INSERT INTO integracao_estado (chave, valor, atualizado_em) VALUES (?, ?, {_AGORA_ISO}) "
            f"ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor, atualizado_em = excluded.atualizado_em",
            (chave, _como_texto(valor)))


def registrar_sinal(processo: str, rabbitmq_ok: bool = False, db_path=None) -> None:
    """Registra que `processo` está vivo agora e se o RabbitMQ respondeu a ele."""
    agora_ms = int(time.time() * 1000)
    with closing(outbox.conectar(db_path)) as conn, conn:
        conn.execute(
            "INSERT INTO processo_sinal (processo, rabbitmq_ok, visto_em_ms) VALUES (?, ?, ?) "
            "ON CONFLICT(processo) DO UPDATE SET rabbitmq_ok = excluded.rabbitmq_ok, "
            "visto_em_ms = excluded.visto_em_ms",
            (processo, 1 if rabbitmq_ok else 0, agora_ms))


def ler_sinais(db_path=None) -> dict[str, dict]:
    """`{processo: {"rabbitmq_ok": bool, "visto_em_ms": int}}` com o último sinal de cada processo."""
    with closing(outbox.conectar(db_path)) as conn:
        linhas = conn.execute("SELECT processo, rabbitmq_ok, visto_em_ms FROM processo_sinal").fetchall()
    return {l["processo"]: {"rabbitmq_ok": bool(l["rabbitmq_ok"]), "visto_em_ms": l["visto_em_ms"]} for l in linhas}


def ativada(db_path=None) -> bool:
    return ler("ativada", db_path=db_path) == "1"


def consistente(db_path=None) -> bool:
    return ler("consistente", db_path=db_path) == "1"


def ativar(db_path=None) -> None:
    if not ativada(db_path):
        gravar("consistente", 0, db_path)     # só libera escrita depois de sincronizar
        gravar("resincronizar", 1, db_path)
        gravar("ativada", 1, db_path)


def desativar(db_path=None) -> None:
    gravar("ativada", 0, db_path)
    gravar("consistente", 0, db_path)


def reenviar_falhas(db_path=None) -> None:
    """Pede ao publicador que republique o que caiu na DLQ."""
    gravar("consistente", 0, db_path)
    gravar("resincronizar", 1, db_path)


def elasticsearch_no_ar(es=None) -> bool:
    from src.persistencia import odm

    try:
        es = es or odm.get_client()
        return bool(es.options(request_timeout=2, max_retries=0, retry_on_timeout=False).ping())
    except Exception:  # noqa: BLE001
        return False


def componentes(db_path=None, es=None) -> dict:
    """{componente: True/False}."""
    saida = dict.fromkeys(("sqlite", "publicador", "rabbitmq", "consumidor", "elasticsearch"), False)
    saida["elasticsearch"] = elasticsearch_no_ar(es)
    try:
        sinais = ler_sinais(db_path)
    except (sqlite3.Error, OSError):
        return saida
    saida["sqlite"] = True
    limite_ms = (time.time() - VALIDADE_SINAL_S) * 1000
    vivos = {nome: sinal for nome, sinal in sinais.items() if sinal["visto_em_ms"] >= limite_ms}
    saida["publicador"] = "publicador" in vivos
    saida["consumidor"] = "consumidor" in vivos
    saida["rabbitmq"] = bool(vivos) and all(sinal["rabbitmq_ok"] for sinal in vivos.values())
    return saida


def situacao(db_path=None, es=None) -> dict:
    partes = componentes(db_path, es)
    pendencias, falhas = 0, []
    ligada = sincronizada = False
    if partes["sqlite"]:
        try:
            ligada, sincronizada = ativada(db_path), consistente(db_path)
            with closing(outbox.conectar(db_path)) as conn:
                pendencias = outbox.contar_pendentes(conn)
                falhas = outbox.listar_falhas(conn)
        except (sqlite3.Error, OSError):
            partes["sqlite"] = False
    if partes["sqlite"] and not ligada:
        estado = "desativada"
    elif not all(partes.values()):
        estado = "falha"
    elif not sincronizada:
        estado = "sincronizando"
    else:
        estado = "ativa"
    return {"estado": estado, "pode_escrever": estado == "ativa", "componentes": partes,
            "pendencias": pendencias, "falhas": falhas}
