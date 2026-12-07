"""
Normalização dos documentos de nota fiscal (Moisés).

Função pública: `normalizar_nota(doc)`. É PURA (não altera o dict recebido) e IDEMPOTENTE
(normalizar duas vezes dá o mesmo resultado). Não cria campos fora do mapping strict; o único
campo "novo" é `tipo_pessoa` em vendedor/comprador, previsto no mapping.

Decisão de padronização de texto: nomes de participantes e de produtos ficam em MAIÚSCULAS,
sem acento e sem espaços extras (é o padrão que já predomina na base de participantes).
Se o grupo preferir outro padrão, só `normalizar_texto` precisa mudar.
"""
# [E2 T7.1 RN19 · ARQUIVO A REMOVER] Este módulo inteiro sai do projeto: nenhuma normalização em Python antes do Elasticsearch.
# O documento no Elasticsearch deve ser IDÊNTICO ao do SQLite (CA12): documento com máscara continua com máscara; o acento fica; quantidade e
# valor unitário continuam texto. A busca sem acento e por dígitos funciona pelos analyzers do índice (odm.py), que ficam.
# Quem importa daqui (remover junto): integrador.py (import e `_Resolvedor`), consumidor.py (via `integrador.normalizar_nota`),
# tests/test_integracao.py (3 primeiros testes e import) e tests/test_persistencia.py::test_normalizar_nota_desativada_...
# `git rm` o arquivo no MESMO commit que remove esses usos, senão os imports quebram a suíte inteira.
import copy
import re
import unicodedata
from datetime import date, datetime

GTIN_TAMANHOS_VALIDOS = (8, 12, 13, 14)


# ---------------------------------------------------------------------------
# Peças pequenas (cada uma cobre um requisito)
# ---------------------------------------------------------------------------
def so_digitos(valor) -> str:
    """Remove tudo que não é dígito ('CNPJ: 12.345.678/0001-90' -> '12345678000190')."""
    return re.sub(r"\D", "", "" if valor is None else str(valor))


def limpar_documento(doc) -> tuple[str, str]:
    """Devolve (documento só com dígitos e zeros à esquerda, 'PF' | 'PJ').
    <= 11 dígitos -> PF (completa para 11); acima -> PJ (completa para 14,
    o que corrige os CNPJs de 13 dígitos que perderam o zero inicial)."""
    digitos = so_digitos(doc)
    if len(digitos) <= 11:
        return digitos.zfill(11), "PF"
    return digitos.zfill(14), "PJ"


def limpar_gtin(gtin) -> str | None:
    """Só dígitos; válido apenas com 8, 12, 13 ou 14 dígitos (senão None)."""
    digitos = so_digitos(gtin)
    return digitos if len(digitos) in GTIN_TAMANHOS_VALIDOS else None


def normalizar_texto(texto) -> str | None:
    """Sem acento, MAIÚSCULAS, sem espaços nas pontas e sem espaços duplicados."""
    if texto is None:
        return None
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", str(texto))
                         if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", sem_acento).strip().upper()


def para_numero(valor) -> float | None:
    """'2419.32' -> 2419.32 | '1.234,56' -> 1234.56 | '12,5' -> 12.5 | inválido/vazio -> None."""
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = re.sub(r"[^\d,.\-]", "", str(valor))
    if not texto:
        return None
    if "," in texto:                       # formato brasileiro: ponto = milhar, vírgula = decimal
        texto = texto.replace(".", "").replace(",", ".")
    try:
        return float(texto)
    except ValueError:
        return None


def padronizar_data(valor) -> str | None:
    """Devolve 'AAAA-MM-DD'. Aceita date/datetime, 'AAAA-MM-DD', 'AAAA/MM/DD',
    'DD/MM/AAAA', 'DD-MM-AAAA' e ISO com hora. Data inválida -> ValueError."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    texto = str(valor).strip()
    for formato, tamanho in (("%Y-%m-%d", 10), ("%Y/%m/%d", 10), ("%d/%m/%Y", 10), ("%d-%m-%Y", 10)):
        try:
            return datetime.strptime(texto[:tamanho], formato).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Data inválida: {valor!r}")


# ---------------------------------------------------------------------------
# Normalização do documento inteiro
# ---------------------------------------------------------------------------
def _normalizar_participante(p):
    if not isinstance(p, dict):
        return p
    if p.get("nome") is not None:
        p["nome"] = normalizar_texto(p["nome"])
    if p.get("documento") not in (None, ""):
        p["documento"], p["tipo_pessoa"] = limpar_documento(p["documento"])
    return p


def _normalizar_item(item):
    if not isinstance(item, dict):
        return item
    if "gtin" in item:
        item["gtin"] = limpar_gtin(item["gtin"])
    if item.get("nome_produto") is not None:
        item["nome_produto"] = normalizar_texto(item["nome_produto"])
    for campo in ("quantidade", "valor_unitario", "valor_total"):
        if campo in item:
            item[campo] = para_numero(item[campo])
    return item


def normalizar_documento(doc: dict) -> dict:
    """Devolve uma CÓPIA normalizada de `doc` (formato do mapping do Elastic)."""
    novo = copy.deepcopy(doc)
    if "data_emissao" in novo:
        novo["data_emissao"] = padronizar_data(novo["data_emissao"])
    if "valor_total" in novo:
        novo["valor_total"] = para_numero(novo["valor_total"])
    for papel in ("vendedor", "comprador"):
        if papel in novo:
            _normalizar_participante(novo[papel])
    if isinstance(novo.get("itens"), list):
        novo["itens"] = [_normalizar_item(i) for i in novo["itens"]]
    return novo
