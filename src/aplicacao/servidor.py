"""
Servidor HTTP único (FastAPI). Duas páginas independentes, URLs distintas:
  /crud   -> integrante 5 (src/aplicacao/api_rest.py)
  /busca  -> integrante 8 (src/aplicacao/busca_auditoria.py)
Dono: Integrante 2 (só junta os routers).

Rodar (na raiz do projeto):  python -m src.aplicacao.servidor
Rede local: http://<ip-da-máquina>:8000/busca
"""
# [E2 T2.1 T2.2 · MAPA DESTE ARQUIVO] REF-A: src/aplicacao/servidor.py (76 linhas contra 38). Mudanças:
#   * `lifespan` (asynccontextmanager) que chama `controle.preparar_banco()` e inicia `publicador.executar()` e `consumidor.executar()` como tarefas (cancela no fim);
#   * `app.include_router` do router de integração (arquivo NOVO `src/aplicacao/api_integracao.py` + pasta NOVA `src/aplicacao/integracao_web/`; copie do REF-A);
#   * link "/integracao" na página inicial;
#   * `--forcar` com `argparse` (função `pedir_forcar`: recusa com SystemExit se a integração está desativada, SEM apagar nada; senão grava `forcar_carga=1`);
#   * `uvicorn.run(app, ...)` SEM reload (ver abaixo).
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from src import config
from src.aplicacao.api_rest import router as router_crud
from src.aplicacao.busca_auditoria import router as router_busca
from src.integracao import controle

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
    # [T1.1 T1.2] Primeira execução: cria a cópia local do banco, instala o outbox, liga o WAL e cria as tabelas de
    # controle (`controle.preparar_banco`, idempotente). [E2 T2.1] Quando o `lifespan` existir, é nele que isto passa a rodar.
    try:
        controle.preparar_banco()
    except FileNotFoundError as erro:
        raise SystemExit(str(erro)) from None
    # [E2 T2.1 CA11] ARMADILHA: com `reload=True` o uvicorn sobe um processo-filho e reinicia a cada salvamento de arquivo. Resultado: publicador e consumidor
    # duplicados e `--forcar` executado mais de uma vez (apagaria o índice de novo a cada reload). Passe o objeto `app` (não a string) e REMOVA o reload, como o REF-A.
    # `--forcar` só grava o PEDIDO no banco (`forcar_carga=1`); quem o executa, uma vez, é o publicador, quando a integração está no ar.
    uvicorn.run("src.aplicacao.servidor:app", host=config.SERVIDOR_HOST, port=config.SERVIDOR_PORTA, reload=True)
