"""Ranqueamento fuzzy (rapidfuzz) dos valores candidatos devolvidos pelo Elastic."""
import re
import unicodedata

from rapidfuzz import fuzz, process, utils


def _weighted_scorer(s1, s2, processor=None, **kwargs) -> float:
    """70 % ratio (strings inteiras) + 30 % partial_ratio (melhor substring)."""
    if processor:
        s1 = processor(s1)
        s2 = processor(s2)
    return fuzz.ratio(s1, s2) * 0.7 + fuzz.partial_ratio(s1, s2) * 0.3


def processor_texto(s) -> str:
    """Mesma normalização do índice (minúsculas + sem acento) + limpeza padrão do rapidfuzz."""
    if s is None:
        return ""
    s = unicodedata.normalize("NFD", str(s))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return utils.default_process(s)


def processor_codigo(s) -> str:
    """Só dígitos, sem zeros à esquerda (equivale ao subcampo .digitos do índice)."""
    if s is None:
        return ""
    return re.sub(r"^0+(?!$)", "", re.sub(r"\D", "", str(s)))


def ranquear(termo: str, valores: list[str], tipo: str, min_score: float,
             limite: int | None) -> list[dict]:
    """Devolve [{'valor', 'score'}] com score >= min_score, do maior para o menor."""
    proc = processor_codigo if tipo == "codigo" else processor_texto
    if not valores or not proc(termo):
        return []
    res = process.extract(termo, valores, scorer=_weighted_scorer, processor=proc,
                          limit=limite, score_cutoff=min_score)
    return [{"valor": r[0], "score": round(r[1], 2)} for r in res]
