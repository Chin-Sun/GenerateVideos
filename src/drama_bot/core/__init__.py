"""Core package: durable projects, versions, jobs, workers, conversations and the dev API.

Responsible for: the public import surface of the core layer.
Not responsible for: assembling providers or planners (entrypoints inject them) and never
imports media or planner modules.
Key exports: Conflict, CoreService, CreationRequest, Forbidden, LeaseLost, PatchRequest,
Worker, build_router.
Design and failure semantics: names listed here are the compatibility contract; internal
modules (errors, requests, revisions, conversation, delivery) may move without breaking
`from drama_bot.core import ...` callers.
"""
from .api import build_router
from .service import Conflict, CoreService, CreationRequest, Forbidden, LeaseLost, PatchRequest
from .worker import Worker

__all__ = ["Conflict", "CoreService", "CreationRequest", "Forbidden", "LeaseLost",
           "PatchRequest", "Worker", "build_router"]
