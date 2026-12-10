"""Página /integracao: ativar, desativar e acompanhar a integração contínua."""
import asyncio
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from src.integracao import controle

router = APIRouter(prefix="/integracao", tags=["integração"])
_PAGINA = Path(__file__).parent / "integracao_web" / "pagina.html"


@router.get("", response_class=HTMLResponse)
def pagina():
    return _PAGINA.read_text(encoding="utf-8")


@router.get("/api/estado")
async def estado():
    return await asyncio.to_thread(controle.situacao)


@router.post("/api/ativar")
async def ativar():
    await asyncio.to_thread(controle.ativar)
    return await asyncio.to_thread(controle.situacao)


@router.post("/api/desativar")
async def desativar():
    await asyncio.to_thread(controle.desativar)
    return await asyncio.to_thread(controle.situacao)


@router.post("/api/reenviar-falhas")
async def reenviar_falhas():
    await asyncio.to_thread(controle.reenviar_falhas)
    return await asyncio.to_thread(controle.situacao)
