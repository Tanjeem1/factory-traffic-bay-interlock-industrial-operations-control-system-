from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .controller.adapter import ControllerSimulator
from .persistence.repository import Repository
from .runtime import JunctionManager

DEFAULT_DB = str(Path(__file__).resolve().parent.parent / "interlock.db")


def create_app(db_path: Optional[str] = None) -> FastAPI:
    path = db_path or os.getenv("INTERLOCK_DB", DEFAULT_DB)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        repo = Repository(path)
        manager = JunctionManager(repo, ControllerSimulator())
        await manager.start()
        app.state.manager = manager
        yield
        await manager.stop()
        repo.close()

    app = FastAPI(title="Factory Floor Traffic & Bay Interlock", version="1.0.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["*"], allow_headers=["*"])
    app.include_router(router)

    # Optional: serve the built React console from the same process (used by the Docker/Render deploy).
    static_dir = os.getenv("STATIC_DIR", "")
    if static_dir and Path(static_dir).is_dir():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="console")
    return app


logging.basicConfig(level=logging.INFO)
app = create_app()