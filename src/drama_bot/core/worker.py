"""One-step durable worker: claims a job, runs one stage, persists the outcome.

Responsible for: lease heartbeats, paid-submission budget reservation, the generate and
render stages, and failure classification. Delivery is inherited from DeliveryMixin.
Not responsible for: creating jobs or versions (service/revisions/conversation), HTTP
polling details (VideoProvider) or video composition (Renderer); both are injected.
Key exports: Worker.
Design and failure semantics: run repeatedly from a separate process; there is no
in-memory queue. A video job is submitted only when paid calls are enabled, an
authorization id exists, a credential exists and the atomic budget row has capacity;
otherwise the job is blocked, never guessed. An ambiguous exception after submit becomes
unknown_submission and is never resubmitted. Only the exception type is persisted because
third-party messages can contain credentials. Stale workers lose the lease and stop silently.
"""
import hashlib
import threading
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from drama_bot.contracts import (
    GenerationRequest,
    Identity,
    PaidCallsDisabled,
    RenderRequest,
    ShotSpec,
)

from .delivery import DeliveryMixin
from .errors import LeaseLost, uid
from .models import Asset, Budget, Delivery, Job, Shot, Version


class Worker(DeliveryMixin):
    def __init__(self, service, provider, renderer, transport, settings, owner=None,
                 lease_seconds=120):
        self.service, self.provider, self.renderer = service, provider, renderer
        self.transport, self.settings = transport, settings
        self.owner, self.lease_seconds = owner or uid(), lease_seconds  # lease unit: s

    @contextmanager
    def _heartbeat(self, job):
        """Extend the lease in a background thread while work runs.

        A transient exception in one heartbeat (such as a locked SQLite database when the
        machine is under load) is retried on the next beat; only a genuine LeaseLost (the
        UPDATE matched zero rows, meaning another worker took over) stops the thread and
        raises after the work finishes. Any other error type is retried silently, so a brief
        storage hiccup cannot orphan a completed render.
        """
        stop = threading.Event()
        truly_lost = []

        def beat():
            while not stop.wait(max(0.1, self.lease_seconds / 3)):
                try:
                    self.service.heartbeat(job.id, job.lease_token, self.lease_seconds)
                except LeaseLost as exc:
                    truly_lost.append(exc)
                    return
                except Exception:  # noqa: BLE001 - transient storage error; retry on next beat
                    pass
        thread = threading.Thread(target=beat, daemon=True)
        thread.start()
        try:
            yield
            if truly_lost:
                raise LeaseLost("heartbeat: lease lost") from truly_lost[0]
        finally:
            stop.set()
            thread.join()

    def _reserve_budget(self, db):
        s = self.settings
        if not (s.paid_calls_enabled and s.paid_authorization_id and s.max_paid_submissions > 0
                and s.ppapi_api_key and s.ppapi_api_key.get_secret_value()):
            raise PaidCallsDisabled("付费生成禁用：需要独立授权、凭据与预算")
        # The initial budget row is seeded before claiming work, avoiding insert races here.
        n = db.execute(update(Budget).where(Budget.authorization_id == s.paid_authorization_id,
                                           Budget.used < s.max_paid_submissions)
                       .values(used=Budget.used + 1)).rowcount
        if n != 1:
            raise PaidCallsDisabled("授权次数预算已用尽")

    def _seed_budget(self):
        if self.settings.paid_authorization_id:
            try:
                with self.service.sessions.begin() as db:
                    if not db.get(Budget, self.settings.paid_authorization_id):
                        db.add(Budget(authorization_id=self.settings.paid_authorization_id, used=0))
            except IntegrityError:
                pass  # another worker seeded the same authorization

    def run_once(self):
        self._seed_budget()
        job = self.service.claim(self.owner, self.lease_seconds)
        if not job:
            return self.deliver_once()
        resume = job.state
        try:
            with self._heartbeat(job):
                if job.kind == "generate":
                    self._generate(job)
                else:
                    self._render(job)
        except LeaseLost:
            pass  # a stale worker must not overwrite the new owner
        except PaidCallsDisabled as exc:
            self._fail(job, "blocked", type(exc).__name__, "queued")
        except Exception as exc:
            # Persist only exception type: third-party strings may contain credentials/URLs.
            with self.service.sessions() as db:
                current = db.get(Job, job.id)
                resume = current.state
            if resume == "submitting":
                self._fail(job, "unknown_submission", type(exc).__name__, "unknown_submission")
            else:
                self._fail(job, "failed", type(exc).__name__, resume)
        return True

    def _fail(self, job, state, error_type, resume):
        try:
            self.service.save_job(job.id, job.lease_token, state=state,
                                  error_json={"type": error_type, "resume_state": resume},
                                  lease_token=None, lease_expires_at=0)
        except LeaseLost:
            pass

    def _release(self, job, **values):
        self.service.save_job(job.id, job.lease_token, lease_token=None,
                              lease_expires_at=0, **values)

    def _attempt_output(self, job):
        """Never reuse a published path after a crash or lease takeover.

        Unregistered outputs remain immutable orphans for operator inspection.
        Asset registration and fenced job success commit together; a stale worker
        may publish its own file but cannot register it or overwrite a successor.
        """
        if not job.lease_token:
            raise LeaseLost("output requires an active attempt")
        return self.service.asset_root / f"{job.id}-{job.attempts}-{job.lease_token}.mp4"

    def _generate(self, job):
        with self.service.sessions() as db:
            shot = ShotSpec.model_validate(db.get(Shot, (job.version_id, job.shot_id)).spec_json)
            settings = db.get(Version, job.version_id).settings_json
            references = []
            for aid in shot.reference_asset_ids:
                asset = db.get(Asset, aid)
                references.append({"asset_id": aid, "path": asset.path, "sha256": asset.sha256})
        if not job.provider_task_id:
            with self.service.sessions.begin() as db:
                self.service.fenced(db, job.id, job.lease_token, state="submitting",
                                    submission_intent={"version_id": job.version_id, "shot_id": job.shot_id})
                self._reserve_budget(db)
            # Every ambiguous exception after this point is unknown, never automatic submit retry.
            submission = self.provider.submit(GenerationRequest(job_id=job.id, version_id=job.version_id,
                                            shot=shot, aspect_ratio=settings["aspect_ratio"], references=tuple(references)))
            self.service.save_job(job.id, job.lease_token, state="generating",
                                  provider_task_id=submission.provider_task_id)
            job.provider_task_id = submission.provider_task_id
        with self.service.sessions() as db:
            current = db.get(Job, job.id)
            saved = current.result_json
        if saved.get("download_url"):
            url = saved["download_url"]
        else:
            poll = self.provider.poll(job.provider_task_id)
            if poll.state == "pending":
                self._release(job, state="generating", next_run_at=self.service.clock() + 5)
                return
            if poll.state == "failed":
                self._fail(job, "failed", "ProviderFailed", "generating")
                return
            if not poll.download_url:
                raise ValueError("provider success without URL")
            url = poll.download_url
            self.service.save_job(job.id, job.lease_token, state="downloading", result_json={"download_url": url})
        result = self.provider.download(url, self._attempt_output(job))
        with self.service.sessions.begin() as db:
            asset = self.service.register_asset(db, job.project_id, result, job.provider_task_id)
            self.service.fenced(db, job.id, job.lease_token, state="succeeded",
                                result_json={"asset_id": asset.id, "sha256": asset.sha256},
                                lease_token=None, lease_expires_at=0, error_json=None)

    def _render(self, job):
        with self.service.sessions() as db:
            version = db.get(Version, job.version_id)
            settings = version.settings_json
            shots = list(db.scalars(select(Shot).where(Shot.version_id == job.version_id).order_by(Shot.position)))
            assets = []
            for shot in shots:
                source = db.scalar(select(Job).where(Job.version_id == job.version_id, Job.shot_id == shot.shot_id))
                if source.state != "succeeded":
                    self._release(job, state="queued", next_run_at=self.service.clock() + 5)
                    return
                asset = db.get(Asset, source.result_json["asset_id"])
                # Hash verification also catches local tampering before composition.
                if hashlib.sha256(Path(asset.path).read_bytes()).hexdigest() != asset.sha256:
                    raise ValueError("source hash mismatch")
                assets.append(self.service.asset_result(asset))
        self.service.save_job(job.id, job.lease_token, state="rendering")
        result = self.renderer.render(RenderRequest(version_id=job.version_id, assets=tuple(assets),
                        output_path=self._attempt_output(job), **settings))
        with self.service.sessions.begin() as db:
            asset = self.service.register_asset(db, job.project_id, result)
            self.service.fenced(db, job.id, job.lease_token, state="succeeded",
                                result_json={"asset_id": asset.id, "sha256": asset.sha256,
                                             "quality_status": "unverified", "preview": settings["preview"]},
                                lease_token=None, lease_expires_at=0, error_json=None)
            identity = Identity.model_validate(job.identity_json)
            purpose = "draft_preview" if settings["preview"] else "final"
            db.add(Delivery(id=uid(), version_id=job.version_id, asset_id=asset.id,
                            identity_json=identity.model_dump(), target_key=f"{identity.tenant_id}:{identity.chat_id}:{identity.user_id}",
                            purpose=purpose, state="queued" if purpose == "draft_preview" else "quality_blocked"))
