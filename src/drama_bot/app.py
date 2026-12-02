"""FastAPI composition, with no network or database side effects on import.
Responsible for: assembling the FastAPI app: health and readiness routes plus the core router
bound to one service.
Not responsible for: business rules (core), LLM calls (planner) or provider calls (media); it
only wires them through runtime.service_for.
Key exports: create_app, app.
Design and failure semantics: nothing external runs at import time except building the module-
level `app`; the service and database are created in the lifespan hook. /healthz proves only
that the process is alive and always reports generation_quality=unverified. /readyz fails with a
database error rather than reporting a false ok.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from drama_bot.config import Settings
from drama_bot.core.api import build_router
from drama_bot.runtime import local_identity, planner_for, service_for


def create_app(settings=None, *, planner=None) -> FastAPI:
    """Build the app. `planner` is injected by tests; otherwise planner_for decides.

    planner_for returns None unless llm_enabled and the gateway URL and key are set, so by
    default /chat answers "planner_not_configured" and no chat request is ever made.
    """
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app):
        service = service_for(settings, planner=planner or planner_for(settings))
        app.state.service = service
        app.include_router(build_router(service, settings, local_identity(settings)))
        try:
            yield
        finally:
            service.engine.dispose()

    app = FastAPI(title="Feishu Drama MVP", version="0.1.0", lifespan=lifespan)

    @app.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok", "generation_quality": "unverified"}

    @app.get("/readyz")
    def ready():
        with app.state.service.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"database": "ok", "generation_quality": "unverified"}

    return app


app = create_app()
