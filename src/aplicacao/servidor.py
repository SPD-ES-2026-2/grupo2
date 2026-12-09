"""
Servidor HTTP único (FastAPI). Páginas: /crud, /busca e /integracao.
Ao subir, inicia também o publicador e o consumidor (integração contínua).

Rodar (na raiz do projeto):  python -m src.aplicacao.servidor [--forcar]
  --forcar  apaga tudo no Elasticsearch e sincroniza, do zero, com o BD relacional
            (recusado se a integração estiver desativada).
"""
import argparse
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from src import config
from src.aplicacao.api_integracao import router as router_integracao
from src.aplicacao.api_rest import router as router_crud
from src.aplicacao.busca_auditoria import router as router_busca
from src.integracao import consumidor, controle, publicador

BASE = Path(__file__).parent
log = logging.getLogger("servidor")


@asynccontextmanager
async def ciclo_de_vida(_app):
    controle.preparar_banco()
    tarefas = [asyncio.create_task(publicador.executar()), asyncio.create_task(consumidor.executar())]
    try:
        yield
    finally:
        for tarefa in tarefas:
            tarefa.cancel()
        await asyncio.gather(*tarefas, return_exceptions=True)


app = FastAPI(title="Auditoria de Notas Fiscais", lifespan=ciclo_de_vida)

app.mount("/busca/static", StaticFiles(directory=BASE / "busca" / "static"), name="busca_static")
app.mount("/crud/static", StaticFiles(directory=BASE / "crud_web" / "static"), name="crud_static")
app.include_router(router_crud)
app.include_router(router_busca)
app.include_router(router_integracao)


@app.get("/", response_class=HTMLResponse)
def inicio():
    return ('<meta charset="utf-8"><h1>Auditoria de Notas Fiscais</h1>'
            '<ul><li><a href="/crud">CRUD (Elasticsearch)</a></li>'
            '<li><a href="/busca">Busca (quem, quanto, quando)</a></li>'
            '<li><a href="/integracao">Integração contínua</a></li></ul>')


def pedir_forcar() -> None:
    """Marca a carga forçada. O publicador a executa quando a integração estiver no ar."""
    controle.preparar_banco()
    if not controle.ativada():
        raise SystemExit("--forcar recusado: a integração está desativada. Ative-a em /integracao "
                         "e tente de novo. Nada foi apagado.")
    controle.gravar("forcar_carga", 1)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    analisador = argparse.ArgumentParser(description="Servidor + integração contínua")
    analisador.add_argument("--forcar", action="store_true",
                            help="apaga tudo no Elasticsearch e sincroniza do zero com o BD relacional")
    if analisador.parse_args().forcar:
        pedir_forcar()
    # sem reload: o servidor inicia processos próprios de integração e --forcar roda uma vez só
    uvicorn.run(app, host=config.SERVIDOR_HOST, port=config.SERVIDOR_PORTA)
