"""
Testes do integrador (integrante 7): normalização, outbox, publicador, consumidor, sync inverso,
bootstrap e reconciliação. NÃO precisam de Docker: usam um Elasticsearch simulado (FakeES, que
reproduz o versionamento externo e a indisponibilidade) e o TestRabbitBroker do FastStream.
Rodar:  pytest tests/test_integracao.py -v
"""
import asyncio
import sqlite3
import uuid
from pathlib import Path

import pytest
from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
from elasticsearch import ApiError, BadRequestError, ConflictError, NotFoundError
from elasticsearch import ConnectionError as ESConnectionError
from faststream.rabbit import TestRabbitBroker

from src import config
from src.integracao import consumidor, integrador, outbox, publicador
from src.integracao import config_mensageria as cm
from src.integracao.eventos import EventoNota, TipoEvento
from src.integracao.normalizador import (limpar_documento, limpar_gtin, normalizar_texto,
                                         padronizar_data, para_numero)
from src.persistencia import odm

SCHEMA = Path(__file__).with_name("schema_teste.sql")


# ---------------------------------------------------------------------------
# Dublês
# ---------------------------------------------------------------------------
def _erro(cls, status):
    meta = ApiResponseMeta(status=status, http_version="1.1", headers=HttpHeaders(),
                           duration=0.0, node=NodeConfig("http", "localhost", 9200))
    return cls("erro simulado", meta, {})


class _Indices:
    def __init__(self, es):
        self.es = es

    def exists(self, index):
        return self.es.indice_existe

    def create(self, index, **_):
        self.es.indice_existe = True

    def delete(self, index, **_):
        self.es.indice_existe = False
        self.es.docs.clear()

    def refresh(self, index):
        pass


# [E2 T7.8 · SEM REF-A para a carga] O FakeES do REF-A (tests/test_integracao.py, linhas 40 a 120) acrescenta `_Indices.get_mapping/put_mapping(meta=...)`, `FakeES.options()` e `ping()`
# (usados por `preparar_indice`/`controle`). Para testar a CARGA EM MASSA ele ainda precisa de: `indices.get_settings/put_settings` (guardar e devolver `refresh_interval` e
# `number_of_replicas`, para provar que são restaurados), e um substituto de `helpers.parallel_bulk` (faça `monkeypatch.setattr(helpers, "parallel_bulk", fake)`): para cada ação, respeita
# `_version`/`_version_type="external"` como o `index()` já faz, devolve `(True, {...})` ou `(False, {"index": {"_id": ..., "status": 409|400}})`. Mantenha o campo de falha configurável para o teste do CA19.
class FakeES:
    """Mínimo do cliente Elasticsearch, com versionamento externo e 'fora do ar'."""

    def __init__(self):
        self.docs: dict[str, tuple[int, dict]] = {}
        self.tumulos: dict[str, int] = {}
        self.fora_do_ar = 0           # quantas chamadas seguintes falham com ConnectionError
        self.indice_existe = True
        self.indices = _Indices(self)

    def _checar(self):
        if self.fora_do_ar > 0:
            self.fora_do_ar -= 1
            raise ESConnectionError("Elastic indisponível")

    def index(self, index, document, id=None, version=None, version_type=None):
        self._checar()
        id = str(id) if id is not None else uuid.uuid4().hex
        if version_type == "external":
            atual = self.docs[id][0] if id in self.docs else self.tumulos.get(id, 0)
            if version <= atual:
                raise _erro(ConflictError, 409)
        else:
            version = (self.docs[id][0] + 1) if id in self.docs else 1
        self.docs[id] = (version, dict(document))
        return {"result": "created"}

    def delete(self, index, id, version=None, version_type=None):
        self._checar()
        id = str(id)
        atual = self.docs[id][0] if id in self.docs else self.tumulos.get(id, 0)
        if version_type == "external" and version <= atual:
            raise _erro(ConflictError, 409)
        if id not in self.docs:
            raise _erro(NotFoundError, 404)
        del self.docs[id]
        self.tumulos[id] = version or atual + 1

    def count(self, index):
        return {"count": len(self.docs)}

    def scan(self, es=None):
        return [{"_id": i, "_source": dict(d)} for i, (_, d) in list(self.docs.items())]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def db(tmp_path):
    caminho = tmp_path / "teste.db"
    conn = sqlite3.connect(caminho)
    conn.executescript(SCHEMA.read_text())
    conn.execute("INSERT INTO participante (nome, documento) VALUES ('ACME LTDA', '12.345.678/0001-90')")
    conn.execute("INSERT INTO participante (nome, documento) VALUES ('MARIA', '123.456.789-09')")
    conn.execute("INSERT INTO produto (nome_produto, gtin, unidade) VALUES ('Dipirona Sódica', '5026492438935', 'CX')")
    conn.commit()
    conn.close()
    outbox.instalar(caminho)          # sem os triggers nada vai para o outbox
    return caminho


@pytest.fixture
def es(monkeypatch):
    fake = FakeES()
    monkeypatch.setattr(config, "ES_INDEX", "notas_teste")
    monkeypatch.setattr(odm, "get_client", lambda: fake)
    monkeypatch.setattr(integrador, "_ler_documentos_elastic", lambda _es: fake.scan())
    monkeypatch.setattr(consumidor, "_vistos", consumidor.EventosVistos())
    monkeypatch.setattr(consumidor, "_indice_ok", set())
    monkeypatch.setattr(cm, "ESPERA_INICIAL_S", 0)
    return fake


def sql(db, comando, params=()):
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON")
    with conn:
        cur = conn.execute(comando, params)
    conn.close()
    return cur.lastrowid


# [E2 T7.8 RN08] Esta função insere `valor_total` na mão (SQL cru) e vale como atalho de teste: o SQL cru NÃO passa pelo ORM, então não há cálculo de total aqui. Para os testes novos
# da integração isso basta; para testar a regra do total use `orm.create_nota_fiscal` (REF-A: `criar_nota` usa o ORM).
def criar_nota(db, valor=500.0):
    id_nota = sql(db, "INSERT INTO nota_fiscal (data_emissao, valor_total, id_vendedor, id_comprador) "
                      "VALUES ('2026-12-03', ?, 1, 2)", (valor,))
    sql(db, "INSERT INTO item_nota VALUES (?, 1, '2', '250.00', ?)", (id_nota, valor))
    return id_nota


def publicar_e_consumir(db):
    """Publicador -> (TestRabbitBroker) -> consumidor. Devolve quantos eventos foram publicados."""
    async def rodar():
        async with TestRabbitBroker(consumidor.broker):
            return await publicador.publicar_pendentes(consumidor.broker, db)
    return asyncio.run(rodar())


def doc_elastico(**extra):
    d = {"id_nota": None, "origem": "elastico", "data_emissao": "03/12/2026", "valor_total": "100,50",
         "vendedor": {"nome": " acme  ltda ", "documento": "CNPJ: 12.345.678/0001-90"},
         "comprador": {"nome": "Joao Novo", "documento": "987.654.321-00"},
         "itens": [{"nome_produto": "Caneta Azul", "gtin": "7891234567895", "unidade": "un",
                    "quantidade": "10", "valor_unitario": "10,05", "valor_total": 100.5}]}
    d.update(extra)
    return d


def contar(db, tabela):
    conn = sqlite3.connect(db)
    n = conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]
    conn.close()
    return n


# ---------------------------------------------------------------------------
# Normalização ("Documento com dados sujos -> normalização correta")
# ---------------------------------------------------------------------------
# [E2 T7.1 T7.8 RN19] REMOVER os três testes do normalizador (`test_documento_cnpj_cpf_e_zeros`, `test_gtin_texto_numero_data`, `test_normalizar_nota_liga_desliga_e_nao_altera_entrada`) e o import de `normalizador`.
# No lugar entra um teste de CA12: nota com CNPJ mascarado e nome com acento chega ao FakeES IGUAL ao SQLite.
def test_documento_cnpj_cpf_e_zeros():
    assert limpar_documento("CNPJ: 12.345.678/0001-90") == ("12345678000190", "PJ")
    assert limpar_documento("123.456.789-09") == ("12345678909", "PF")
    assert limpar_documento("2345678000190") == ("02345678000190", "PJ")     # 13 dígitos: zero perdido
    assert limpar_documento("1234567890") == ("01234567890", "PF")


def test_gtin_texto_numero_data():
    assert limpar_gtin("7459 79590236") == "745979590236"
    assert limpar_gtin("123") is None and limpar_gtin(None) is None
    assert normalizar_texto("  José   da  Sílva ") == "JOSE DA SILVA"
    assert para_numero("2419.32") == 2419.32 and para_numero("1.234,56") == 1234.56
    assert para_numero("abc") is None
    assert padronizar_data("19/04/2023") == "2023-04-19" and padronizar_data("2023-04-19") == "2023-04-19"
    with pytest.raises(ValueError):
        padronizar_data("32/13/2023")


def test_normalizar_nota_liga_desliga_e_nao_altera_entrada():
    d = doc_elastico()
    copia = {**d}
    assert integrador.normalizar_nota(d, desativar_normalizacao=True) is d
    n = integrador.normalizar_nota(d, desativar_normalizacao=False)
    assert d == copia                                                   # entrada intacta
    assert n["data_emissao"] == "2026-12-03" and n["valor_total"] == 100.5
    assert n["vendedor"] == {"nome": "ACME LTDA", "documento": "12345678000190", "tipo_pessoa": "PJ"}
    assert n["itens"][0]["quantidade"] == 10.0 and n["itens"][0]["valor_unitario"] == 10.05
    assert integrador.normalizar_nota(n, False) == n                    # idempotente


# ---------------------------------------------------------------------------
# Outbox
# ---------------------------------------------------------------------------
# [E2 T7.8] Mantém-se. Acrescente (REF-A, `test_triggers_registram_a_escrita_e_o_evento_agrupa_por_nota` e `test_alterar_participante_atualiza_todas_as_notas_dele`): a VERSÃO é o id do
# outbox e cresce; corrigir o nome de um participante gera evento para TODAS as notas dele (CA09).
def test_outbox_registra_crud_e_rollback(db):
    id_nota = criar_nota(db)
    conn = outbox.conectar(db)
    tipos = [r["event_type"] for r in outbox.buscar_pendentes(conn)]
    assert tipos[0] == "nota.criada" and "nota.atualizada" in tipos
    grupo = outbox.agrupar_por_nota(outbox.buscar_pendentes(conn))
    assert len(grupo) == 1 and grupo[0]["event_type"] == "nota.criada"   # 1 evento por nota

    antes = contar(db, "outbox_evento")
    c = sqlite3.connect(db)                                              # transação desfeita
    c.execute("INSERT INTO nota_fiscal (data_emissao, valor_total, id_vendedor, id_comprador) "
              "VALUES ('2026-01-01', 1, 1, 2)")
    c.rollback()
    c.close()
    assert contar(db, "outbox_evento") == antes                          # evento some junto
    sql(db, "DELETE FROM item_nota WHERE id_nota = ?", (id_nota,))
    sql(db, "DELETE FROM nota_fiscal WHERE id_nota = ?", (id_nota,))
    ultimo = outbox.agrupar_por_nota(outbox.buscar_pendentes(outbox.conectar(db)))[0]
    assert ultimo["event_type"] == "nota.excluida"


# ---------------------------------------------------------------------------
# Fluxo ponta a ponta: SQLite -> outbox -> RabbitMQ -> consumidor -> Elastic
# ---------------------------------------------------------------------------
def test_criar_atualizar_excluir_chegam_ao_elastic(db, es):
    id_nota = criar_nota(db)
    assert publicar_e_consumir(db) == 1
    versao, doc = es.docs[str(id_nota)]
    assert doc["origem"] == "relacional" and doc["vendedor"]["documento"] == "12345678000190"
    assert doc["itens"][0]["quantidade"] == 2.0                           # normalizado (era '2')

    sql(db, "UPDATE nota_fiscal SET valor_total = 999 WHERE id_nota = ?", (id_nota,))
    assert publicar_e_consumir(db) == 1
    assert es.docs[str(id_nota)][1]["valor_total"] == 999.0

    sql(db, "DELETE FROM item_nota WHERE id_nota = ?", (id_nota,))
    sql(db, "DELETE FROM nota_fiscal WHERE id_nota = ?", (id_nota,))
    assert publicar_e_consumir(db) == 1
    assert str(id_nota) not in es.docs
    assert publicar_e_consumir(db) == 0                                   # nada pendente


def test_rabbitmq_indisponivel_evento_permanece_pendente(db):
    criar_nota(db)

    class BrokerFora:
        async def publish(self, *a, **k):
            raise ConnectionError("RabbitMQ fora do ar")

    with pytest.raises(ConnectionError):
        asyncio.run(publicador.publicar_pendentes(BrokerFora(), db))
    assert len(outbox.buscar_pendentes(outbox.conectar(db))) > 0           # nada foi marcado como publicado


def test_rabbitmq_volta_e_evento_pendente_e_entregue(db, es):
    id_nota = criar_nota(db)

    class BrokerFora:
        async def publish(self, *a, **k):
            raise ConnectionError("fora")

    with pytest.raises(ConnectionError):
        asyncio.run(publicador.publicar_pendentes(BrokerFora(), db))
    assert publicar_e_consumir(db) == 1 and str(id_nota) in es.docs


# ---------------------------------------------------------------------------
# Consumidor: falhas, reentrega, idempotência, ordem
# ---------------------------------------------------------------------------
def evento(db, id_nota, tipo=TipoEvento.ATUALIZADA, version=10, **mudancas):
    payload = outbox.montar_documento_nota(outbox.conectar(db), id_nota)
    payload.update(mudancas)
    return EventoNota(event_type=tipo, aggregate_id=id_nota, version=version,
                      payload=None if tipo is TipoEvento.EXCLUIDA else payload)


def test_elastic_indisponivel_reprocessa_e_depois_vai_para_dlq(db, es):
    id_nota = criar_nota(db)
    es.fora_do_ar = 2                                                      # falha 2x, na 3ª funciona
    r = asyncio.run(consumidor.processar_com_retentativas(evento(db, id_nota), es))
    assert r == "indexado" and str(id_nota) in es.docs

    es.fora_do_ar = 99                                                     # nunca volta
    with pytest.raises(ESConnectionError):                                 # exceção => REJECT => DLQ
        asyncio.run(consumidor.processar_com_retentativas(evento(db, id_nota, version=11), es))


def test_mensagem_duplicada_nao_duplica(db, es):
    id_nota = criar_nota(db)
    ev = evento(db, id_nota, TipoEvento.CRIADA)
    assert consumidor.aplicar_evento(ev, es) == "indexado"
    assert consumidor.aplicar_evento(ev, es) == "duplicado"                # event_id já visto
    consumidor._vistos = consumidor.EventosVistos()                        # simula reinício do consumidor
    assert consumidor.aplicar_evento(ev, es) == "ignorado_versao_antiga"   # versão externa protege
    assert len(es.docs) == 1


def test_evento_antigo_nao_sobrescreve_novo(db, es):
    id_nota = criar_nota(db)
    novo = evento(db, id_nota, version=200, valor_total=777.0)
    antigo = evento(db, id_nota, version=100, valor_total=1.0)
    assert consumidor.aplicar_evento(novo, es) == "indexado"
    assert consumidor.aplicar_evento(antigo, es) == "ignorado_versao_antiga"
    assert es.docs[str(id_nota)][1]["valor_total"] == 777.0
    # exclusão antiga também não apaga documento mais novo
    assert consumidor.aplicar_evento(evento(db, id_nota, TipoEvento.EXCLUIDA, version=150), es) \
        == "ignorado_versao_antiga"
    assert str(id_nota) in es.docs


def test_evento_invalido_e_rejeitado_na_validacao():
    with pytest.raises(ValueError):
        EventoNota(event_type=TipoEvento.CRIADA, aggregate_id=1, version=1, payload=None)


def test_classificacao_de_erros_transitorios_e_permanentes():
    assert consumidor.erro_transitorio(ESConnectionError("x"))               # Elastic fora do ar
    assert consumidor.erro_transitorio(_erro(ApiError, 503))                 # sobrecarga
    assert not consumidor.erro_transitorio(_erro(BadRequestError, 400))      # mapping rejeitado
    assert not consumidor.erro_transitorio(ValueError("payload ruim"))


def test_erro_permanente_vai_direto_para_dlq_sem_retentar(db, es):
    id_nota = criar_nota(db)
    ev = evento(db, id_nota, data_emissao="data-invalida")                    # normalização falha
    chamadas = []

    async def dormir(s):
        chamadas.append(s)

    with pytest.raises(ValueError):
        asyncio.run(consumidor.processar_com_retentativas(ev, es, dormir))
    assert chamadas == []                                                     # nenhuma espera/retentativa


# ---------------------------------------------------------------------------
# Elastic -> relacional
# ---------------------------------------------------------------------------
# [E2 T7.1 T7.8 RN17] DAQUI até `test_erro_no_sqlite_faz_rollback_total` (inclusive) são os testes de ELASTIC -> RELACIONAL (`test_nota_criada_no_elastic...`, `test_sincronizar_duas_vezes...`,
# `test_chave_natural...`, `test_erro_no_sqlite...`): REMOVER. Em seu lugar: `test_o_elastic_nunca_prevalece_sobre_o_sqlite` (REF-A, linha 509).
def test_nota_criada_no_elastic_e_importada_para_o_sqlite(db, es):
    es.docs["abc123"] = (1, doc_elastico())
    rel = integrador.sincronizar_elastic_para_relacional(db, es)
    assert rel["notas_inseridas"] == 1 and rel["itens_inseridos"] == 1
    assert rel["participantes_novos"] == 1            # ACME já existia (documento com máscara diferente)
    assert rel["produtos_novos"] == 1
    assert contar(db, "participante") == 3 and contar(db, "nota_fiscal") == 1
    assert "abc123" not in es.docs                    # _id automático trocado pelo id_nota
    (_, novo), = es.docs.values()
    assert novo["origem"] == "relacional" and novo["id_nota"] == 1


def test_sincronizar_duas_vezes_nao_duplica(db, es):
    es.docs["abc123"] = (1, doc_elastico())
    integrador.sincronizar_elastic_para_relacional(db, es)
    snapshot = (contar(db, "nota_fiscal"), contar(db, "participante"),
                contar(db, "produto"), contar(db, "item_nota"))
    rel2 = integrador.sincronizar_elastic_para_relacional(db, es)
    assert rel2["notas_inseridas"] == 0 and rel2["ignorados_origem_relacional"] == 1
    assert snapshot == (contar(db, "nota_fiscal"), contar(db, "participante"),
                        contar(db, "produto"), contar(db, "item_nota"))


def test_chave_natural_evita_duplicar_se_o_elastic_nao_foi_atualizado(db, es):
    es.docs["abc123"] = (1, doc_elastico())
    integrador.sincronizar_elastic_para_relacional(db, es)
    es.docs.clear()
    es.docs["abc123"] = (1, doc_elastico())           # como se a regravação no Elastic tivesse falhado
    rel = integrador.sincronizar_elastic_para_relacional(db, es)
    assert rel["notas_inseridas"] == 0 and rel["notas_ja_existentes"] == 1
    assert contar(db, "nota_fiscal") == 1


def test_erro_no_sqlite_faz_rollback_total(db, es):
    es.docs["a"] = (1, doc_elastico())
    es.docs["b"] = (1, doc_elastico(valor_total="55,00", itens=[
        {"nome_produto": "X", "gtin": None, "unidade": "UN", "quantidade": "1",
         "valor_unitario": "1", "valor_total": 1.0}]))
    original = integrador._Resolvedor.item

    def explode(self, *a, **k):
        if self.rel["itens_inseridos"] >= 1:
            raise sqlite3.IntegrityError("falha simulada")
        return original(self, *a, **k)

    integrador._Resolvedor.item = explode
    try:
        with pytest.raises(sqlite3.IntegrityError):
            integrador.sincronizar_elastic_para_relacional(db, es)
    finally:
        integrador._Resolvedor.item = original
    assert contar(db, "nota_fiscal") == 0 and contar(db, "participante") == 2   # nada ficou
    assert set(es.docs) == {"a", "b"}                                            # Elastic intacto


# ---------------------------------------------------------------------------
# Bootstrap x contínuo, reconciliação
# ---------------------------------------------------------------------------
# [E2 T7.5 T7.11 T7.8 RN21] REMOVER/SUBSTITUIR: o bootstrap com `forcar` que PRESERVA notas do Elasticsearch deixa de existir (o SQLite sempre prevalece). Entram os testes de
# `--forcar` do REF-A (`test_forcar_apaga_o_elastic_e_recarrega_do_sqlite`, `test_forcar_preserva_o_sqlite`, `test_forcar_so_age_com_a_integracao_ligada`) e os da carga em massa
# (lista na seção "Testes" da especificação: V0, falha parcial, retomada, configurações restauradas, contagem).
def test_bootstrap_recusa_indice_populado_e_forcar_preserva_notas_do_elastic(db, es, monkeypatch):
    criar_nota(db)
    monkeypatch.setattr(odm, "create_notas_doc_em_lote",
                        lambda docs: [es.index(config.ES_INDEX, d, id=d["id_nota"]) for d in docs] and len(docs))
    es.docs["so_elastic"] = (1, doc_elastico())
    with pytest.raises(RuntimeError):
        integrador.bootstrap_relacional_para_elastic(db, es)
    assert "so_elastic" in es.docs                                            # nada foi apagado
    integrador.bootstrap_relacional_para_elastic(db, es, forcar=True)
    assert contar(db, "nota_fiscal") == 2                                     # nota do Elastic foi salva
    assert len(es.docs) == 2


# [E2 T7.4 CA10] Adapte para o REF-A (`test_reconciliar_enfileira_faltando_sobrando_e_divergentes`, `test_reconciliar_sem_corrigir_nao_enfileira`): sem `origem`; documento sobrando e divergente
# viram eventos; `corrigir=False` só relata.
def test_reconciliacao_detecta_e_corrige_via_outbox(db, es):
    n1, n2 = criar_nota(db), criar_nota(db, 300.0)
    rel = integrador.reconciliar(db, es)
    assert rel["faltando_no_elastic"] == [n1, n2]
    publicar_e_consumir(db)                                                   # consome o que já está no outbox
    assert integrador.reconciliar(db, es)["faltando_no_elastic"] == []
    es.docs[str(n1)][1]["valor_total"] = 1.0                                  # divergência
    es.docs["999"] = (1, {**es.docs[str(n2)][1], "id_nota": 999})             # sobra
    rel = integrador.reconciliar(db, es, corrigir=True)
    assert rel["divergentes"] == [n1] and rel["sobrando_no_elastic"] == [999]
    publicar_e_consumir(db)
    assert integrador.reconciliar(db, es) == {"faltando_no_elastic": [], "sobrando_no_elastic": [],
                                              "divergentes": [], "pendentes_de_importacao": 0}
