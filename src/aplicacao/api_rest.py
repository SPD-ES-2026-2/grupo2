"""
Integrante 5: Backend API REST JSON (FastAPI) + página de CRUD no Elasticsearch.
Página: http://<ip-da-máquina>:8000/crud  (servidor.py já inclui este router).

Regras:
  * TODA leitura/gravação passa por src/persistencia/odm.py (create_nota_doc, read_nota_doc,
    read_notas_doc, count_notas_doc, update_nota_doc, delete_nota_doc). Não use o client direto.
  * Arquivos do integrante 5: este e a pasta src/aplicacao/crud_web/ (templates/crud.html, static/).
    A página /busca é do integrante 8: não mexa em busca_auditoria.py nem em busca/.
  * Valide a entrada (pydantic); ValueError do odm.validar_nota -> HTTP 422; inexistente -> 404;
    Elastic fora do ar (elasticsearch.ConnectionError) -> 503.
  * Notas criadas aqui ficam com origem="elastico" e id_nota=None (o integrante 7 as leva ao relacional).

Endpoints (prefixo /crud):
  GET    /crud                  -> página HTML (crud_web/templates/crud.html)
  GET    /crud/api/notas        -> read_notas_doc + count_notas_doc (query: texto, data_inicial,
                                   data_final, origem, limit, offset)
  GET    /crud/api/notas/{id}   -> read_nota_doc
  POST   /crud/api/notas        -> create_nota_doc (refresh=True)
  PUT    /crud/api/notas/{id}   -> update_nota_doc (refresh=True)
  DELETE /crud/api/notas/{id}   -> delete_nota_doc (refresh=True)

O {id} das rotas é o _id do documento (= id_nota para notas vindas do relacional).
"""
from datetime import date
from pathlib import Path
from typing import Literal

from elasticsearch import ApiError
from elasticsearch import ConnectionError as ESConnectionError
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.persistencia import odm

router = APIRouter(prefix="/crud", tags=["crud (integrante 5)"])
_TEMPLATE = Path(__file__).parent / "crud_web" / "templates" / "crud.html"

LIMITE_ELASTIC = 10_000  # o Elasticsearch não pagina além de from + size = 10.000


# ---------------------------------------------------------------------------
# Modelos de entrada (pydantic). extra="forbid" espelha o mapping "strict" do índice:
# campo desconhecido vira 422 aqui, em vez de ser recusado pelo Elasticsearch.
# ---------------------------------------------------------------------------
class Participante(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id_participante: int | str | None = None  # vínculo com o relacional (inteiro na carga)
    nome: str = Field(min_length=1, max_length=255)
    documento: str = Field(min_length=1, max_length=30)
    tipo_pessoa: Literal["PF", "PJ"] | None = None


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id_produto: int | str | None = None       # vínculo com o relacional (inteiro na carga)
    nome_produto: str | None = Field(default=None, max_length=100)  # opcional, como em produto
    gtin: str | None = Field(default=None, max_length=20)           # opcional, como em produto
    unidade: str = Field(min_length=1, max_length=20)
    quantidade: float = Field(gt=0)
    valor_unitario: float = Field(ge=0)
    valor_total: float | None = Field(default=None, ge=0)  # vazio -> quantidade x valor_unitario


class NotaEntrada(BaseModel):
    """Campos que o usuário pode informar. id_nota e origem são controlados pelo sistema."""
    model_config = ConfigDict(extra="forbid")

    data_emissao: date
    valor_total: float = Field(ge=0)
    vendedor: Participante
    comprador: Participante
    itens: list[Item] = Field(default_factory=list)

    @field_validator("itens")
    @classmethod
    def _completar_total_dos_itens(cls, itens: list[Item]) -> list[Item]:
        for item in itens:
            if item.valor_total is None:
                item.valor_total = round(item.quantidade * item.valor_unitario, 2)
        return itens

    def para_documento(self) -> dict:
        """Dict no formato do documento do Elasticsearch (data como 'AAAA-MM-DD')."""
        return self.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Funções auxiliares
# ---------------------------------------------------------------------------
def _chamar_odm(funcao, *args, **kwargs):
    """Chama uma função do odm traduzindo as falhas para códigos HTTP."""
    try:
        return funcao(*args, **kwargs)
    except ValueError as erro:                      # odm.validar_nota
        raise HTTPException(422, str(erro))
    except ESConnectionError:
        raise HTTPException(503, "Elasticsearch indisponível. Verifique se o container está ativo.")
    except ApiError as erro:                        # ex.: documento recusado pelo mapping
        raise HTTPException(400, f"O Elasticsearch recusou a operação: {erro.message}")


def _nao_encontrada(id_nota: str) -> HTTPException:
    return HTTPException(404, f"Nota fiscal '{id_nota}' não encontrada.")


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("", response_class=HTMLResponse)
def pagina_crud():
    return _TEMPLATE.read_text(encoding="utf-8")


@router.get("/api/notas")
def listar_notas(
    texto: str | None = Query(None, description="Nome/documento de participante ou nome de produto"),
    data_inicial: date | None = Query(None, description="AAAA-MM-DD"),
    data_final: date | None = Query(None, description="AAAA-MM-DD"),
    origem: Literal["relacional", "elastico"] | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    if data_inicial and data_final and data_inicial > data_final:
        raise HTTPException(422, "A data inicial não pode ser maior que a final.")
    if limit + offset > LIMITE_ELASTIC:
        raise HTTPException(422, f"Paginação além de {LIMITE_ELASTIC} resultados. Refine os filtros.")

    filtros = {
        "texto": texto.strip() if texto else None,
        "data_inicial": data_inicial.isoformat() if data_inicial else None,
        "data_final": data_final.isoformat() if data_final else None,
        "origem": origem,
    }
    total = _chamar_odm(odm.count_notas_doc, filtros)
    notas = _chamar_odm(odm.read_notas_doc, filtros, limit=limit, offset=offset)
    return {"total": total, "limit": limit, "offset": offset, "notas": notas}


@router.get("/api/notas/{id_nota}")
def consultar_nota(id_nota: str):
    nota = _chamar_odm(odm.read_nota_doc, id_nota)
    if nota is None:
        raise _nao_encontrada(id_nota)
    return nota


@router.post("/api/notas", status_code=201)
def cadastrar_nota(nota: NotaEntrada):
    novo_id = _chamar_odm(odm.create_nota_doc, nota.para_documento(), refresh=True)
    return {"mensagem": "Nota fiscal cadastrada com sucesso.", "_id": novo_id}


@router.put("/api/notas/{id_nota}")
def atualizar_nota(id_nota: str, nota: NotaEntrada):
    campos = nota.para_documento()
    # update_nota_doc não valida a entrada: aplica a mesma regra do cadastro antes de gravar.
    _chamar_odm(odm.validar_nota, campos)
    if not _chamar_odm(odm.update_nota_doc, id_nota, campos, refresh=True):
        raise _nao_encontrada(id_nota)
    return {"mensagem": "Nota fiscal atualizada com sucesso.", "_id": id_nota}


@router.delete("/api/notas/{id_nota}")
def excluir_nota(id_nota: str):
    if not _chamar_odm(odm.delete_nota_doc, id_nota, refresh=True):
        raise _nao_encontrada(id_nota)
    return {"mensagem": "Nota fiscal excluída com sucesso.", "_id": id_nota}
