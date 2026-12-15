"""Controllo di salute: non chiama il modello."""

from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"stato": "ok"}
