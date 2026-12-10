"""
Integrante 5: Backend API REST JSON (FastAPI) + página de CRUD de notas fiscais.
Página: http://<ip-da-máquina>:8000/crud  (servidor.py já inclui este router).

Papéis dos bancos (entrega 2):
  * ESCRITA (cadastro, alteração e exclusão) vai para o SQLite, pelo src/persistencia/orm.py. O SQLite gera o
    `id_nota` (RN10), calcula os totais (RN08) e grava nota, itens e cadastros novos numa única transação. Os
    gatilhos do outbox registram o evento na mesma transação; o Elasticsearch é atualizado depois, pela
    integração (publicador -> RabbitMQ -> consumidor). Nenhuma rota escreve no Elasticsearch (RN11).
  * LEITURA da lista e do detalhe continua no Elasticsearch (odm.read_notas_doc / read_nota_doc).
  * O formulário de ALTERAÇÃO é lido do SQLite (rota /edicao), para ninguém editar uma versão atrasada (RN14).
  * Escrita só é aceita com a integração no estado `ativa` (controle.situacao); fora dele, 503.

Erros:
  422  entrada inválida (pydantic) ou regra de negócio violada (orm.ErroRegra), com `loc` apontando o campo
  404  nota, participante ou produto inexistente
  409  violação de integridade no SQLite (orm.ErroIntegridade)
  503  Elasticsearch fora do ar (leituras), SQLite indisponível ou integração fora do estado `ativa` (escritas)

Endpoints (prefixo /crud):
  GET    /crud                                 -> página HTML (crud_web/templates/crud.html)
  GET    /crud/api/notas                       -> Elasticsearch: lista (texto, data_inicial, data_final, limit, offset)
  GET    /crud/api/notas/{id}                  -> Elasticsearch: detalhe
  GET    /crud/api/notas/{id}/edicao           -> SQLite: dados atuais para o formulário de alteração + situação
  GET    /crud/api/notas/{id}/situacao         -> outbox: sincronizada | pendente | falha
  POST   /crud/api/notas                       -> SQLite: orm.create_nota_fiscal
  PUT    /crud/api/notas/{id}                  -> SQLite: orm.update_nota_fiscal
  DELETE /crud/api/notas/{id}                  -> SQLite: orm.delete_nota_fiscal (nota + itens)
  GET    /crud/api/participantes/parecidos     -> SQLite: orm.parecidos_participante (?documento=)
  GET    /crud/api/participantes/{id}          -> SQLite: orm.read_participante
  GET    /crud/api/produtos/parecidos          -> SQLite: orm.parecidos_produto (?gtin=)
  GET    /crud/api/produtos/{id}               -> SQLite: orm.read_produto

O {id} das rotas de nota é o `id_nota` gerado pelo SQLite (no Elasticsearch, o `_id` é o mesmo número como texto).
"""
import logging
import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

from elasticsearch import ApiError
from elasticsearch import ConnectionError as ESConnectionError
from fastapi import APIRouter, HTTPException, Path as PathParam, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.integracao import controle, outbox
from src.persistencia import odm, orm

router = APIRouter(prefix="/crud", tags=["crud (integrante 5)"])
_TEMPLATE = Path(__file__).parent / "crud_web" / "templates" / "crud.html"
log = logging.getLogger("api_rest")

LIMITE_ELASTIC = 10_000  # o Elasticsearch não pagina além de from + size = 10.000
ID_MAXIMO = 2**63 - 1    # maior inteiro do SQLite (o mesmo `orm._ID_MAXIMO`): acima dele, 422 em vez de erro 500


# ---------------------------------------------------------------------------
# Modelos de entrada (pydantic). `extra="forbid"`: campo desconhecido vira 422. Em especial, `valor_total` (da nota
# ou do item), `origem` e `tipo_pessoa` não existem mais no contrato e são recusados (RN09, RN20, CA07).
# As regras de negócio (id existente, quantidade > 0, produto repetido...) ficam no orm.py, que levanta ErroRegra
# com o `campo`; a API só as traduz para 422 (ver `_chamar_orm`). Não há regra duplicada aqui.
# RN19: os textos NÃO são normalizados (sem `str_strip_whitespace`): nome, documento, nome do produto, GTIN e unidade
# chegam ao SQLite exatamente como foram digitados, com acentos, máscaras e espaços. Texto vazio ou só com espaços
# continua recusado: `min_length` recusa o vazio e o orm.py (`_exigir_texto`) recusa o só com espaços, com o campo.
# ---------------------------------------------------------------------------
class Participante(BaseModel):
    """Vendedor ou comprador: UM id existente OU os dados (nome + documento) de um novo, nunca os dois e nunca
    nenhum (RN02). A tela bloqueia os campos, e a API também recusa, para ninguém depender só do JavaScript."""
    model_config = ConfigDict(extra="forbid")

    id_participante: int | None = Field(default=None, gt=0, le=ID_MAXIMO, strict=True)
    nome: str | None = Field(default=None, min_length=1, max_length=255)
    documento: str | None = Field(default=None, min_length=1, max_length=30)

    @model_validator(mode="after")
    def _id_ou_dados(self):
        dados = self.nome is not None or self.documento is not None
        if self.id_participante is not None and dados:
            raise ValueError("Informe o id de um participante existente ou os dados de um novo, não os dois.")
        if self.id_participante is None and (self.nome is None or self.documento is None):
            raise ValueError("Informe o id de um participante existente ou o nome e o documento de um novo.")
        return self


class NovoProduto(BaseModel):
    """Produto cadastrado junto com a nota. Nome e unidade obrigatórios; GTIN opcional (RN07)."""
    model_config = ConfigDict(extra="forbid")

    nome_produto: str = Field(min_length=1, max_length=100)
    gtin: str | None = Field(default=None, max_length=20)
    unidade: str = Field(min_length=1, max_length=20)


def _numero_como_texto(valor):
    """Número JSON -> texto, como o SQLite guarda (VARCHAR). float sai em notação simples, sem perder casas:
    10.555 -> "10.555" (nunca "10.555000000000001" nem "1e-05")."""
    if isinstance(valor, bool):
        return valor                      # o pydantic recusa (não é texto)
    if isinstance(valor, int):
        return str(valor)
    if isinstance(valor, float):
        return format(Decimal(repr(valor)), "f")
    return valor


class Item(BaseModel):
    """Item da nota: `id_produto` existente OU `produto` (novo), mais quantidade e valor unitário como TEXTO.
    Sem `valor_total`: o total é calculado pelo sistema (RN08/RN09). A exclusividade entre `id_produto` e `produto`,
    a quantidade > 0, o valor unitário >= 0 e o produto repetido na nota (RN03, CA04) são conferidos pelo orm.py, que
    devolve o campo exato do erro."""
    model_config = ConfigDict(extra="forbid")

    id_produto: int | None = Field(default=None, gt=0, le=ID_MAXIMO, strict=True)
    produto: NovoProduto | None = None
    quantidade: str = Field(min_length=1, max_length=50)
    valor_unitario: str = Field(min_length=1, max_length=50)

    @model_validator(mode="before")
    @classmethod
    def _numeros_para_texto(cls, dados):
        if isinstance(dados, dict):
            dados = dict(dados)
            for campo in ("quantidade", "valor_unitario"):
                if campo in dados:
                    dados[campo] = _numero_como_texto(dados[campo])
        return dados


class NotaEntrada(BaseModel):
    """Campos que o usuário pode informar. `id_nota` e os totais são do sistema (RN08, RN10)."""
    model_config = ConfigDict(extra="forbid")

    data_emissao: date
    vendedor: Participante
    comprador: Participante
    itens: list[Item] = Field(min_length=1)          # pelo menos 1 item (RN01, CA01)

    def argumentos(self) -> dict:
        """Parâmetros de orm.create_nota_fiscal / orm.update_nota_fiscal: `id_vendedor` ou `vendedor={nome,
        documento}` (idem comprador) e `itens` só com o que foi informado."""
        args = {"data_emissao": self.data_emissao.isoformat(),
                "itens": [item.model_dump(exclude_none=True) for item in self.itens]}
        for papel in ("vendedor", "comprador"):
            pessoa = getattr(self, papel)
            if pessoa.id_participante is not None:
                args[f"id_{papel}"] = pessoa.id_participante
            else:
                args[papel] = {"nome": pessoa.nome, "documento": pessoa.documento}
        return args


# ---------------------------------------------------------------------------
# Funções auxiliares
# ---------------------------------------------------------------------------
def _chamar_odm(funcao, *args, **kwargs):
    """Leitura no Elasticsearch, traduzindo as falhas para códigos HTTP."""
    try:
        return funcao(*args, **kwargs)
    except ValueError as erro:
        raise HTTPException(422, str(erro))
    except ESConnectionError:
        raise HTTPException(503, "Elasticsearch indisponível. Verifique se o container está ativo.")
    except ApiError as erro:
        raise HTTPException(400, f"O Elasticsearch recusou a operação: {erro.message}")


def _chamar_orm(funcao, *args, **kwargs):
    """Chamada ao SQLite (orm/outbox), traduzindo as falhas para códigos HTTP.

    ErroRegra é subclasse de ErroIntegridade: por isso é capturada ANTES. O `loc` segue o formato dos erros do
    pydantic (["body", *campo]) para a tela marcar o campo certo (CA02)."""
    try:
        return funcao(*args, **kwargs)
    except orm.ErroRegra as erro:
        raise HTTPException(422, [{"type": "regra", "loc": ["body", *erro.campo], "msg": str(erro)}])
    except orm.ErroIntegridade as erro:
        raise HTTPException(409, f"O banco relacional recusou a operação: {erro}")
    except (sqlite3.Error, FileNotFoundError):     # FileNotFoundError: banco ausente (outbox.conectar)
        log.exception("falha de acesso ao SQLite")
        raise HTTPException(503, "Banco relacional (SQLite) indisponível. Tente novamente em instantes.")


MENSAGENS_SEM_ESCRITA = {
    "desativada": "A integração entre os bancos está desativada: o cadastro está somente para consulta. "
                  "Ative a integração em /integracao para gravar.",
    "falha": "A integração entre os bancos está em falha (algum componente fora do ar): o cadastro está "
             "somente para consulta até ela voltar. Veja /integracao.",
    "sincronizando": "Os bancos estão sincronizando. Aguarde alguns segundos e tente novamente.",
}


def exigir_escrita() -> None:
    """503 fora do estado `ativa` (RN14, RN16). Se a própria consulta do estado falhar, trata como `falha`."""
    try:
        estado = controle.situacao()["estado"]
    except Exception:  # noqa: BLE001 - qualquer falha ao consultar o estado bloqueia a escrita
        log.exception("não foi possível consultar o estado da integração")
        estado = "falha"
    if estado != "ativa":
        raise HTTPException(503, MENSAGENS_SEM_ESCRITA.get(estado, MENSAGENS_SEM_ESCRITA["falha"]))


def _situacao_da_nota(id_nota: int) -> str:
    with closing(outbox.conectar()) as conn:      # fecha a conexão a cada chamada (a tela faz polling)
        return outbox.situacao_da_nota(conn, id_nota)


def _nao_encontrada(id_nota) -> HTTPException:
    return HTTPException(404, f"Nota fiscal '{id_nota}' não encontrada.")


def _resposta_escrita(mensagem: str, id_nota: int) -> dict:
    return {"mensagem": mensagem, "_id": str(id_nota), "id_nota": id_nota}


# ---------------------------------------------------------------------------
# Página e leituras no Elasticsearch
# ---------------------------------------------------------------------------
@router.get("", response_class=HTMLResponse)
def pagina_crud():
    return _TEMPLATE.read_text(encoding="utf-8")


@router.get("/api/notas")
def listar_notas(
    texto: str | None = Query(None, description="Nome/documento de participante, nome de produto ou id da nota"),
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
    """Detalhe vindo do Elasticsearch (pode estar alguns segundos atrás do SQLite)."""
    nota = _chamar_odm(odm.read_nota_doc, id_nota)
    if nota is None:
        raise _nao_encontrada(id_nota)
    return nota


# ---------------------------------------------------------------------------
# Leituras no SQLite (formulário de alteração e acompanhamento da sincronização)
# ---------------------------------------------------------------------------
@router.get("/api/notas/{id_nota}/edicao")
def nota_para_edicao(id_nota: int = PathParam(gt=0, le=ID_MAXIMO)):
    """Dados ATUAIS da nota no SQLite, no formato do formulário (vendedor/comprador com id, itens com id_produto),
    mais a situação de sincronização. `quantidade` e `valor_unitario` saem como texto, como estão gravados."""
    nota = _chamar_orm(orm.read_nota_fiscal_completa, id_nota)
    if nota is None:
        raise _nao_encontrada(id_nota)
    return {
        "_id": str(nota["id_nota"]),
        "id_nota": nota["id_nota"],
        "data_emissao": nota["data_emissao"],
        "valor_total": nota["valor_total"],
        "vendedor": {"id_participante": nota["id_vendedor"], "nome": nota["nome_vendedor"],
                     "documento": nota["documento_vendedor"]},
        "comprador": {"id_participante": nota["id_comprador"], "nome": nota["nome_comprador"],
                      "documento": nota["documento_comprador"]},
        "itens": nota["itens"],
        "situacao": _chamar_orm(_situacao_da_nota, id_nota),
    }


@router.get("/api/notas/{id_nota}/situacao")
def situacao_da_nota(id_nota: int = PathParam(gt=0, le=ID_MAXIMO)):
    """`sincronizada` | `pendente` | `falha`. Não exige que a nota exista: depois de uma exclusão, a tela acompanha
    o evento `nota.excluida` até ele ser aplicado no Elasticsearch."""
    return {"id_nota": id_nota, "situacao": _chamar_orm(_situacao_da_nota, id_nota)}


# ---------------------------------------------------------------------------
# Escritas no SQLite (só no estado `ativa`)
# ---------------------------------------------------------------------------
@router.post("/api/notas", status_code=201)
def cadastrar_nota(nota: NotaEntrada):
    exigir_escrita()
    novo_id = _chamar_orm(orm.create_nota_fiscal, **nota.argumentos())
    return _resposta_escrita("Nota fiscal cadastrada no banco relacional. Ela aparece na lista após a "
                             "sincronização com o Elasticsearch.", novo_id)


@router.put("/api/notas/{id_nota}")
def atualizar_nota(nota: NotaEntrada, id_nota: int = PathParam(gt=0, le=ID_MAXIMO)):
    exigir_escrita()
    if not _chamar_orm(orm.update_nota_fiscal, id_nota, **nota.argumentos()):
        raise _nao_encontrada(id_nota)
    return _resposta_escrita("Nota fiscal atualizada no banco relacional. A lista reflete a alteração após a "
                             "sincronização com o Elasticsearch.", id_nota)


@router.delete("/api/notas/{id_nota}")
def excluir_nota(id_nota: int = PathParam(gt=0, le=ID_MAXIMO)):
    """Apaga a nota e seus itens no SQLite (participantes e produtos ficam, RN05). O documento sai do
    Elasticsearch quando o evento `nota.excluida` for aplicado."""
    exigir_escrita()
    if not _chamar_orm(orm.delete_nota_fiscal, id_nota):
        raise _nao_encontrada(id_nota)
    return _resposta_escrita("Nota fiscal excluída do banco relacional, com seus itens. Ela sai do "
                             "Elasticsearch após a sincronização.", id_nota)


# ---------------------------------------------------------------------------
# Participantes e produtos (somente leitura: cadastro e correção isolados são do desktop, RN04)
# ATENÇÃO À ORDEM: as rotas `/parecidos` vêm ANTES das rotas `/{id}`. O FastAPI testa as rotas na ordem de
# declaração; na ordem inversa, "parecidos" seria lido como id e a resposta seria 422.
# ---------------------------------------------------------------------------
@router.get("/api/participantes/parecidos")
def participantes_parecidos(documento: str = Query(..., description="CPF/CNPJ, com ou sem máscara")):
    """Participantes com o mesmo documento (só os dígitos são comparados). Consulta pura, não altera nada."""
    return _chamar_orm(orm.parecidos_participante, documento)


@router.get("/api/participantes/{id_participante}")
def consultar_participante(id_participante: int = PathParam(gt=0, le=ID_MAXIMO)):
    participante = _chamar_orm(orm.read_participante, id_participante)
    if participante is None:
        raise HTTPException(404, f"Não existe participante com o id {id_participante}.")
    return participante


@router.get("/api/produtos/parecidos")
def produtos_parecidos(gtin: str = Query(..., description="GTIN, com ou sem máscara")):
    """Produtos com o mesmo GTIN (só os dígitos são comparados). Consulta pura, não altera nada."""
    return _chamar_orm(orm.parecidos_produto, gtin)


@router.get("/api/produtos/{id_produto}")
def consultar_produto(id_produto: int = PathParam(gt=0, le=ID_MAXIMO)):
    produto = _chamar_orm(orm.read_produto, id_produto)
    if produto is None:
        raise HTTPException(404, f"Não existe produto com o id {id_produto}.")
    return produto
