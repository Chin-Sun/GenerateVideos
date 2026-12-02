"""Delivery outbox processing: upload, send, review release and retry.

Responsible for: leasing queued deliveries, uploading then sending exactly the rendered
asset to the identity persisted at creation time, and the operator hooks that release or
retry a delivery.
Not responsible for: generating or rendering (worker.py) or building transports (media).
Key exports: DeliveryMixin (mixed into Worker; expects self.service, self.transport,
self.owner and self.lease_seconds).
Design and failure semantics: a send that may have reached the platform becomes
unknown_delivery and is never blindly resent, since a duplicate message cannot be recalled.
Unreviewed finals stay quality_blocked; previews are labelled drafts and need a transport
with send_preview, otherwise the delivery fails closed as preview_transport_blocked.
"""
import hashlib
import threading
from pathlib import Path

from sqlalchemy import select, update

from drama_bot.contracts import Identity, QualityEvidence

from .errors import Conflict, LeaseLost, uid
from .models import Asset, Delivery, Version


class DeliveryMixin:
    """Delivery half of Worker; all state lives in the database, none on the instance."""

    def release_reviewed_delivery(self, delivery_id):
        """Trusted operator hook after reviewing the exact rendered asset."""
        with self.service.sessions.begin() as db:
            delivery = db.get(Delivery, delivery_id)
            asset = db.get(Asset, delivery.asset_id)
            if asset.provenance == "synthetic" or not QualityEvidence.model_validate(asset.quality_json).approved:
                raise Conflict("成片质量尚未审核通过")
            if delivery.purpose == "draft_preview":
                existing = db.scalar(select(Delivery).where(Delivery.version_id == delivery.version_id,
                                      Delivery.target_key == delivery.target_key, Delivery.purpose == "final"))
                if existing:
                    return existing.id
                final = Delivery(id=uid(), version_id=delivery.version_id, asset_id=delivery.asset_id,
                                 identity_json=delivery.identity_json, target_key=delivery.target_key,
                                 purpose="final", state="queued")
                db.add(final)
                return final.id
            if delivery.state != "quality_blocked":
                raise Conflict("not quality blocked")
            delivery.state = "queued"
            return delivery.id

    def _delivery_update(self, did, token, **values):
        with self.service.sessions.begin() as db:
            n = db.execute(update(Delivery).where(Delivery.id == did, Delivery.lease_token == token,
                                                  Delivery.lease_expires_at > self.service.clock()).values(**values)).rowcount
            if n != 1:
                raise LeaseLost("delivery lease expired")

    def _delivery_call(self, delivery_id, token, fn, *args):
        """Run one transport call while extending the delivery lease in a background thread.

        Only a genuine LeaseLost (the fenced UPDATE matched no row) stops the heartbeat and
        fails the call afterwards. A transient storage error is retried on the next beat, so
        a brief hiccup cannot turn a message that was actually sent into unknown_delivery.
        """
        stop = threading.Event()
        lost = []

        def beat():
            while not stop.wait(max(0.1, self.lease_seconds / 3)):
                try:
                    self._delivery_update(delivery_id, token,
                                          lease_expires_at=self.service.clock() + self.lease_seconds)
                except LeaseLost as exc:
                    lost.append(exc)
                    return
                except Exception:  # noqa: BLE001 - transient storage error; retry on next beat
                    pass
        thread = threading.Thread(target=beat, daemon=True)
        thread.start()
        try:
            result = fn(*args)
            if lost:
                raise LeaseLost("delivery heartbeat: lease lost") from lost[0]
            return result
        finally:
            stop.set()
            thread.join()

    def deliver_once(self):
        now, token = self.service.clock(), uid()
        with self.service.sessions.begin() as db:
            db.execute(update(Delivery).where(Delivery.state == "sending", Delivery.lease_expires_at <= now)
                       .values(state="unknown_delivery", lease_token=None))
            ids = list(db.scalars(select(Delivery.id).where(Delivery.state.in_(["queued", "uploading", "uploaded", "retry_wait"]),
                                                           Delivery.lease_expires_at <= now)))
            delivery = None
            for did in ids:
                n = db.execute(update(Delivery).where(Delivery.id == did, Delivery.lease_expires_at <= now,
                                                      Delivery.state.in_(["queued", "uploading", "uploaded", "retry_wait"]))
                               .values(lease_owner=self.owner, lease_token=token,
                                       lease_expires_at=now + self.lease_seconds, attempts=Delivery.attempts + 1)).rowcount
                if n:
                    delivery = db.get(Delivery, did)
                    asset = db.get(Asset, delivery.asset_id)
                    break
        if delivery is None:
            return False
        sending = False
        try:
            quality = QualityEvidence.model_validate(asset.quality_json)
            if delivery.purpose != "draft_preview" and (asset.provenance == "synthetic" or not quality.approved):
                self._delivery_update(delivery.id, token, state="quality_blocked", lease_token=None, lease_expires_at=0)
                return True
            if hashlib.sha256(Path(asset.path).read_bytes()).hexdigest() != asset.sha256:
                raise ValueError("delivery asset hash mismatch")
            if not delivery.file_key:
                self._delivery_update(delivery.id, token, state="uploading")
                file_key = self._delivery_call(delivery.id, token, self.transport.upload, self.service.asset_result(asset))
                self._delivery_update(delivery.id, token, state="uploaded", file_key=file_key)
            else:
                file_key = delivery.file_key
            # Delivery ID includes explicit draft marker, available to protocol transports for labeling.
            # Transports MUST support this draft path; absent support fails closed.
            if delivery.purpose == "draft_preview" and not hasattr(self.transport, "send_preview"):
                self._delivery_update(delivery.id, token, state="preview_transport_blocked", lease_token=None, lease_expires_at=0)
                return True
            self._delivery_update(delivery.id, token, state="sending")
            sending = True
            identity = Identity.model_validate(delivery.identity_json)
            if delivery.purpose == "draft_preview":
                message_id = self._delivery_call(delivery.id, token, self.transport.send_preview, identity, file_key, delivery.id)
            else:
                message_id = self._delivery_call(delivery.id, token, self.transport.send, identity, file_key, delivery.id)
            self._delivery_update(delivery.id, token, state="succeeded", message_id=message_id,
                                  lease_token=None, lease_expires_at=0, error_json=None)
        except LeaseLost:
            pass
        except Exception as exc:  # noqa: BLE001 - classify any transport error by type
            try:
                self._delivery_update(delivery.id, token, state="unknown_delivery" if sending else "failed",
                                      error_json={"type": type(exc).__name__}, lease_token=None, lease_expires_at=0)
            except LeaseLost:
                pass
        return True

    def retry_delivery(self, identity, delivery_id):
        with self.service.sessions.begin() as db:
            delivery = db.get(Delivery, delivery_id)
            if not delivery:
                raise Conflict("delivery not found")
            version = db.get(Version, delivery.version_id)
            self.service._project(db, identity, version.project_id)
            if delivery.state not in {"failed", "preview_transport_blocked"}:
                raise Conflict("不确定发送不可盲目重试")
            delivery.state, delivery.lease_expires_at = "queued", 0
