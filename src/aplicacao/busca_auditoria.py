"""
Integrante 8: Interface de busca do auditor (quem, quanto, quando) — página /busca.
- Ponto A: termo -> Elasticsearch (match/fuzzy/ngram/termo exato) + rapidfuzz (_weighted_scorer)
  sobre as colunas de src/aplicacao/busca/config_busca.py + filtro opcional de data (x a y).
- Ponto B: o auditor remove itens, avança e recebe os documentos, o resumo (participantes,
  valor total, período) e o download em JSON.

Arquivos do integrante 8: este e a pasta src/aplicacao/busca/ (config_busca, fuzzy,
consultas_es, servico, templates/, static/). Servido por src/aplicacao/servidor.py.
"""
from datetime import datetime
from pathlib import Path

from elasticsearch import ConnectionError as ESConnectionError
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from src.aplicacao.busca import config_busca as cfg
from src.aplicacao.busca import servico

router = APIRouter(prefix="/busca", tags=["busca (integrante 8)"])
_TEMPLATE = Path(__file__).parent / "busca" / "templates" / "busca.html"


class CandidatosReq(BaseModel):
    termo: str
    data_inicial: str | None = None
    data_final: str | None = None


# [E2 T8.1] Acrescente `nome: str | None = None` (o front devolve o nome do par "GTIN : nome"). E na rota `/api/documentos` use `s.model_dump(exclude_none=True)` para que o
# serviço veja `nome` só quando existir. Não torne `nome` obrigatório: quebraria `tests/test_busca.py` e clientes antigos.
class Selecionado(BaseModel):
    coluna: str
    valor: str


class DocumentosReq(BaseModel):
    selecionados: list[Selecionado]
    data_inicial: str | None = None
    data_final: str | None = None


def _data(valor: str | None, nome: str) -> str | None:
    if not valor:
        return None
    try:
        return datetime.strptime(valor, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(422, f"{nome} inválida (use AAAA-MM-DD).")


def _periodo(ini, fim):
    ini, fim = _data(ini, "Data inicial"), _data(fim, "Data final")
    if ini and fim and ini > fim:
        raise HTTPException(422, "A data inicial não pode ser maior que a final.")
    return ini, fim


@router.get("", response_class=HTMLResponse)
def pagina():
    return _TEMPLATE.read_text(encoding="utf-8")


@router.post("/api/candidatos")
def api_candidatos(req: CandidatosReq):
    ini, fim = _periodo(req.data_inicial, req.data_final)
    if not req.termo.strip():
        raise HTTPException(422, "Informe um nome para buscar.")
    try:
        return {"candidatos": servico.candidatos(req.termo, ini, fim)}
    except ESConnectionError:
        raise HTTPException(503, "Elasticsearch indisponível.")


@router.post("/api/documentos")
def api_documentos(req: DocumentosReq):
    ini, fim = _periodo(req.data_inicial, req.data_final)
    validas = {c["coluna"] for c in cfg.COLUNAS_BUSCA}
    if not req.selecionados:
        raise HTTPException(422, "Selecione ao menos um elemento.")
    if any(s.coluna not in validas for s in req.selecionados):
        raise HTTPException(422, "Coluna desconhecida.")
    try:
        return servico.documentos([s.model_dump() for s in req.selecionados], ini, fim)
    except ESConnectionError:
        raise HTTPException(503, "Elasticsearch indisponível.")
