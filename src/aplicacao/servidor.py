"""
Servidor HTTP único (FastAPI). Duas páginas independentes, URLs distintas:
  /crud   -> integrante 5 (src/aplicacao/api_rest.py)
  /busca  -> integrante 8 (src/aplicacao/busca_auditoria.py)
Dono: Integrante 2 (só junta os routers).

Rodar (na raiz do projeto):  python -m src.aplicacao.servidor
Rede local: http://<ip-da-máquina>:8000/busca
"""
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from src import config
from src.aplicacao.api_rest import router as router_crud
from src.aplicacao.busca_auditoria import router as router_busca

BASE = Path(__file__).parent
app = FastAPI(title="Auditoria de Notas Fiscais")

app.mount("/busca/static", StaticFiles(directory=BASE / "busca" / "static"), name="busca_static")
app.mount("/crud/static", StaticFiles(directory=BASE / "crud_web" / "static"), name="crud_static")
app.include_router(router_crud)
app.include_router(router_busca)


@app.get("/", response_class=HTMLResponse)
def inicio():
    return ('<meta charset="utf-8"><h1>Auditoria de Notas Fiscais</h1>'
            '<ul><li><a href="/crud">CRUD (Elasticsearch)</a></li>'
            '<li><a href="/busca">Busca (quem, quanto, quando)</a></li></ul>')


if __name__ == "__main__":
    uvicorn.run("src.aplicacao.servidor:app", host=config.SERVIDOR_HOST, port=config.SERVIDOR_PORTA, reload=True)
