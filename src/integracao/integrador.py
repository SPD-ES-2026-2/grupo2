"""
Middleware integrador: relacional (SQLite db_relacional) <-> Elasticsearch.
- Integrante 2: carga inicial relacional -> Elastic (PRONTA). Rode na raiz do projeto:
      python -m src.integracao.integrador            # ou: infra/iniciar.sh --popular
- Integrante 7: (a) normalização dos dados sujos; (b) sentido Elastic -> relacional.

REGRA DA CARGA RELACIONAL -> ELASTIC
  Toda vez que roda, o índice é APAGADO e recriado vazio, e só então entram os dados do
  relacional: tudo que estava antes no Elastic deixa de existir (o que vale é o novo).
  Notas criadas só no Elastic (origem="elastico") e ainda não levadas ao relacional também
  somem: ver observação no guia do integrante 7.

MAPPING: definido em src/persistencia/odm.py (NotaFiscalDoc, ParticipanteDoc, ItemNotaDoc);
  árvore completa no topo desse arquivo e no README.md.
  _id do documento = id_nota (string) -> reexecutar não duplica.

NORMALIZAÇÃO (TODO do integrante 7)
  Hoje a carga copia os dados CRUS do relacional (quantidade e valor_unitario seguem como
  texto; o Elastic os converte para double ao indexar). A normalização entra pela função
  `normalizar_nota`, que já é chamada no pipeline. REGRA: a função possui o parâmetro
  `desativar_normalizacao`; quando True ela NÃO mexe em nada; os dados só são normalizados
  quando o parâmetro é False. Na linha de comando: `--normalizar` liga a normalização.
"""
# [E2 T7.1 T7.9 T7.10 T7.11 · MAPA DESTE ARQUIVO] REF-A: src/integracao/integrador.py (98 linhas contra 384). É o arquivo que MAIS encolhe:
#   SAI:     normalizar_nota, sincronizar_relacional_para_elastic, tudo de ELASTIC -> RELACIONAL (_Resolvedor,
#            sincronizar_elastic_para_relacional, _texto_numero), bootstrap_relacional_para_elastic, e o CLI (--sentido/--normalizar/--corrigir).
#   FICA:    montar_documentos (sem origem/normalização), _ler_documentos_elastic, _assinatura, reconciliar (sem origem; sem normalizar).
#   ENTRA:   preparar_indice, recriar_indice (REF-A) e, SEM REF-A, a CARGA EM MASSA (T7.9 a T7.11): gerar_documentos_em_lotes + carga_em_massa.
# Regra de ouro (RN11 RN17): este módulo só LÊ o SQLite. Na operação normal nunca grava no Elasticsearch; a única exceção é a carga em massa.
import argparse
import json
import sqlite3
from collections import defaultdict

from elasticsearch import helpers

from src import config
from src.integracao import outbox
from src.integracao.normalizador import (limpar_documento, limpar_gtin,  # noqa: F401
                                         normalizar_documento, normalizar_texto)
from src.persistencia import odm


# ---------------------------------------------------------------------------
# NORMALIZAÇÃO  (Integrante 7: implemente)
# ---------------------------------------------------------------------------
# [E2 T7.1 RN19] REMOVER a função e o import de `normalizador` acima. Não deixe uma versão "desligada" por compatibilidade: o consumidor
# e os testes que a chamam também são removidos (ver consumidor.py e tests/). O parâmetro `desativar_normalizacao` desaparece de todas as assinaturas.
def normalizar_nota(doc: dict, desativar_normalizacao: bool = True) -> dict:
    """
    Recebe UM documento (já no formato do mapping) e devolve o documento normalizado.

    Parâmetro `desativar_normalizacao`:
        True  -> devolve `doc` exatamente como veio (nenhuma normalização).   [padrão atual]
        False -> aplica a normalização abaixo.
    (Ao concluir, o integrante 7 pode inverter o padrão, mas o parâmetro deve continuar existindo.)

    A fazer quando desativar_normalizacao == False (usar `limpar_documento` acima):
      * vendedor/comprador.documento: remover máscara e prefixos ("CNPJ:", pontos, traços,
        barras, espaços), completar zeros à esquerda (11 = PF, 14 = PJ) e preencher
        vendedor/comprador.tipo_pessoa ('PF'/'PJ'). Há documentos com 13 dígitos (zero perdido).
      * itens[].gtin: só dígitos; válido apenas com 8, 12, 13 ou 14 dígitos (senão None).
      * vendedor/comprador.nome e itens[].nome_produto: remover espaços extras (início/fim e
        duplicados) e padronizar caixa/acentuação.
      * itens[].quantidade e valor_unitario: converter o texto para float.
      * data_emissao: garantir 'AAAA-MM-DD'.
      Não altere a estrutura (o mapping é strict: campos novos além de tipo_pessoa são rejeitados).
    """
    if desativar_normalizacao:
        return doc
    return normalizar_documento(doc)  # regras em src/integracao/normalizador.py


# ---------------------------------------------------------------------------
# Relacional -> documentos
# ---------------------------------------------------------------------------
# [E2 T7.1 T7.9] Remover o parâmetro e a chamada a `normalizar_nota`; remover `"origem": "relacional"` do documento. Continua servindo a
# `reconciliar` e aos testes. ARMADILHA: lê o banco INTEIRO na memória (a especificação aceita isso para a reconciliação, "fica de fora desta entrega").
# A carga em massa NÃO pode usar esta função: usa o gerador em lotes (RN24). Adicione `timeout=30` ao `sqlite3.connect` (REF-A).
def montar_documentos(db_path=None, desativar_normalizacao: bool = True) -> list[dict]:
    """Lê o SQLite (JOINs em memória, 3 consultas) e devolve 1 documento por nota fiscal."""
    conn = sqlite3.connect(config.exigir_banco_relacional(db_path), timeout=config.SQLITE_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    try:
        participantes = {
            r["id_participante"]: {"id_participante": r["id_participante"],
                                   "nome": r["nome"], "documento": r["documento"]}
            for r in conn.execute("SELECT id_participante, nome, documento FROM participante")
        }
        itens_por_nota = defaultdict(list)
        for r in conn.execute(
            """SELECT i.id_nota, i.id_produto, p.nome_produto, p.gtin, p.unidade,
                      i.quantidade, i.valor_unitario, i.valor_total
               FROM item_nota i JOIN produto p ON p.id_produto = i.id_produto
               ORDER BY i.id_nota, i.id_produto"""
        ):
            itens_por_nota[r["id_nota"]].append({
                "id_produto": r["id_produto"],
                "nome_produto": r["nome_produto"],
                "gtin": r["gtin"],
                "unidade": r["unidade"],
                "quantidade": r["quantidade"],
                "valor_unitario": r["valor_unitario"],
                "valor_total": r["valor_total"],
            })

        docs = []
        for n in conn.execute(
            "SELECT id_nota, data_emissao, valor_total, id_vendedor, id_comprador "
            "FROM nota_fiscal ORDER BY id_nota"
        ):
            doc = {
                "id_nota": n["id_nota"],
                "origem": "relacional",
                "data_emissao": n["data_emissao"],
                "valor_total": n["valor_total"],
                # dict(...) copia: vendedor e comprador podem ser o mesmo participante em notas
                # diferentes e a normalização não pode contaminar outros documentos.
                "vendedor": dict(participantes[n["id_vendedor"]]),
                "comprador": dict(participantes[n["id_comprador"]]),
                "itens": itens_por_nota.get(n["id_nota"], []),
            }
            docs.append(normalizar_nota(doc, desativar_normalizacao))
        return docs
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# RELACIONAL -> ELASTIC  (pronto)
# ---------------------------------------------------------------------------
# [E2 T7.5 T7.10 RN22] REMOVER. Esta função apaga o índice e grava em série, sem versão. Sua substituta é `carga_em_massa` (comentário ao final do arquivo).
def sincronizar_relacional_para_elastic(db_path=None, es=None,
                                        desativar_normalizacao: bool = True) -> dict:
    """
    1) lê o relacional e monta os documentos (falha antes de apagar qualquer coisa);
    2) APAGA e recria o índice (dados antigos do Elastic somem);
    3) grava tudo em lote (odm.create_notas_doc_em_lote, _id = id_nota);
    4) dá refresh e confere a contagem.
    """
    es = es or odm.get_client()
    docs = montar_documentos(db_path, desativar_normalizacao)

    odm.recriar_indice(es)
    gravados = odm.create_notas_doc_em_lote(docs)
    es.indices.refresh(index=config.ES_INDEX)

    total_es = es.count(index=config.ES_INDEX)["count"]
    resumo = {"notas_no_relacional": len(docs), "gravados": gravados, "documentos_no_elastic": total_es}
    print(f"[integrador] relacional -> elastic: {resumo}")
    if total_es != len(docs):
        print("[integrador] ATENÇÃO: contagens diferentes! Verifique erros de mapping.")
    return resumo


# ---------------------------------------------------------------------------
# ELASTIC -> RELACIONAL
# ---------------------------------------------------------------------------
# [E2 T7.1] DAQUI ATÉ `bootstrap_relacional_para_elastic` (inclusive) fica o sentido ELASTIC -> RELACIONAL: REMOVER `_texto_numero`, `_Resolvedor`,
# `sincronizar_elastic_para_relacional` e `bootstrap_relacional_para_elastic`. MANTER apenas `_ler_documentos_elastic` (a `reconciliar` usa).
# Depois de removido, nenhuma nota "nasce" no Elasticsearch (RN17); toda nota tem `id_nota` gerado pelo SQLite.
def _ler_documentos_elastic(es):
    """Todos os documentos do índice (scroll). Isolado numa função para facilitar testes."""
    return helpers.scan(es, index=config.ES_INDEX, query={"query": {"match_all": {}}})


def _texto_numero(valor: float) -> str:
    """6.0 -> '6' ; 2419.32 -> '2419.32' (quantidade/valor_unitario são VARCHAR no relacional)."""
    return str(int(valor)) if float(valor).is_integer() else str(valor)


class _Resolvedor:
    """Resolve entidades por CHAVE NATURAL (sem duplicar) usando UMA conexão/transação."""

    def __init__(self, conn, relatorio):
        self.conn, self.rel = conn, relatorio
        self.participantes = {}      # documento só com dígitos -> id_participante
        self.produtos_gtin = {}      # gtin válido -> id_produto
        self.produtos_nome = {}      # (nome normalizado, unidade) -> id_produto
        for id_p, doc in conn.execute(
                "SELECT id_participante, documento FROM participante ORDER BY id_participante"):
            self.participantes.setdefault(limpar_documento(doc)[0], id_p)   # mantém o 1º (nome já existente)
        for id_p, nome, gtin, un in conn.execute(
                "SELECT id_produto, nome_produto, gtin, unidade FROM produto ORDER BY id_produto"):
            if limpar_gtin(gtin):
                self.produtos_gtin.setdefault(limpar_gtin(gtin), id_p)
            self.produtos_nome.setdefault((normalizar_texto(nome), normalizar_texto(un)), id_p)

    def participante(self, p: dict) -> int:
        chave = p["documento"]
        if chave not in self.participantes:
            cur = self.conn.execute("INSERT INTO participante (nome, documento) VALUES (?, ?)",
                                    (p["nome"], chave))
            self.participantes[chave] = cur.lastrowid
            self.rel["participantes_novos"] += 1
        return self.participantes[chave]

    def produto(self, item: dict) -> int:
        gtin = limpar_gtin(item.get("gtin"))
        unidade = normalizar_texto(item.get("unidade")) or "UN"      # unidade é NOT NULL
        nome = normalizar_texto(item.get("nome_produto"))
        achado = self.produtos_gtin.get(gtin) if gtin else self.produtos_nome.get((nome, unidade))
        if achado is not None:
            return achado
        cur = self.conn.execute("INSERT INTO produto (nome_produto, gtin, unidade) VALUES (?, ?, ?)",
                                (nome, gtin, unidade))
        if gtin:
            self.produtos_gtin[gtin] = cur.lastrowid
        self.produtos_nome.setdefault((nome, unidade), cur.lastrowid)
        self.rel["produtos_novos"] += 1
        return cur.lastrowid

    def nota(self, doc: dict, id_vendedor: int, id_comprador: int) -> tuple[int, bool]:
        """(id_nota, criada_agora). id_nota informado e existente / chave natural existente -> reutiliza."""
        if doc.get("id_nota") is not None:
            if self.conn.execute("SELECT 1 FROM nota_fiscal WHERE id_nota = ?", (doc["id_nota"],)).fetchone():
                return int(doc["id_nota"]), False
        else:
            achada = self.conn.execute(
                "SELECT id_nota FROM nota_fiscal WHERE data_emissao = ? AND valor_total = ? "
                "AND id_vendedor = ? AND id_comprador = ?",
                (doc["data_emissao"], doc["valor_total"], id_vendedor, id_comprador)).fetchone()
            if achada:
                return achada[0], False
        cur = self.conn.execute(
            "INSERT INTO nota_fiscal (id_nota, data_emissao, valor_total, id_vendedor, id_comprador) "
            "VALUES (?, ?, ?, ?, ?)",
            (doc.get("id_nota"), doc["data_emissao"], doc["valor_total"], id_vendedor, id_comprador))
        return cur.lastrowid, True

    def item(self, id_nota: int, id_produto: int, item: dict) -> bool:
        qtd, unit = item.get("quantidade"), item.get("valor_unitario")
        if qtd is None or unit is None:
            return False
        total = item.get("valor_total")
        total = round(qtd * unit, 2) if total is None else total
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO item_nota (id_nota, id_produto, quantidade, valor_unitario, valor_total) "
            "VALUES (?, ?, ?, ?, ?)", (id_nota, id_produto, _texto_numero(qtd), _texto_numero(unit), total))
        return cur.rowcount == 1


def sincronizar_elastic_para_relacional(db_path=None, es=None) -> dict:
    """
    Leva para o SQLite as notas criadas direto no Elastic (origem="elastico"). IDEMPOTENTE.

    * origem == "relacional": IGNORADAS (decisão: o SQLite é a fonte da verdade dessas notas;
      alterações nelas chegam pelos eventos do outbox, não por esta importação).
    * origem == "elastico": normaliza -> resolve participante/produto por chave natural ->
      insere nota e itens. UMA conexão, UMA transação; qualquer erro -> rollback de tudo.
    * Item repetido (mesmo produto 2x na mesma nota) colide na PK: o 2º é IGNORADO e contado
      em `itens_ignorados`.
    * Só DEPOIS do commit o documento do Elastic é regravado com _id = novo id_nota e
      origem="relacional" (e o documento antigo, de _id automático, é removido). Se isso falhar,
      basta rodar de novo: a chave natural da nota evita duplicar no SQLite.
    """
    es = es or odm.get_client()
    rel = dict.fromkeys(("lidos", "notas_inseridas", "notas_ja_existentes", "participantes_novos",
                         "produtos_novos", "itens_inseridos", "itens_ignorados",
                         "ignorados_origem_relacional", "invalidos"), 0)
    rel["erros"] = []
    pendentes_elastic = []           # (_id antigo, id_nota novo, documento final)

    conn = sqlite3.connect(config.exigir_banco_relacional(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        r = _Resolvedor(conn, rel)
        for hit in _ler_documentos_elastic(es):
            rel["lidos"] += 1
            fonte = hit["_source"]
            if fonte.get("origem") == "relacional":
                rel["ignorados_origem_relacional"] += 1
                continue
            try:
                doc = normalizar_nota(fonte, desativar_normalizacao=False)
                odm.validar_nota(doc, estrito=True)
            except ValueError as erro:
                rel["invalidos"] += 1
                rel["erros"].append(f"{hit['_id']}: {erro}")
                continue

            id_v, id_c = r.participante(doc["vendedor"]), r.participante(doc["comprador"])
            id_nota, criada = r.nota(doc, id_v, id_c)
            doc["vendedor"]["id_participante"], doc["comprador"]["id_participante"] = id_v, id_c
            if criada:
                rel["notas_inseridas"] += 1
            else:
                rel["notas_ja_existentes"] += 1
            for item in doc.get("itens", []):
                id_p = r.produto(item)
                item["id_produto"] = id_p
                if criada:
                    rel["itens_inseridos" if r.item(id_nota, id_p, item) else "itens_ignorados"] += 1
            doc["id_nota"], doc["origem"] = id_nota, "relacional"
            pendentes_elastic.append((hit["_id"], id_nota, doc))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    for id_antigo, id_nota, doc in pendentes_elastic:      # já com o SQLite confirmado
        es.index(index=config.ES_INDEX, id=str(id_nota), document=doc)
        if str(id_antigo) != str(id_nota):
            es.delete(index=config.ES_INDEX, id=id_antigo)
    if pendentes_elastic:
        es.indices.refresh(index=config.ES_INDEX)
    print(f"[integrador] elastic -> relacional: { {k: v for k, v in rel.items() if k != 'erros'} }")
    return rel


# ---------------------------------------------------------------------------
# BOOTSTRAP (carga inicial segura) e SINCRONIZAÇÃO CONTÍNUA
# ---------------------------------------------------------------------------
def bootstrap_relacional_para_elastic(db_path=None, es=None, forcar: bool = False) -> dict:
    """Primeira carga completa SQLite -> Elastic (com normalização, igual aos eventos).
    Se o índice JÁ TEM documentos, recusa (RuntimeError), pois a rotina apaga o índice.
    Com forcar=True: antes de apagar, importa as notas só-do-Elastic para o SQLite
    (sincronizar_elastic_para_relacional), para não perder nada."""
    es = es or odm.get_client()
    existe = es.indices.exists(index=config.ES_INDEX)
    if existe and es.count(index=config.ES_INDEX)["count"] > 0:
        if not forcar:
            raise RuntimeError(
                f"O índice '{config.ES_INDEX}' já tem documentos: o bootstrap apagaria tudo. "
                "Use a sincronização contínua (consumidor) ou rode com --forcar.")
        sincronizar_elastic_para_relacional(db_path, es)
    return sincronizar_relacional_para_elastic(db_path, es, desativar_normalizacao=False)


# [E2 T7.4] No REF-A a assinatura compara os dois lados "como estão" (sem normalizar, sem mexer em `id_nota`). Como ambos os lados vêm do
# mesmo SQLite sem transformação, `quantidade`/`valor_unitario` são texto nos dois: a comparação é estável. Não converta tipos aqui.
def _assinatura(doc: dict) -> str:
    d = dict(doc)
    d["id_nota"] = None if d.get("id_nota") is None else str(d["id_nota"])
    return json.dumps(d, sort_keys=True, ensure_ascii=False, default=str)


# [E2 T7.4 RN16 RN17 CA10] Diferenças com o REF-A: (1) `corrigir=True` por padrão e usa `registrar_eventos` numa transação só; (2) chama
# `es.indices.refresh` antes de comparar (senão documentos recém-gravados parecem faltar); (3) sem `origem`, sem o campo "pendentes_de_importacao",
# sem normalização; (4) `faltando`/`sobrando`/`divergentes` como listas de ints. É a "correção das diferenças" da reativação e do start com
# índice já populado. O SQLite sempre prevalece: sobrando => `nota.excluida`; faltando => `nota.criada`; divergente => `nota.atualizada`.
# LIMITAÇÃO CONHECIDA (aceita pela especificação): carrega TODOS os documentos do Elasticsearch na memória a cada reinício. NÃO rode isto
# depois de uma carga em massa recém-concluída: o gerador já garantiu a igualdade, e a conta é cara (REF-A não distingue; aqui deve distinguir).
def reconciliar(db_path=None, es=None, corrigir: bool = False) -> dict:
    """Compara SQLite x Elastic (somente notas com origem relacional) e acusa divergências:
      faltando_no_elastic | sobrando_no_elastic | divergentes.
    corrigir=True NÃO escreve no Elastic: enfileira eventos no outbox para o fluxo normal
    (publicador -> RabbitMQ -> consumidor) consertar. É rede de segurança, não o mecanismo principal.
    Eventos ainda pendentes no outbox podem aparecer como divergência passageira."""
    es = es or odm.get_client()
    esperado = {d["id_nota"]: d for d in montar_documentos(db_path, desativar_normalizacao=False)}
    no_elastic, so_elastic = {}, 0
    for hit in _ler_documentos_elastic(es):
        if hit["_source"].get("origem") == "elastico":
            so_elastic += 1                      # ainda não importada: assunto do sync inverso
            continue
        no_elastic[str(hit["_id"])] = hit["_source"]

    faltando = sorted(i for i in esperado if str(i) not in no_elastic)
    sobrando = sorted(int(i) for i in no_elastic if i.isdigit() and int(i) not in esperado)
    divergentes = sorted(
        i for i in esperado if str(i) in no_elastic
        and _assinatura(normalizar_nota(no_elastic[str(i)], False)) != _assinatura(esperado[i]))
    rel = {"faltando_no_elastic": faltando, "sobrando_no_elastic": sobrando,
           "divergentes": divergentes, "pendentes_de_importacao": so_elastic}
    if corrigir and (faltando or sobrando or divergentes):
        conn = outbox.conectar(db_path)
        try:
            for tipo, ids in (("nota.criada", faltando), ("nota.excluida", sobrando),
                              ("nota.atualizada", divergentes)):
                for id_nota in ids:
                    outbox.registrar_evento(conn, tipo, id_nota)
        finally:
            conn.close()
    resumo = {k: (len(v) if isinstance(v, list) else v) for k, v in rel.items()}
    print(f"[integrador] reconciliação: {resumo}")
    return rel


# [E2 T7.9 T7.10 T7.11 RN21 a RN26 CA16 a CA19 · SEM REF-A · O QUE ESCREVER AQUI] Esboço da carga em massa (detalhes e armadilhas: seção "Carga em massa" da especificação):
#
#     def gerar_documentos_em_lotes(conn, tamanho=1000):          # T7.9
#         # `conn` JÁ está dentro da transação de leitura. Paginação por chave: WHERE n.id_nota > :ultimo ORDER BY n.id_nota LIMIT :tamanho.
#         # Uma consulta com DOIS JOINs em participante (vendedor e comprador); itens do lote por FAIXA (id_nota > primeiro-1 AND <= ultimo), nunca por IN(...).
#         # Monta o MESMO dicionário de outbox.montar_documento_nota (RN24). `yield` uma lista (lote) por vez; nunca o banco inteiro.
#
#     def carga_em_massa(db_path=None, es=None) -> dict:          # T7.10
#         1. controle.gravar("carga_em_andamento", 1) e controle.gravar("consistente", 0)   # ANTES de recriar o índice
#         2. índice recém-recriado e vazio (invariante: toda carga roda sobre índice novo)
#         3. guardar number_of_replicas/refresh_interval atuais; put_settings(refresh_interval="-1", number_of_replicas=0)
#         4. try: abrir conexão própria `isolation_level=None`, executar "BEGIN", e como PRIMEIRO comando
#               V0 = max(1, SELECT COALESCE(MAX(id),0) FROM outbox_evento)      # RN23: mesma transação que lê as notas
#            percorrer gerar_documentos_em_lotes(conn) -> parallel_bulk(version=V0, version_type="external"); coletar falhas
#            (HTTP 409 conta como sucesso); contar notas do SQLite NESTA transação; encerrar a leitura (COMMIT)
#         5. UM UPDATE: outbox.marcar_aplicados_ate(conn, V0)                                 # RN25
#         6. notas que falharam -> outbox.registrar_eventos(conn, "nota.criada", ids)       # ids > V0: seguem pela fila
#         7. finally: restaurar settings do índice (mesmo em erro) e `refresh`               # RN26
#         8. conferir `es.count` x contagem do passo 4; só então controle.gravar("carga_em_andamento", 0)
#     Quem chama é `publicador.sincronizar` (T7.11), em `asyncio.to_thread`, sem bloquear o laço de eventos.
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Integrador relacional <-> Elasticsearch")
    parser.add_argument("--sentido", default="bootstrap",
                        choices=["bootstrap", "relacional-para-elastic", "elastic-para-relacional",
                                 "reconciliar"],
                        help="bootstrap (padrão): carga inicial SEGURA; relacional-para-elastic: "
                             "carga antiga que APAGA o índice")
    parser.add_argument("--normalizar", action="store_true",
                        help="só para relacional-para-elastic: liga a normalização")
    parser.add_argument("--forcar", action="store_true",
                        help="bootstrap em índice que já tem dados (importa o que for só-Elastic antes)")
    parser.add_argument("--corrigir", action="store_true",
                        help="reconciliar: enfileira eventos no outbox para corrigir as divergências")
    args = parser.parse_args()
    try:
        config.exigir_banco_relacional()
    except FileNotFoundError as erro:
        parser.exit(1, f"{erro}\n")
    if args.sentido == "bootstrap":
        bootstrap_relacional_para_elastic(forcar=args.forcar)
    elif args.sentido == "relacional-para-elastic":
        sincronizar_relacional_para_elastic(desativar_normalizacao=not args.normalizar)
    elif args.sentido == "elastic-para-relacional":
        sincronizar_elastic_para_relacional()
    else:
        reconciliar(corrigir=args.corrigir)
