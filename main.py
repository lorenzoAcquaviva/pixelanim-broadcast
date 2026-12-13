"""Punto di ingresso ASGI: uvicorn main:app"""
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from core import lifespan as core_lifespan
from api import router
from auth import auth_middleware, init_auth_db, router as auth_router

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(app):
    async with core_lifespan(app):
        init_auth_db()          # dopo init_devices_db (dentro core_lifespan), che crea la cartella del database
        yield


app = FastAPI(title="PixelAnim Broadcast", lifespan=lifespan)
app.middleware("http")(auth_middleware)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(auth_router)
app.include_router(router)
