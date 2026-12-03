"""
Camada de persistência orientada a documentos (Elasticsearch).
- Mapping: classes do elasticsearch-dsl abaixo (FONTE ÚNICA do mapping e dos analyzers).
- CRUD documental (create_nota_doc, read_nota_doc, read_notas_doc, count_notas_doc, update_nota_doc,
  delete_nota_doc, create_notas_doc_em_lote) sobre o ODM: Document (.save/.get/.update/.delete),
  Search e Q do elasticsearch-dsl. Nomes, parâmetros e retornos seguem o contrato original.

Estrutura do documento (1 documento = 1 nota fiscal; _id = id_nota como string):

    notas_fiscais_auditoria
    ├── id_nota          keyword   (null se a nota nasceu no Elastic)
    ├── origem           keyword   "relacional" | "elastico"
    ├── data_emissao     date      yyyy-MM-dd
    ├── valor_total      double
    ├── vendedor         object ┐ (ParticipanteDoc)
    ├── comprador        object ┘
    │     ├── id_participante  keyword
    │     ├── nome             text (sem acento) + .keyword + .ngram        [TEXTO]
    │     ├── documento        keyword + .digitos + .ngram                   [CÓDIGO]
    │     └── tipo_pessoa      keyword   'PF' | 'PJ'  (preenchido pelo integrante 7)
    └── itens            nested (ItemNotaDoc)
          ├── id_produto       keyword
          ├── nome_produto     text (sem acento) + .keyword + .ngram        [TEXTO]
          ├── gtin             keyword + .digitos + .ngram                   [CÓDIGO]
          ├── unidade          keyword
          └── quantidade, valor_unitario, valor_total   double

"dynamic": "strict" -> campo fora do mapping é rejeitado (garante conformidade com a modelagem).

TEXTO : minúsculas + sem acento; .keyword guarda o valor original; .ngram tolera erro de digitação.
CÓDIGO: keyword com o valor original; .digitos = só dígitos (ignora . - / espaços e prefixos
        como "CNPJ:"); .ngram sobre os dígitos.

Regras:
  * _id = id_nota -> reinserir o mesmo id_nota SOBRESCREVE (não duplica).
  * Nota criada só no Elastic: _id automático, id_nota = None, origem = "elastico"
    (o integrante 7 leva essas notas ao relacional).
  * refresh=False é mais rápido em cargas; use True quando a leitura seguinte precisa ver a escrita.
"""
from elasticsearch import NotFoundError, helpers
from elasticsearch_dsl import (Date, Document, Double, InnerDoc, Keyword, MetaField, Nested, Object, Q,
                               Search, Text, analyzer, char_filter, connections, normalizer, tokenizer)

from src import config

ES_HOST = config.ES_URL          # compatibilidade; o valor efetivo é lido de config na conexão
INDEX_NAME = config.ES_INDEX     # nome padrão do índice


# ---------------------------------------------------------------------------
# Analyzers / normalizer (vão automaticamente para os settings do índice)
# ---------------------------------------------------------------------------
_so_digitos = char_filter("so_digitos", "pattern_replace", pattern="[^0-9]", replacement="")
_ngram_3_4 = tokenizer("ngram_3_4", "ngram", min_gram=3, max_gram=4, token_chars=["letter", "digit"])

TEXTO_SEM_ACENTO = analyzer("texto_sem_acento", tokenizer="standard", filter=["lowercase", "asciifolding"])
NGRAM_SEM_ACENTO = analyzer("ngram_sem_acento", tokenizer=_ngram_3_4, filter=["lowercase", "asciifolding"])
NGRAM_DIGITOS = analyzer("ngram_digitos", tokenizer=_ngram_3_4, char_filter=[_so_digitos])
DIGITOS_NORM = normalizer("digitos_norm", char_filter=[_so_digitos])


def _campo_texto() -> Text:
    return Text(analyzer=TEXTO_SEM_ACENTO,
                fields={"keyword": Keyword(ignore_above=256), "ngram": Text(analyzer=NGRAM_SEM_ACENTO)})


def _campo_codigo() -> Keyword:
    return Keyword(fields={"digitos": Keyword(normalizer=DIGITOS_NORM), "ngram": Text(analyzer=NGRAM_DIGITOS)})


# ---------------------------------------------------------------------------
# Documentos (ODM)
# ---------------------------------------------------------------------------
class ParticipanteDoc(InnerDoc):
    id_participante = Keyword()
    nome = _campo_texto()
    documento = _campo_codigo()
    tipo_pessoa = Keyword()  # 'PF' ou 'PJ' deduzido pelo tamanho do documento (integrante 7)


class ItemNotaDoc(InnerDoc):
    id_produto = Keyword()
    nome_produto = _campo_texto()
    gtin = _campo_codigo()
    unidade = Keyword()
    quantidade = Double()
    valor_unitario = Double()
    valor_total = Double()


class NotaFiscalDoc(Document):
    id_nota = Keyword()
    origem = Keyword()
    data_emissao = Date(format="yyyy-MM-dd")
    valor_total = Double()
    vendedor = Object(ParticipanteDoc)
    comprador = Object(ParticipanteDoc)
    itens = Nested(ItemNotaDoc)

    class Meta:
        dynamic = MetaField("strict")

    class Index:
        name = INDEX_NAME

    @classmethod
    def from_es(cls, hit):
        """Preserva o _source como veio do Elastic (sem converter datas nem descartar nulos)."""
        meta = hit.copy()
        fonte = meta.pop("_source", {})
        return cls(meta=meta, **fonte)


# ---------------------------------------------------------------------------
# Conexão e índice
# ---------------------------------------------------------------------------
_cliente = None
_indices_verificados: set[str] = set()


def conectar_elastic(host: str | None = None):
    """(Re)cria a conexão padrão (client + alias 'default' do elasticsearch-dsl)."""
    global _cliente
    _cliente = connections.create_connection(hosts=[host or config.ES_URL])
    return _cliente


def get_client():
    return _cliente if _cliente is not None else conectar_elastic()


def corpo_indice() -> dict:
    """{'mappings': ..., 'settings': ...} gerado a partir das classes acima."""
    return NotaFiscalDoc._index.to_dict()


def criar_indice(es=None) -> None:
    es = es or get_client()
    es.indices.create(index=config.ES_INDEX, **corpo_indice())


def recriar_indice(es=None) -> None:
    """APAGA o índice (se existir) e o cria vazio com o mapping."""
    es = es or get_client()
    es.indices.delete(index=config.ES_INDEX, ignore_unavailable=True)
    criar_indice(es)
    _indices_verificados.add(config.ES_INDEX)


def garantir_indice(es=None) -> None:
    """Cria o índice se não existir (não apaga nada)."""
    es = es or get_client()
    if not es.indices.exists(index=config.ES_INDEX):
        criar_indice(es)


def _es():
    es = get_client()
    if config.ES_INDEX not in _indices_verificados:
        garantir_indice(es)
        _indices_verificados.add(config.ES_INDEX)
    return es


# ---------------------------------------------------------------------------
# Validação
# ---------------------------------------------------------------------------
def validar_nota(doc: dict, estrito: bool = True) -> None:
    """Levanta ValueError com mensagem legível. estrito=False só exige as chaves
    (usado na carga do relacional, que é a fonte da verdade)."""
    for campo in ("data_emissao", "valor_total", "vendedor", "comprador"):
        if doc.get(campo) in (None, ""):
            raise ValueError(f"Campo obrigatório ausente: {campo}")
    for papel in ("vendedor", "comprador"):
        p = doc[papel]
        if not isinstance(p, dict):
            raise ValueError(f"{papel} deve ser um objeto")
        if estrito and (not p.get("nome") or not p.get("documento")):
            raise ValueError(f"{papel} precisa de 'nome' e 'documento'")
    if not isinstance(doc.get("itens", []), list):
        raise ValueError("'itens' deve ser uma lista")


def _preparar(doc: dict, estrito: bool = True) -> dict:
    validar_nota(doc, estrito)
    d = dict(doc)
    d.setdefault("itens", [])
    d.setdefault("origem", "elastico")
    d.setdefault("id_nota", None)
    return d


# ---------------------------------------------------------------------------
# CRUD (ODM)
# ---------------------------------------------------------------------------
def _documento(dados: dict, id_doc: str | None = None) -> NotaFiscalDoc:
    meta = {"index": config.ES_INDEX}
    if id_doc is not None:
        meta["id"] = id_doc
    return NotaFiscalDoc(meta=meta, **dados)


def _referencia(id_nota: str | int) -> NotaFiscalDoc:
    return NotaFiscalDoc(meta={"id": str(id_nota), "index": config.ES_INDEX})


def _busca() -> Search:
    return Search(using=_es(), index=config.ES_INDEX)


def create_nota_doc(dados: dict, refresh: bool = False) -> str:
    """Grava uma nota. Com id_nota -> _id = id_nota (sobrescreve se já existir).
    Devolve o _id (str)."""
    d = _preparar(dados)
    id_doc = str(d["id_nota"]) if d["id_nota"] is not None else None
    doc = _documento(d, id_doc)
    doc.save(using=_es(), index=config.ES_INDEX, refresh=refresh, validate=False, skip_empty=False)
    return doc.meta.id


def create_notas_doc_em_lote(docs, tamanho_lote: int = 1000) -> int:
    """Carga em massa (bulk) usada pelo integrador. Devolve quantos documentos foram gravados.
    Levanta BulkIndexError se algum documento for rejeitado pelo mapping."""
    es = _es()

    def acoes():
        for doc in docs:
            d = _preparar(doc, estrito=False)
            id_doc = str(d["id_nota"]) if d["id_nota"] is not None else None
            yield _documento(d, id_doc).to_dict(include_meta=True, skip_empty=False)

    sucesso, _ = helpers.bulk(es, acoes(), chunk_size=tamanho_lote, raise_on_error=True)
    return sucesso


def read_nota_doc(id_nota: str | int) -> dict | None:
    try:
        doc = NotaFiscalDoc.get(id=str(id_nota), using=_es(), index=config.ES_INDEX)
    except NotFoundError:
        return None
    if doc is None:
        return None
    return {"_id": doc.meta.id, **doc.to_dict(skip_empty=False)}


def _query_filtros(filtros: dict | None) -> Q:
    """filtros aceitos: texto (nome de participante, documento ou nome de produto),
    data_inicial / data_final ('AAAA-MM-DD'), origem ('relacional' | 'elastico')."""
    f = filtros or {}
    must, filtro = [], []
    if f.get("texto"):
        t = f["texto"]
        digitos = "".join(c for c in t if c.isdigit()) or "-"
        must.append(Q("bool", minimum_should_match=1, should=[
            Q("multi_match", query=t, fields=["vendedor.nome", "comprador.nome"], fuzziness="AUTO"),
            Q("term", **{"vendedor.documento.digitos": digitos}),
            Q("term", **{"comprador.documento.digitos": digitos}),
            Q("nested", path="itens",
              query=Q("match", **{"itens.nome_produto": {"query": t, "fuzziness": "AUTO"}})),
        ]))
    if f.get("data_inicial") or f.get("data_final"):
        intervalo = {"format": "yyyy-MM-dd"}
        if f.get("data_inicial"):
            intervalo["gte"] = f["data_inicial"]
        if f.get("data_final"):
            intervalo["lte"] = f["data_final"]
        filtro.append(Q("range", data_emissao=intervalo))
    if f.get("origem"):
        filtro.append(Q("term", origem=f["origem"]))
    if not must and not filtro:
        return Q("match_all")
    return Q("bool", must=must or [Q("match_all")], filter=filtro)


def read_notas_doc(filtros: dict | None = None, limit: int = 100, offset: int = 0) -> list[dict]:
    """Mais recentes primeiro. Cada item traz '_id'. (limit + offset <= 10000 no Elastic.)"""
    busca = _busca().query(_query_filtros(filtros)).sort("-data_emissao")[offset:offset + limit]
    return [{"_id": hit.meta.id, **hit.to_dict()} for hit in busca.execute()]


def count_notas_doc(filtros: dict | None = None) -> int:
    return _busca().query(_query_filtros(filtros)).count()


def update_nota_doc(id_nota: str | int, campos: dict, refresh: bool = False) -> bool:
    """Atualização PARCIAL (se 'campos' trouxer 'itens', a lista inteira é substituída)."""
    if not campos:
        return read_nota_doc(id_nota) is not None
    try:
        _referencia(id_nota).update(using=_es(), index=config.ES_INDEX, refresh=refresh, **campos)
    except NotFoundError:
        return False
    return True


def delete_nota_doc(id_nota: str | int, refresh: bool = False) -> bool:
    try:
        _referencia(id_nota).delete(using=_es(), index=config.ES_INDEX, refresh=refresh)
    except NotFoundError:
        return False
    return True
