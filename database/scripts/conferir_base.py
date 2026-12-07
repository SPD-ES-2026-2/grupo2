"""
Confere o SQLite contra as regras RN01, RN03 e RN08 da especificação (T1.3, integrante 1). Só LÊ o banco.

Uso (na raiz do projeto):
    python -m database.scripts.conferir_base                     # confere database/db_relacional
    python -m database.scripts.conferir_base --banco outro.db    # confere outro arquivo
    python -m database.scripts.conferir_base --json              # saída para máquina
O código de saída é 0 quando não há violação e 1 quando há.

REGRAS CONFERIDAS
  RN01  toda nota tem vendedor, comprador e pelo menos 1 item (vendedor e comprador podem ser o mesmo).
  RN03  um produto aparece uma única vez por nota: a chave (id_nota, id_produto) é única e não há duplicata.
        Nota sem item também é violação de RN03 (o último item nunca pode ser excluído).
  RN08  item_nota.valor_total = quantidade x valor_unitario, com 2 casas e arredondamento comercial
        (meio para cima); nota_fiscal.valor_total = soma dos item_nota.valor_total gravados da nota.

O QUE O SQLITE GARANTE E O QUE NÃO GARANTE
  O esquema impõe sozinho: vendedor e comprador obrigatórios (NOT NULL + chave estrangeira) e a unicidade de
  (id_nota, id_produto) (chave primária). Ele NÃO impõe "pelo menos 1 item" nem os totais: esses dois dependem da
  camada ORM (T4.1 e T4.2). Por isso a conferência olha os dados, e não só o esquema.
"""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from src import config

CENTAVOS = Decimal("0.01")
TOLERANCIA = Decimal("0.005")   # valor_total é FLOAT no esquema: aceita só erro de representação, não de centavos
EXEMPLOS_POR_REGRA = 10


def calcular_total_item(quantidade: str, valor_unitario: str) -> Decimal:
    """RN08: quantidade x valor unitário, 2 casas, arredondamento comercial (meio para cima).

    Os dois valores são TEXTO no SQLite. Texto que não é número levanta `InvalidOperation`.
    """
    return (Decimal(str(quantidade).strip()) * Decimal(str(valor_unitario).strip())).quantize(CENTAVOS, ROUND_HALF_UP)


def _guardar(resultado: dict, regra: str, exemplo: dict) -> None:
    resultado["regras"][regra]["violacoes"] += 1
    amostra = resultado["regras"][regra]["exemplos"]
    if len(amostra) < EXEMPLOS_POR_REGRA:
        amostra.append(exemplo)


def conferir(db_path=None) -> dict:
    """Confere RN01, RN03 e RN08 e devolve o relatório (dicionário simples, serializável em JSON)."""
    caminho = config.exigir_banco_relacional(db_path)
    resultado: dict = {"banco": str(caminho), "totais": {}, "regras": {}}
    for regra in ("RN01.vendedor_comprador", "RN01.pelo_menos_1_item", "RN03.chave_unica",
                  "RN03.item_duplicado", "RN08.valor_total_do_item", "RN08.valor_total_da_nota",
                  "RN08.valores_nao_numericos"):
        resultado["regras"][regra] = {"violacoes": 0, "exemplos": []}

    with closing(sqlite3.connect(caminho, timeout=config.SQLITE_TIMEOUT_S)) as conn:
        conn.execute("PRAGMA query_only = ON")   # a conferência nunca grava
        conn.row_factory = sqlite3.Row
        um = lambda sql: conn.execute(sql).fetchone()[0]   # noqa: E731
        resultado["totais"] = {
            "notas": um("SELECT COUNT(*) FROM nota_fiscal"),
            "itens": um("SELECT COUNT(*) FROM item_nota"),
            "participantes": um("SELECT COUNT(*) FROM participante"),
            "produtos": um("SELECT COUNT(*) FROM produto"),
            "notas_com_mesmo_vendedor_e_comprador": um(
                "SELECT COUNT(*) FROM nota_fiscal WHERE id_vendedor = id_comprador"),
        }

        # --- RN01: vendedor e comprador existem (nulos ou apontando para participante inexistente)
        for linha in conn.execute(
            """SELECT n.id_nota, n.id_vendedor, n.id_comprador FROM nota_fiscal n
               WHERE n.id_vendedor IS NULL OR n.id_comprador IS NULL
                  OR NOT EXISTS (SELECT 1 FROM participante p WHERE p.id_participante = n.id_vendedor)
                  OR NOT EXISTS (SELECT 1 FROM participante p WHERE p.id_participante = n.id_comprador)"""):
            _guardar(resultado, "RN01.vendedor_comprador", dict(linha))

        # --- RN01 (e último item de RN03): ao menos um item
        for linha in conn.execute(
            """SELECT n.id_nota FROM nota_fiscal n
               WHERE NOT EXISTS (SELECT 1 FROM item_nota i WHERE i.id_nota = n.id_nota)"""):
            _guardar(resultado, "RN01.pelo_menos_1_item", dict(linha))

        # --- RN03: a chave (id_nota, id_produto) é única no esquema e não há par repetido nos dados
        chave_unica = any(
            [c[2] for c in conn.execute(f"PRAGMA index_info('{ix[1]}')")] == ["id_nota", "id_produto"]
            for ix in conn.execute("PRAGMA index_list('item_nota')") if ix[2])
        if not chave_unica:
            _guardar(resultado, "RN03.chave_unica", {"problema": "item_nota sem chave única (id_nota, id_produto)"})
        for linha in conn.execute(
            "SELECT id_nota, id_produto, COUNT(*) AS vezes FROM item_nota "
            "GROUP BY id_nota, id_produto HAVING COUNT(*) > 1"):
            _guardar(resultado, "RN03.item_duplicado", dict(linha))

        # --- RN08: totais dos itens e das notas
        soma_por_nota: dict[int, Decimal] = {}   # soma dos totais GRAVADOS dos itens de cada nota
        for linha in conn.execute(
            "SELECT id_nota, id_produto, quantidade, valor_unitario, valor_total FROM item_nota"):
            gravado = Decimal(repr(float(linha["valor_total"])))
            soma_por_nota[linha["id_nota"]] = soma_por_nota.get(linha["id_nota"], Decimal(0)) + gravado
            try:
                esperado = calcular_total_item(linha["quantidade"], linha["valor_unitario"])
            except (InvalidOperation, ValueError, TypeError):
                _guardar(resultado, "RN08.valores_nao_numericos", {
                    "id_nota": linha["id_nota"], "id_produto": linha["id_produto"],
                    "quantidade": linha["quantidade"], "valor_unitario": linha["valor_unitario"]})
                continue
            if abs(gravado - esperado) >= TOLERANCIA:
                _guardar(resultado, "RN08.valor_total_do_item", {
                    "id_nota": linha["id_nota"], "id_produto": linha["id_produto"],
                    "quantidade": linha["quantidade"], "valor_unitario": linha["valor_unitario"],
                    "gravado": float(linha["valor_total"]), "esperado": str(esperado)})

        for linha in conn.execute("SELECT id_nota, valor_total FROM nota_fiscal"):
            if linha["id_nota"] not in soma_por_nota:
                continue   # nota sem itens: já relatada em RN01
            esperado = soma_por_nota[linha["id_nota"]]
            gravado = Decimal(repr(float(linha["valor_total"])))
            if abs(gravado - esperado) >= TOLERANCIA:
                _guardar(resultado, "RN08.valor_total_da_nota", {
                    "id_nota": linha["id_nota"], "gravado": float(linha["valor_total"]),
                    "soma_dos_itens": str(esperado)})

    resultado["conforme"] = all(r["violacoes"] == 0 for r in resultado["regras"].values())
    return resultado


def formatar(resultado: dict) -> str:
    t = resultado["totais"]
    linhas = [f"Banco: {resultado['banco']}",
              f"Notas: {t['notas']:,} | itens: {t['itens']:,} | participantes: {t['participantes']:,} | "
              f"produtos: {t['produtos']:,}".replace(",", "."),
              f"Notas em que vendedor e comprador são o mesmo participante: {t['notas_com_mesmo_vendedor_e_comprador']}",
              ""]
    for regra, dados in resultado["regras"].items():
        marca = "OK " if dados["violacoes"] == 0 else "ERRO"
        linhas.append(f"[{marca}] {regra}: {dados['violacoes']} violação(ões)")
        linhas += [f"         ex.: {exemplo}" for exemplo in dados["exemplos"]]
    linhas += ["", "Resultado: " + ("a base está de acordo com RN01, RN03 e RN08." if resultado["conforme"]
                                    else "a base TEM violações (veja acima).")]
    return "\n".join(linhas)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Confere o SQLite contra RN01, RN03 e RN08 (somente leitura).")
    ap.add_argument("--banco", help="arquivo SQLite (padrão: o configurado em DB_RELACIONAL_PATH)")
    ap.add_argument("--json", action="store_true", help="imprime o relatório em JSON")
    args = ap.parse_args(argv)
    try:
        resultado = conferir(args.banco)
    except FileNotFoundError as erro:
        print(erro, file=sys.stderr)
        return 2
    print(json.dumps(resultado, ensure_ascii=False, indent=2) if args.json else formatar(resultado))
    return 0 if resultado["conforme"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
