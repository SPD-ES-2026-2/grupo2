"""
Transactional Outbox no SQLite.

COMO FUNCIONA
  * Tabela `outbox_evento` + TRIGGERS nas tabelas de negócio. Quando qualquer programa (Desktop,
    scripts, o próprio sync inverso) faz INSERT/UPDATE/DELETE, o SQLite grava a linha do outbox
    NA MESMA TRANSAÇÃO. Se o commit acontecer, o evento existe; se der rollback, some junto.
    Assim o Desktop MVC não precisa conhecer RabbitMQ nem chamar nada (zero acoplamento).
  * A linha do outbox guarda só a INTENÇÃO (tipo + id da nota). O documento completo é montado
    pelo publicador no momento da publicação (`montar_documento_nota`), já com itens finais.
  * `publicado_em` NULL = pendente. O publicador marca depois que o RabbitMQ confirmou.

Instalar (uma vez por banco; é idempotente):   python -m src.integracao.outbox --instalar
"""
import argparse
import sqlite3
from collections import OrderedDict

# [E2 T7.2 T7.3 T7.6 T7.7 · MAPA DESTE ARQUIVO] REF-A: src/integracao/outbox.py (230 linhas contra 175). O que muda:
#   * tabela ganha `aplicado_em` (o consumidor gravou no Elasticsearch), `falhou_em` e `erro` (foi para a DLQ);
#   * a VERSÃO do evento é o `id` da linha (nunca `criado_em_ms`); `agrupar_por_nota` passa a devolver `versao`;
#   * funções novas: marcar_aplicados, marcar_falha, reabrir, contar_pendentes, listar_falhas, situacao_da_nota;
#   * a instalação passa a ser AUTOMÁTICA (chamada por controle.preparar_banco em todo start) e idempotente;
#   * SEM REF-A: marcar_aplicados_ate(conn, v0) para a carga em massa (RN25).
from src import config

_MS = ("(CAST(strftime('%s','now') AS INTEGER) * 1000 "
       "+ CAST(substr(strftime('%f','now'), 4, 3) AS INTEGER))")


def _inserir(tipo: str, id_expr: str) -> str:
    return (f"INSERT INTO outbox_evento (event_id, event_type, aggregate_id, criado_em_ms) "
            f"VALUES (lower(hex(randomblob(16))), '{tipo}', {id_expr}, {_MS});")


def _inserir_para_varias(tipo: str, select_ids: str) -> str:
    return (f"INSERT INTO outbox_evento (event_id, event_type, aggregate_id, criado_em_ms) "
            f"SELECT lower(hex(randomblob(16))), '{tipo}', id_nota, {_MS} FROM ({select_ids});")


# [T1.2] A tabela guarda também as FALHAS DE ENVIO: `aplicado_em` (o consumidor gravou no Elasticsearch), `falhou_em` e
# `erro` (o evento foi para a DLQ). As colunas já nascem no CREATE TABLE e `_garantir_colunas_de_falha` as acrescenta em
# bancos criados pela versão anterior (`CREATE TABLE IF NOT EXISTS` não altera tabela existente). O índice parcial
# `ix_outbox_abertos` acelera as consultas de pendências.
# [E2 T7.2] Falta, deste item: manter `criado_em_ms` (informativo, usado só em `occurred_at`) e os 9 triggers como estão.
COLUNAS_DE_FALHA = ("aplicado_em", "falhou_em", "erro")

DDL = [
    """CREATE TABLE IF NOT EXISTS outbox_evento (
         id            INTEGER PRIMARY KEY AUTOINCREMENT,
         event_id      TEXT    NOT NULL UNIQUE,
         event_type    TEXT    NOT NULL,
         aggregate_id  INTEGER NOT NULL,
         criado_em_ms  INTEGER NOT NULL,
         publicado_em  TEXT,
         aplicado_em   TEXT,
         falhou_em     TEXT,
         erro          TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_outbox_pendentes ON outbox_evento (publicado_em, id)",
    # --- nota_fiscal
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_nota_ins AFTER INSERT ON nota_fiscal BEGIN "
    f"{_inserir('nota.criada', 'NEW.id_nota')} END",
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_nota_upd AFTER UPDATE ON nota_fiscal BEGIN "
    f"{_inserir('nota.atualizada', 'NEW.id_nota')} END",
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_nota_del AFTER DELETE ON nota_fiscal BEGIN "
    f"{_inserir('nota.excluida', 'OLD.id_nota')} END",
    # --- item_nota (mexer num item = a nota foi atualizada)
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_item_ins AFTER INSERT ON item_nota BEGIN "
    f"{_inserir('nota.atualizada', 'NEW.id_nota')} END",
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_item_upd AFTER UPDATE ON item_nota BEGIN "
    f"{_inserir('nota.atualizada', 'NEW.id_nota')} END",
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_item_del AFTER DELETE ON item_nota BEGIN "
    f"{_inserir('nota.atualizada', 'OLD.id_nota')} END",
    # --- participante/produto alterados: todas as notas que os usam mudaram
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_part_upd AFTER UPDATE ON participante BEGIN "
    + _inserir_para_varias("nota.atualizada",
                           "SELECT id_nota FROM nota_fiscal "
                           "WHERE id_vendedor = NEW.id_participante OR id_comprador = NEW.id_participante")
    + " END",
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_prod_upd AFTER UPDATE ON produto BEGIN "
    + _inserir_para_varias("nota.atualizada",
                           "SELECT DISTINCT id_nota FROM item_nota WHERE id_produto = NEW.id_produto")
    + " END",
    # --- pendências por nota (parcial: só as linhas ainda não aplicadas)
    "CREATE INDEX IF NOT EXISTS ix_outbox_abertos ON outbox_evento (aggregate_id) WHERE aplicado_em IS NULL",
]


# [T1.2] Estritas e com espera por bloqueio: usam `config.exigir_banco_relacional` (não criam arquivo vazio se o caminho não
# existe; ver tests/test_inicializacao_banco.py) e `timeout=config.SQLITE_TIMEOUT_S` (publicador, consumidor e API leem e
# gravam o outbox ao mesmo tempo que o desktop escreve). `instalar` é idempotente e roda em todo start, chamada por
# `controle.preparar_banco` (servidor, publicador, consumidor); o comando `--instalar` abaixo deixa de ser necessário.
# [E2 T7.2] Falta, deste item (SEM REF-A, RECOMENDADO): reservar o id 1 do outbox. Depois de criar a tabela, execute (idempotente):
#     INSERT INTO sqlite_sequence(name, seq) SELECT 'outbox_evento', 1
#     WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'outbox_evento');
# Motivo: numa base nova o outbox está vazio, V0 = 0, e a carga grava com versão mínima 1. Sem a reserva, o PRIMEIRO evento real teria
# versão 1 == versão da carga e o Elasticsearch o rejeitaria (conflito), perdendo a primeira alteração. Com a reserva, o primeiro
# evento é o id 2. Testado no SQLite 3.45: o próximo `INSERT` recebe id 2.
def _garantir_colunas_de_falha(conn: sqlite3.Connection) -> None:
    existentes = {linha[1] for linha in conn.execute("PRAGMA table_info(outbox_evento)")}
    for coluna in COLUNAS_DE_FALHA:
        if coluna not in existentes:
            conn.execute(f"ALTER TABLE outbox_evento ADD COLUMN {coluna} TEXT")


def instalar(db_path=None) -> None:
    conn = sqlite3.connect(config.exigir_banco_relacional(db_path), timeout=config.SQLITE_TIMEOUT_S)
    try:
        with conn:
            conn.execute(DDL[0])
            _garantir_colunas_de_falha(conn)   # antes do índice parcial, que usa `aplicado_em`
            for comando in DDL[1:]:
                conn.execute(comando)
    finally:
        conn.close()


def conectar(db_path=None) -> sqlite3.Connection:
    conn = sqlite3.connect(config.exigir_banco_relacional(db_path), timeout=config.SQLITE_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# ---------------------------------------------------------------------------
# Leitura / agrupamento
# ---------------------------------------------------------------------------
# [E2 T7.2 T7.6] Pendente passa a ser `publicado_em IS NULL AND aplicado_em IS NULL AND falhou_em IS NULL`. Sem o filtro de
# `falhou_em`, uma nota que caiu na DLQ seria republicada em loop (RN18: a DLQ não bloqueia, mas só é reenviada na reativação ou pelo botão).
def buscar_pendentes(conn, limite: int = 500) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM outbox_evento WHERE publicado_em IS NULL ORDER BY id LIMIT ?", (limite,)
    ).fetchall()


# [E2 T7.2 RN23] Acrescente ao dicionário de cada grupo `"versao": ultima["id"]` (o id da ÚLTIMA linha do grupo). É essa a versão do evento.
# `publicador.montar_evento` deve usar `grupo["versao"]` em vez de `grupo["criado_em_ms"]`. Mantenha `ids` (todas as linhas cobertas).
def agrupar_por_nota(linhas) -> list[dict]:
    """Junta as linhas pendentes da MESMA nota em um único evento (nota criada com 3 itens gera 4
    linhas, mas só 1 evento `nota.criada`). Regras:
      * a última linha define o evento; se for `nota.excluida`, vale a exclusão;
      * senão, se alguma linha do grupo for `nota.criada`, o evento é `criada`; senão `atualizada`.
    Cada grupo traz: aggregate_id, event_type, event_id e criado_em_ms (da última linha) e `ids`
    (todas as linhas do outbox cobertas, para marcar como publicadas)."""
    grupos: "OrderedDict[int, list]" = OrderedDict()
    for linha in linhas:
        grupos.setdefault(linha["aggregate_id"], []).append(linha)
    resultado = []
    for aggregate_id, grupo in grupos.items():
        ultima = grupo[-1]
        if ultima["event_type"] == "nota.excluida":
            tipo = "nota.excluida"
        elif any(g["event_type"] == "nota.criada" for g in grupo):
            tipo = "nota.criada"
        else:
            tipo = "nota.atualizada"
        resultado.append({"aggregate_id": aggregate_id, "event_type": tipo,
                          "event_id": ultima["event_id"], "criado_em_ms": ultima["criado_em_ms"],
                          "ids": [g["id"] for g in grupo]})
    return resultado


# [E2 T7.3 T7.6 · FUNÇÕES NOVAS, copie do REF-A, linhas 144 a 200] Logo depois desta função entram:
#   marcar_aplicados(conn, id_nota, versao)   UPDATE ... SET aplicado_em=agora, falhou_em=NULL, erro=NULL
#                                             WHERE aggregate_id=? AND id<=? AND aplicado_em IS NULL
#   marcar_falha(conn, id_nota, versao, erro) mesmo filtro, grava falhou_em e erro[:500]
#   reabrir(conn, apenas_falhas=False)        publicado_em=NULL e limpa falha onde aplicado_em IS NULL (reenvio / reativação)
#   contar_pendentes(conn)                    COUNT(DISTINCT aggregate_id) sem aplicado e sem falha (notas, não linhas)
#   listar_falhas(conn, limite=100)           uma linha por nota com a última falha (alimenta /integracao)
#   situacao_da_nota(conn, id_nota)           'sincronizada' | 'pendente' | 'falha' (T7.7: aviso "sincronizando" do /crud)
# ARMADILHA: `marcar_aplicados` fecha as linhas anteriores da MESMA nota (`id <= versao`). Um evento antigo atrasado não pode
# reabrir nada. `contar_pendentes` conta NOTAS: o `consistente` só vira 1 quando chega a 0.
# SEM REF-A, a ser criada por quem fizer a carga em massa (RN25):
#   marcar_aplicados_ate(conn, v0)   UM único UPDATE: SET aplicado_em=agora, falhou_em=NULL, erro=NULL WHERE id <= v0 AND aplicado_em IS NULL
# Não filtre por `aggregate_id` e não faça um UPDATE por nota: são dezenas de milhares de linhas.
def marcar_publicados(conn, ids: list[int]) -> None:
    if not ids:
        return
    marcas = ",".join("?" * len(ids))
    with conn:
        conn.execute(f"UPDATE outbox_evento SET publicado_em = datetime('now') WHERE id IN ({marcas})", ids)


# [E2 T7.4 T7.11] Hoje abre a própria transação (`with conn`) e insere UM evento. O REF-A troca por `registrar_eventos(conn, tipo, ids_nota)`
# (`executemany`, SEM commit próprio: a transação é de quem chama). Isso permite gravar as 33.699 correções do `reconciliar` numa transação só,
# e permite à carga em massa registrar as notas que falharam (RN25) de uma vez. Os ids novos são > V0 (AUTOINCREMENT).
def registrar_evento(conn, tipo: str, id_nota: int) -> None:
    """Enfileira manualmente um evento (usado pela reconciliação para corrigir divergências)."""
    with conn:
        conn.execute(
            f"INSERT INTO outbox_evento (event_id, event_type, aggregate_id, criado_em_ms) "
            f"VALUES (lower(hex(randomblob(16))), ?, ?, {_MS})", (tipo, id_nota))


# ---------------------------------------------------------------------------
# Snapshot de UMA nota (mesmo formato de integrador.montar_documentos)
# ---------------------------------------------------------------------------
# [E2 T7.1 T7.9 RN24] Este é o FORMATO OFICIAL do documento (o da fila). Dois ajustes: REMOVER a chave "origem" do dicionário retornado.
# A carga em massa (T7.9) deve montar o MESMO dicionário (mesmas chaves, mesmos tipos, itens ordenados por id_produto). ARMADILHA:
# `integrador.reconciliar` compara o documento do Elasticsearch com o do SQLite por assinatura JSON; se o gerador em lotes e esta função
# divergirem em UMA chave, TODAS as notas aparecem como "divergentes" e viram eventos. Ideal: uma função pura
# `documento_de_linhas(nota, vendedor, comprador, itens)` usada pelas duas, e um teste que compara as duas para algumas notas.
def montar_documento_nota(conn, id_nota: int) -> dict | None:
    nota = conn.execute(
        "SELECT id_nota, data_emissao, valor_total, id_vendedor, id_comprador "
        "FROM nota_fiscal WHERE id_nota = ?", (id_nota,)).fetchone()
    if nota is None:
        return None

    def participante(id_p):
        r = conn.execute("SELECT id_participante, nome, documento FROM participante "
                         "WHERE id_participante = ?", (id_p,)).fetchone()
        return dict(r)

    itens = [dict(r) for r in conn.execute(
        """SELECT i.id_produto, p.nome_produto, p.gtin, p.unidade,
                  i.quantidade, i.valor_unitario, i.valor_total
           FROM item_nota i JOIN produto p ON p.id_produto = i.id_produto
           WHERE i.id_nota = ? ORDER BY i.id_produto""", (id_nota,))]
    return {"id_nota": nota["id_nota"], "origem": "relacional",
            "data_emissao": nota["data_emissao"], "valor_total": nota["valor_total"],
            "vendedor": participante(nota["id_vendedor"]),
            "comprador": participante(nota["id_comprador"]), "itens": itens}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Outbox transacional (SQLite)")
    ap.add_argument("--instalar", action="store_true", help="cria a tabela e os triggers")
    ap.add_argument("--status", action="store_true", help="mostra quantos eventos estão pendentes")
    a = ap.parse_args()
    if a.instalar:
        instalar()
        print("[outbox] tabela e triggers instalados em", config.DB_RELACIONAL_PATH)
    if a.status:
        c = conectar()
        print("[outbox] pendentes:", c.execute(
            "SELECT COUNT(*) FROM outbox_evento WHERE publicado_em IS NULL").fetchone()[0])
