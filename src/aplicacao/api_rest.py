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
# [E2 T5.1 RN09 RN10 RN11 RN14 CA07 · MAPA DESTE ARQUIVO] REF-A: src/aplicacao/api_rest.py (274 linhas contra 171). Inversão de papéis:
#   ANTES  /crud escreve no Elasticsearch (odm.create/update/delete) e a nota podia nascer sem id.
#   DEPOIS /crud ESCREVE NO SQLITE (orm.*), que gera os ids; o Elasticsearch é atualizado depois pelo canal assíncrono. LEITURA da lista e do
#          detalhe continua no Elasticsearch (odm.read_notas_doc / read_nota_doc); o formulário de alteração vem do SQLite (rota /edicao).
# Checklist: modelos Pydantic novos (`extra="forbid"`: valor_total enviado = 422, CA07) · `NotaEntrada.argumentos()` · `exigir_escrita()` (503 fora do estado
# `ativa`) · `_escrever()` (traduz ErroRegra/ErroIntegridade/sqlite3.Error) · rotas novas `/edicao`, `/situacao`, `/participantes/{id}`, `/produtos/{id}`,
# `/participantes/parecidos`, `/produtos/parecidos` · remover o parâmetro `origem` da listagem · respostas de escrita trazem `id_nota` (int) e `_id` (str).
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
# [E2 T5.1 RN02 RN10 · REF-A linhas 53 a 75] O participante da nota é UM id existente OU os dados (nome + documento) de um novo, nunca os dois e nunca nenhum (validador
# `model_validator(mode="after")`). Remover `tipo_pessoa`. `id_participante` vira `int | None` com `gt=0` (hoje aceita `int | str`). Com o id preenchido, nome e documento
# NÃO podem vir (a tela bloqueia os campos; a API também recusa, para ninguém depender só do JavaScript).
class Participante(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id_participante: int | str | None = None  # vínculo com o relacional (inteiro na carga)
    nome: str = Field(min_length=1, max_length=255)
    documento: str = Field(min_length=1, max_length=30)
    tipo_pessoa: Literal["PF", "PJ"] | None = None


# [E2 T5.1 RN03 RN07 RN08 RN09 · REF-A linhas 78 a 105] Item = `id_produto` OU `produto: NovoProduto{nome_produto, gtin, unidade}`, mais `quantidade` e `valor_unitario` como TEXTO
# (`str`, não float: o SQLite guarda texto e 10,555 não pode virar 10.555000000000001). Aceite números JSON e converta para `str` num `model_validator(mode="before")`
# (REF-A faz). SEM `valor_total` e sem o validador que o calcula: se vier, `extra="forbid"` o recusa (CA07). Produto repetido na nota é recusado pelo ORM (CA04).
class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id_produto: int | str | None = None       # vínculo com o relacional (inteiro na carga)
    nome_produto: str | None = Field(default=None, max_length=100)  # opcional, como em produto
    gtin: str | None = Field(default=None, max_length=20)           # opcional, como em produto
    unidade: str = Field(min_length=1, max_length=20)
    quantidade: float = Field(gt=0)
    valor_unitario: float = Field(ge=0)
    valor_total: float | None = Field(default=None, ge=0)  # vazio -> quantidade x valor_unitario


# [E2 T5.1 RN01 RN09 CA01] `itens: list[Item] = Field(min_length=1)` (hoje `default_factory=list`: nota sem item passaria). Remover `valor_total` do modelo. O método
# `para_documento()` some; entra `argumentos()` (REF-A) que traduz para os parâmetros do ORM: `id_vendedor` ou `vendedor={nome, documento}`, idem comprador, e `itens`
# com `exclude_none=True` (para o ORM ver só o que foi informado).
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
# [E2 T5.1 RN14] Aqui fica só o que LÊ do Elasticsearch (503 se fora do ar). Acrescente, como no REF-A: `exigir_escrita()` (consulta `controle.situacao()`;
# 503 com mensagem por estado: desativada / falha / sincronizando; se a própria consulta ao SQLite falhar, trate como falha) e `_escrever(funcao, ...)`:
# ErroRegra -> 422 com `detail=[{"type":"regra","loc":["body", *campo],"msg":...}]` (a tela usa o `loc` para marcar o campo, CA02) · ErroIntegridade -> 409 ·
# sqlite3.Error -> 503. ARMADILHA: capture ErroRegra ANTES de ErroIntegridade (é subclasse).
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


# [E2 T5.1 T5.3 · SEM ALTERAR ESTA ROTA] Detalhe vindo do Elasticsearch. Logo abaixo, no REF-A, entram `GET /api/notas/{id}/edicao` (dados atuais do SQLite via
# `orm.read_nota_fiscal_completa`, no formato de formulário: vendedor/comprador com id, itens com id_produto, mais a `situacao` da nota) e
# `GET /api/notas/{id}/situacao` (`outbox.situacao_da_nota`: sincronizada | pendente | falha; a tela faz polling para mostrar "sincronizando": fluxo "Inserir", passo 4).
# ARMADILHA: `id_nota: int` nessas duas rotas (aqui é `str`). Abra a conexão do outbox com `closing(...)` para não vazar conexões a cada polling.
@router.get("/api/notas/{id_nota}")
def consultar_nota(id_nota: str):
    nota = _chamar_odm(odm.read_nota_doc, id_nota)
    if nota is None:
        raise _nao_encontrada(id_nota)
    return nota


# [E2 T5.1 RN10 RN14 CA08] Passa a ser: `exigir_escrita()`; `novo_id = _escrever(orm.create_nota_fiscal, **nota.argumentos())`; devolve 201 com `{"mensagem", "_id": str(novo_id), "id_nota": novo_id}`.
# Sem `refresh=True` (não escreve no Elasticsearch). O mesmo vale para o PUT (`orm.update_nota_fiscal`, 404 se devolver False) e o DELETE (`orm.delete_nota_fiscal`).
# Nenhuma rota escreve participante nem produto isolados: isso é só do desktop (RN04). Como o `id` agora é int, troque `id_nota: str` por `id_nota: int` no PUT e no DELETE.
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


# [E2 T5.1 RN05] Excluir = apagar nota + itens no SQLite (cascata do ORM). O documento só some do Elasticsearch quando o evento `nota.excluida` for aplicado.
# Mensagem ao usuário (REF-A): "será excluída do banco relacional, com seus itens, e depois do Elasticsearch".
@router.delete("/api/notas/{id_nota}")
def excluir_nota(id_nota: str):
    if not _chamar_odm(odm.delete_nota_doc, id_nota, refresh=True):
        raise _nao_encontrada(id_nota)
    return {"mensagem": "Nota fiscal excluída com sucesso.", "_id": id_nota}


# [E2 T5.1 · ROTAS QUE FALTAM, ao final do arquivo] `GET /api/participantes/parecidos?documento=` e `GET /api/produtos/parecidos?gtin=` (chamam `orm.parecidos_*`), e
# `GET /api/participantes/{id}` / `GET /api/produtos/{id}` (nome e documento para a tela mostrar o nome ao lado do id digitado; 404 com mensagem clara).
# ARMADILHA DE ORDEM: declare `/participantes/parecidos` e `/produtos/parecidos` ANTES de `/participantes/{id_participante}`. O FastAPI testa as rotas na ordem de
# declaração; com a ordem inversa, "parecidos" é lido como o id inteiro e a resposta é 422.
