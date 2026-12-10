"""
API REST de notas fiscais (/crud) e página de CRUD.

  * ESCRITA: sempre no SQLite (orm.py), que gera os ids. O Elasticsearch é atualizado depois
    pelo canal assíncrono (outbox -> RabbitMQ -> consumidor). Só com a integração ATIVA.
  * LEITURA: listagem e detalhes vêm do Elasticsearch (odm.py); o formulário de alteração
    vem do SQLite (`/edicao`), para ninguém editar uma versão antiga.
  * Totais (item e nota) são calculados; enviá-los é erro 422.

Endpoints (prefixo /crud):
  GET    /crud                           página HTML
  GET    /crud/api/notas                 lista (Elasticsearch): texto, data_inicial, data_final, limit, offset
  GET    /crud/api/notas/{id}            detalhe (Elasticsearch)
  GET    /crud/api/notas/{id}/edicao     dados atuais do SQLite + situação da sincronização
  GET    /crud/api/notas/{id}/situacao   sincronizada | pendente | falha
  POST   /crud/api/notas                 cria (SQLite)
  PUT    /crud/api/notas/{id}            altera (SQLite)
  DELETE /crud/api/notas/{id}            exclui a nota e seus itens (SQLite)
  GET    /crud/api/participantes/{id}    nome/documento para conferência
  GET    /crud/api/produtos/{id}         idem
  GET    /crud/api/participantes/parecidos?documento=   mesmo documento (só dígitos)
  GET    /crud/api/produtos/parecidos?gtin=
"""
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from elasticsearch import ApiError
from elasticsearch import ConnectionError as ESConnectionError
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.integracao import controle, outbox
from src.persistencia import odm, orm

router = APIRouter(prefix="/crud", tags=["crud"])
_TEMPLATE = Path(__file__).parent / "crud_web" / "templates" / "crud.html"

LIMITE_ELASTIC = 10_000


# ---------------------------------------------------------------------------
# Modelos de entrada. extra="forbid": campo desconhecido (inclusive valor_total) vira 422.
# ---------------------------------------------------------------------------
class Participante(BaseModel):
    """Um id existente OU os dados de um novo (nunca os dois)."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id_participante: int | None = Field(default=None, gt=0)
    nome: str | None = Field(default=None, max_length=255)
    documento: str | None = Field(default=None, max_length=30)

    @model_validator(mode="after")
    def _id_ou_dados(self):
        novos = bool(self.nome) or bool(self.documento)
        if self.id_participante is not None and novos:
            raise ValueError("Com o id preenchido, nome e documento não podem ser informados.")
        if self.id_participante is None and not (self.nome and self.documento):
            raise ValueError("Informe o id de um participante existente ou nome e documento de um novo.")
        return self


class NovoProduto(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    nome_produto: str = Field(min_length=1, max_length=100)
    gtin: str | None = Field(default=None, max_length=20)
    unidade: str = Field(min_length=1, max_length=20)


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id_produto: int | None = Field(default=None, gt=0)
    produto: NovoProduto | None = None
    quantidade: str = Field(min_length=1, max_length=50)
    valor_unitario: str = Field(min_length=1, max_length=50)

    @model_validator(mode="before")
    @classmethod
    def _numeros_como_texto(cls, dados):
        if isinstance(dados, dict):
            dados = {k: (str(v) if k in ("quantidade", "valor_unitario") and isinstance(v, (int, float))
                         and not isinstance(v, bool) else v) for k, v in dados.items()}
        return dados

    @model_validator(mode="after")
    def _id_ou_dados(self):
        if (self.id_produto is None) == (self.produto is None):
            raise ValueError("Informe o id de um produto existente OU os dados de um novo.")
        return self


class NotaEntrada(BaseModel):
    """O que o usuário informa. Ids e valores totais são do sistema."""
    model_config = ConfigDict(extra="forbid")

    data_emissao: date
    vendedor: Participante
    comprador: Participante
    itens: list[Item] = Field(min_length=1)

    def argumentos(self) -> dict:
        def pessoa(p: Participante, papel: str) -> dict:
            if p.id_participante is not None:
                return {f"id_{papel}": p.id_participante}
            return {papel: {"nome": p.nome, "documento": p.documento}}

        itens = [i.model_dump(exclude_none=True) for i in self.itens]
        return {"data_emissao": self.data_emissao.isoformat(), "itens": itens,
                **pessoa(self.vendedor, "vendedor"), **pessoa(self.comprador, "comprador")}


# ---------------------------------------------------------------------------
# Auxiliares
# ---------------------------------------------------------------------------
_MENSAGENS_ESTADO = {
    "desativada": "A integração está desativada: o /crud está somente leitura.",
    "falha": "A integração está em falha (algum componente fora do ar): o /crud está somente leitura.",
    "sincronizando": "A integração está sincronizando: aguarde para gravar.",
}


def exigir_escrita() -> None:
    try:
        situacao = controle.situacao()
    except Exception:  # noqa: BLE001
        raise HTTPException(503, _MENSAGENS_ESTADO["falha"])
    if not situacao["pode_escrever"]:
        raise HTTPException(503, _MENSAGENS_ESTADO.get(situacao["estado"], "Integração indisponível."))


def _chamar_odm(funcao, *args, **kwargs):
    try:
        return funcao(*args, **kwargs)
    except ValueError as erro:
        raise HTTPException(422, str(erro))
    except ESConnectionError:
        raise HTTPException(503, "Elasticsearch indisponível. Verifique se o container está ativo.")
    except ApiError as erro:
        raise HTTPException(400, f"O Elasticsearch recusou a operação: {erro.message}")


def _escrever(funcao, *args, **kwargs):
    """Chama o orm traduzindo erros: regra -> 422 com `loc`; integridade -> 409; SQLite -> 503."""
    try:
        return funcao(*args, **kwargs)
    except orm.ErroRegra as erro:
        loc = ["body", *erro.campo]
        raise HTTPException(422, [{"type": "regra", "loc": loc, "msg": str(erro)}])
    except orm.ErroIntegridade as erro:
        raise HTTPException(409, f"Os dados violam uma restrição do banco: {erro}")
    except (sqlite3.Error, ValueError) as erro:
        if isinstance(erro, ValueError):
            raise HTTPException(422, str(erro))
        raise HTTPException(503, "Não foi possível acessar o SQLite.")


def _nao_encontrada(id_nota) -> HTTPException:
    return HTTPException(404, f"Nota fiscal '{id_nota}' não encontrada.")


def _situacao(id_nota: int) -> str:
    with closing(outbox.conectar()) as conn:
        return outbox.situacao_da_nota(conn, id_nota)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("", response_class=HTMLResponse)
def pagina_crud():
    return _TEMPLATE.read_text(encoding="utf-8")


@router.get("/api/notas")
def listar_notas(
    texto: str | None = Query(None, description="Id da nota, nome/documento de participante ou produto"),
    data_inicial: date | None = Query(None, description="AAAA-MM-DD"),
    data_final: date | None = Query(None, description="AAAA-MM-DD"),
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


@router.get("/api/notas/{id_nota}/edicao")
def nota_para_edicao(id_nota: int):
    nota = _escrever(orm.read_nota_fiscal_completa, id_nota)
    if nota is None:
        raise _nao_encontrada(id_nota)
    return {
        "id_nota": nota["id_nota"], "data_emissao": nota["data_emissao"], "valor_total": nota["valor_total"],
        "vendedor": {"id_participante": nota["id_vendedor"], "nome": nota["nome_vendedor"],
                     "documento": nota["documento_vendedor"]},
        "comprador": {"id_participante": nota["id_comprador"], "nome": nota["nome_comprador"],
                      "documento": nota["documento_comprador"]},
        "itens": nota["itens"], "situacao": _situacao(id_nota),
    }


@router.get("/api/notas/{id_nota}/situacao")
def situacao_da_nota(id_nota: int):
    return {"id_nota": id_nota, "situacao": _situacao(id_nota)}


@router.post("/api/notas", status_code=201)
def cadastrar_nota(nota: NotaEntrada):
    exigir_escrita()
    novo_id = _escrever(orm.create_nota_fiscal, **nota.argumentos())
    return {"mensagem": "Nota fiscal cadastrada com sucesso.", "_id": str(novo_id), "id_nota": novo_id}


@router.put("/api/notas/{id_nota}")
def atualizar_nota(id_nota: int, nota: NotaEntrada):
    exigir_escrita()
    if not _escrever(orm.update_nota_fiscal, id_nota, **nota.argumentos()):
        raise _nao_encontrada(id_nota)
    return {"mensagem": "Nota fiscal atualizada com sucesso.", "_id": str(id_nota), "id_nota": id_nota}


@router.delete("/api/notas/{id_nota}")
def excluir_nota(id_nota: int):
    exigir_escrita()
    if not _escrever(orm.delete_nota_fiscal, id_nota):
        raise _nao_encontrada(id_nota)
    return {"mensagem": "Nota fiscal excluída com sucesso.", "_id": str(id_nota), "id_nota": id_nota}


@router.get("/api/participantes/parecidos")
def participantes_parecidos(documento: str):
    return {"parecidos": _escrever(orm.parecidos_participante, documento)}


@router.get("/api/produtos/parecidos")
def produtos_parecidos(gtin: str):
    return {"parecidos": _escrever(orm.parecidos_produto, gtin)}


@router.get("/api/participantes/{id_participante}")
def consultar_participante(id_participante: int):
    registro = _escrever(orm.read_participante, id_participante)
    if registro is None:
        raise HTTPException(404, f"Participante {id_participante} não existe.")
    return registro


@router.get("/api/produtos/{id_produto}")
def consultar_produto(id_produto: int):
    registro = _escrever(orm.read_produto, id_produto)
    if registro is None:
        raise HTTPException(404, f"Produto {id_produto} não existe.")
    return registro
