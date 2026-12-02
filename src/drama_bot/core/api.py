"""Loopback-only development HTTP API; the identity is fixed by trusted assembly.

Responsible for: bearer-token check, the fixed local identity, allow-list authorization and
mapping core errors to HTTP status (403 Forbidden, 409 Conflict, 422 invalid input).
Not responsible for: business rules (CoreService), LLM calls (the injected planner) or
transport security; it must only be bound to loopback.
Key exports: build_router.
Design and failure semantics: the request body never carries an identity (extra fields are
rejected with 422), so one caller cannot act as another user. Without a configured fixed
identity every route fails closed with 403. Chat only proposes drafts; /drafts/confirm is
the single route that can lead to video jobs, and it is idempotent.
"""
import io
import json
import secrets
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import Response
from pydantic import Field, ValidationError

from drama_bot.contracts import FrozenModel, Identity

from .errors import Conflict, Forbidden
from .requests import CreationRequest, PatchRequest


class ChatRequest(FrozenModel):
    text: str = Field(min_length=1, max_length=4000)  # 4000 chars: generous for one prompt
    event_id: str | None = None


class ConfirmRequest(FrozenModel):
    draft_id: str | None = None
    event_id: str | None = None


def build_router(service, settings, local_identity: Identity | None = None):
    """Build the router; `local_identity=None` makes every authenticated route return 403."""
    router = APIRouter()

    def identity(authorization: str | None = Header(default=None)):
        token = settings.local_api_token
        expected = "Bearer " + token.get_secret_value() if token else ""
        if not token or not authorization or not secrets.compare_digest(authorization, expected):
            raise HTTPException(401, "需要本地 Bearer token")
        if local_identity is None:
            raise HTTPException(403, "未配置固定本地身份；不能信任请求体身份")
        try:
            service.authorize(local_identity)
        except Forbidden as exc:
            raise HTTPException(403, str(exc)) from None
        return local_identity

    def call(fn, *args, **kwargs):
        """Run a service call and translate its failures into HTTP errors."""
        try:
            return fn(*args, **kwargs)
        except Forbidden as exc:
            raise HTTPException(403, str(exc)) from None
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from None
        except (ValueError, ValidationError) as exc:
            raise HTTPException(422, str(exc)) from None

    @router.post("/projects", status_code=201)
    def create(request: CreationRequest, who=Depends(identity)):
        return call(service.create_project, who, request)

    @router.get("/projects/{project_id}")
    def project(project_id: str, who=Depends(identity)):
        return call(service.get_project, who, project_id)

    @router.post("/projects/{project_id}/versions", status_code=201)
    def patch(project_id: str, request: PatchRequest, who=Depends(identity)):
        return call(service.patch_version, who, project_id, request)

    @router.get("/jobs/{job_id}")
    def job(job_id: str, who=Depends(identity)):
        return call(service.get_job, who, job_id)

    @router.post("/jobs/{job_id}/retry")
    def retry(job_id: str, who=Depends(identity)):
        call(service.retry_job, who, job_id)
        return {"state": "queued"}

    @router.post("/chat")
    def chat(request: ChatRequest, who=Depends(identity)):
        return call(service.handle_message, who, request.text, request.event_id)

    @router.get("/draft")
    def draft(draft_id: str | None = None, who=Depends(identity)):
        return call(service.get_draft, who, draft_id)

    @router.post("/drafts/confirm")
    def confirm(request: ConfirmRequest, who=Depends(identity)):
        return call(service.confirm_draft, who, request.draft_id, request.event_id)

    @router.get("/projects/{project_id}/outputs")
    def outputs(project_id: str, version_id: str | None = None, who=Depends(identity)):
        return call(service.project_outputs, who, project_id, version_id)

    @router.get("/projects/{project_id}/export")
    def export(project_id: str, version_id: str | None = None, who=Depends(identity)):
        manifest = call(service.export_project, who, project_id, version_id)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for asset in manifest["assets"]:
                path = Path(asset["path"])
                relative = f"assets/{asset['id']}.mp4"
                archive.write(path, relative)
                asset["path"] = relative
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        return Response(output.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="project.zip"'})

    return router
