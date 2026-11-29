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
import argparse
import re
import sqlite3
from collections import defaultdict

from src import config
from src.persistencia import odm


def limpar_documento(doc: str) -> tuple[str, str]:
    """(código antigo, mantido para o integrante 7 reaproveitar em normalizar_nota)
    Remove máscaras/prefixos e retorna (documento_limpo, tipo_pessoa)."""
    digitos = re.sub(r"\D", "", doc or "")
    if len(digitos) <= 11:
        return digitos.zfill(11), "PF"
    return digitos.zfill(14), "PJ"


# ---------------------------------------------------------------------------
# NORMALIZAÇÃO  (Integrante 7: implemente)
# ---------------------------------------------------------------------------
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
    raise NotImplementedError("Integrante 7: implemente a normalização (veja a docstring).")


# ---------------------------------------------------------------------------
# Relacional -> documentos
# ---------------------------------------------------------------------------
def montar_documentos(db_path=None, desativar_normalizacao: bool = True) -> list[dict]:
    """Lê o SQLite (JOINs em memória, 3 consultas) e devolve 1 documento por nota fiscal."""
    conn = sqlite3.connect(db_path or config.DB_RELACIONAL_PATH)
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
# ELASTIC -> RELACIONAL  (Integrante 7: implemente)
# ---------------------------------------------------------------------------
def sincronizar_elastic_para_relacional(db_path=None, es=None) -> dict:
    """
    ======================== GUIA PARA O INTEGRANTE 7 ========================
    Objetivo: levar para o relacional o que existe no Elastic e ainda não está lá, SEM criar
    duplicatas. Deve ser IDEMPOTENTE: rodar duas vezes seguidas não altera nada na segunda.

    1. Ler os documentos:
         from elasticsearch import helpers
         for hit in helpers.scan(es, index=config.ES_INDEX, query={"query": {"match_all": {}}}):
             hit["_source"]
       - origem == "elastico" (criados pela API REST do integrante 5): ainda não existem no
         relacional; são os candidatos principais.
       - origem == "relacional": já têm id_nota. Decida e documente: ignorar ou aplicar update.

    2. Use UMA conexão sqlite3 (PRAGMA foreign_keys=ON) e uma única transação: commit no fim,
       rollback em qualquer erro. (As funções create_* de src/persistencia/orm.py abrem uma
       conexão por chamada; para a transação única, prefira SQL direto aqui.)

    3. Resolva as entidades por CHAVE NATURAL antes de inserir (SELECT primeiro):
       a) participante: chave = documento só com dígitos (veja limpar_documento). Existe ->
          reutilize o id; senão INSERT. O mesmo documento aparece com nomes diferentes no
          banco (163 casos): mantenha o nome já existente.
       b) produto: chave = gtin (se válido); senão (nome_produto, unidade). 'unidade' é NOT NULL.
       c) nota_fiscal: id_nota != None e já existe -> não reinsira. id_nota == None -> chave
          (data_emissao, valor_total, id_vendedor, id_comprador); existe -> reutilize;
          senão INSERT e use cursor.lastrowid.
       d) item_nota: PK (id_nota, id_produto) -> INSERT OR IGNORE / ON CONFLICT. Mesmo produto
          2x na mesma nota colide na PK: decida (somar ou ignorar) e registre no relatório.
          quantidade e valor_unitario são VARCHAR no relacional: grave str(valor).

    4. ANTI-DUPLICATA: após inserir uma nota nova, atualize o documento no Elastic:
         odm.update_nota_doc(hit["_id"], {"id_nota": novo_id, "origem": "relacional"}, refresh=True)
       Assim a próxima execução já a enxerga como sincronizada.

    5. Normalização: os dados lidos do Elastic devem passar por `normalizar_nota(doc,
       desativar_normalizacao=False)` ANTES de resolver as chaves naturais acima (senão
       "CNPJ: 12.345..." e "12345..." virariam participantes diferentes).

    6. Devolva e imprima um relatório: {"lidos", "notas_inseridas", "notas_ja_existentes",
       "participantes_novos", "produtos_novos", "itens_inseridos", "itens_ignorados"}.

    ATENÇÃO: a carga relacional -> Elastic APAGA o índice; notas só do Elastic que ainda não
    passaram por esta função se perdem. Sugestão: crie `sincronizar()` que roda esta função e
    em seguida sincronizar_relacional_para_elastic().
    ==========================================================================
    """
    raise NotImplementedError("Integrante 7: implemente seguindo o guia na docstring.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Integrador relacional <-> Elasticsearch")
    parser.add_argument("--sentido", choices=["relacional-para-elastic", "elastic-para-relacional"],
                        default="relacional-para-elastic")
    parser.add_argument("--normalizar", action="store_true",
                        help="liga a normalização (desativar_normalizacao=False); exige o trabalho do integrante 7")
    args = parser.parse_args()
    if args.sentido == "relacional-para-elastic":
        sincronizar_relacional_para_elastic(desativar_normalizacao=not args.normalizar)
    else:
        sincronizar_elastic_para_relacional()
