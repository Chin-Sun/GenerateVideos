"""Shared immutable transport contracts. Core owns persistence; media owns effects.

Responsible for: frozen pydantic models and Protocols that core, planner, media and the
entrypoints exchange, including the LLM screenwriter proposal contracts.
Not responsible for: persistence, network calls, prompt text, or any validation that
needs a database or a clock (those live in core / planner).
Key exports: ShotSpec, GenerationRequest, AssetResult, RenderRequest, VideoProvider,
Renderer, CharacterCard, StoryPlan, ShotPatchOp, RevisionPlan, ChatTurnOutcome,
PlannerProtocol.
Design and failure semantics: models are frozen with extra="forbid", so a drifting
field fails loudly with ValidationError instead of being silently ignored. Provider
output is never evidence of correct Chinese dialogue or lip sync. Protocols are
synchronous: durable scheduling belongs exclusively to core. PlannerProtocol only
returns proposals; it receives no VideoProvider and spends no video budget.
"""
from enum import StrEnum
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Identity(FrozenModel):
    tenant_id: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    chat_id: str = Field(min_length=1)
    message_id: str = Field(min_length=1)


class QualityStatus(StrEnum):
    UNVERIFIED = "unverified"
    PASSED = "passed"
    FAILED = "failed"


class QualityEvidence(FrozenModel):
    dialogue: QualityStatus = QualityStatus.UNVERIFIED
    lip_sync: QualityStatus = QualityStatus.UNVERIFIED
    speaker_identity: QualityStatus = QualityStatus.UNVERIFIED
    reviewer: str | None = None
    evidence_uri: str | None = None
    synthetic: bool = False

    @model_validator(mode="after")
    def require_review(self):
        if (QualityStatus.PASSED in (self.dialogue, self.lip_sync, self.speaker_identity)
                and (self.synthetic or not self.reviewer or not self.evidence_uri)):
            raise ValueError("A pass requires non-synthetic media and explicit review evidence")
        return self

    @property
    def approved(self) -> bool:
        return all(s == QualityStatus.PASSED for s in
                   (self.dialogue, self.lip_sync, self.speaker_identity))


class DialogueLine(FrozenModel):
    speaker_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    language: Literal["zh-CN"] = "zh-CN"


class ShotSpec(FrozenModel):
    shot_id: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    duration_seconds: int = Field(default=10, ge=4, le=15)
    dialogue: tuple[DialogueLine, ...] = ()
    reference_asset_ids: tuple[str, ...] = ()
    selected_asset_id: str | None = None


class GenerationRequest(FrozenModel):
    job_id: str
    version_id: str
    shot: ShotSpec
    aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"
    resolution: Literal["768P", "2K"] = "768P"
    # Internal reference descriptors are not passed directly as PPAPI JSON.
    references: tuple[dict, ...] = ()


class Submission(FrozenModel):
    provider_task_id: str = Field(min_length=1)


class PollResult(FrozenModel):
    state: Literal["pending", "succeeded", "failed"]
    download_url: str | None = None
    error: str | None = None


class AssetResult(FrozenModel):
    path: Path
    sha256: str
    duration_seconds: float = Field(gt=0)
    has_audio: bool
    provenance: Literal["provider", "synthetic", "user"]
    quality: QualityEvidence = Field(default_factory=QualityEvidence)


class RenderRequest(FrozenModel):
    version_id: str
    assets: tuple[AssetResult, ...]
    output_path: Path
    aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"
    target_seconds: float = 60
    tolerance_seconds: float = 5
    preview: bool = False


class PaidCallsDisabled(RuntimeError):
    """No explicit budget/authorization: do not perform a paid request."""


class UnknownSubmission(RuntimeError):
    """A submission may have succeeded. Core must not automatically resubmit."""


class UnsupportedCapability(RuntimeError):
    """An optional real inference capability is not configured."""


class VideoProvider(Protocol):
    def submit(self, request: GenerationRequest) -> Submission: ...
    def poll(self, provider_task_id: str) -> PollResult: ...
    def download(self, url: str, destination: Path) -> AssetResult: ...


class Renderer(Protocol):
    def render(self, request: RenderRequest) -> AssetResult: ...


class DeliveryTransport(Protocol):
    def upload(self, asset: AssetResult) -> str: ...
    def send(self, identity: Identity, file_key: str, delivery_id: str) -> str: ...


class SpeechProvider(Protocol):
    def synthesize(self, line: DialogueLine, destination: Path) -> AssetResult: ...


class LipSyncProvider(Protocol):
    def synchronize(self, video: AssetResult, audio: AssetResult,
                    destination: Path) -> AssetResult: ...


# --- LLM screenwriter proposal contracts (two-phase: propose, then user confirms) ---


class CharacterCard(FrozenModel):
    """Visual and voice anchors. Code injects these into every shot prompt verbatim."""

    speaker_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    appearance: str = Field(min_length=1)
    wardrobe: str = Field(min_length=1)
    voice_style: str = Field(min_length=1)


class StoryPlan(FrozenModel):
    """A draft proposal. Holding one never authorizes any video generation spend."""

    title: str = Field(min_length=1)
    aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"
    target_seconds: int = Field(default=60, ge=4, le=600)
    characters: tuple[CharacterCard, ...] = ()
    shots: tuple[ShotSpec, ...] = Field(min_length=1)
    summary: str = ""

    @model_validator(mode="after")
    def unique_ids(self):
        if len({s.shot_id for s in self.shots}) != len(self.shots):
            raise ValueError("Duplicate shot_id in plan")
        if len({c.speaker_id for c in self.characters}) != len(self.characters):
            raise ValueError("Duplicate speaker_id in characters")
        return self


class ShotPatchOp(FrozenModel):
    """One shot's field changes. Allowed keys are enforced by core, not by this contract."""

    shot_id: str = Field(min_length=1)
    patch: dict = Field(min_length=1)


class RevisionPlan(FrozenModel):
    """An atomic multi-shot revision proposal against one base version."""

    base_version_id: str = Field(min_length=1)
    patches: tuple[ShotPatchOp, ...] = Field(min_length=1)
    affected_shot_ids: tuple[str, ...] = Field(min_length=1)
    reused_shot_ids: tuple[str, ...] = ()
    summary: str = ""

    @model_validator(mode="after")
    def consistent_sets(self):
        patched = [p.shot_id for p in self.patches]
        if len(set(patched)) != len(patched):
            raise ValueError("A shot may be patched only once per revision")
        if not set(patched) <= set(self.affected_shot_ids):
            raise ValueError("Every patched shot must be listed as affected")
        if set(self.affected_shot_ids) & set(self.reused_shot_ids):
            raise ValueError("A shot cannot be both affected and reused")
        return self


class ChatTurnOutcome(FrozenModel):
    """Result of one conversation turn. Carries at most one proposal, never an effect."""

    action: Literal["reply", "propose_draft", "propose_revision", "rejected"]
    message: str = ""
    plan: StoryPlan | None = None
    revision: RevisionPlan | None = None
    reasons: tuple[str, ...] = ()

    @model_validator(mode="after")
    def payload_matches_action(self):
        expected = {"propose_draft": self.plan, "propose_revision": self.revision}
        for action, payload in expected.items():
            if (self.action == action) != (payload is not None):
                raise ValueError(f"Payload does not match action {self.action}")
        if self.action == "rejected" and not self.reasons:
            raise ValueError("A rejection must state its reasons")
        return self


class PlannerProtocol(Protocol):
    """LLM-backed planning. Implementations never receive or call a VideoProvider.

    Failures (LLM disabled, timeout, invalid JSON, guardrail breach) raise a planner
    error or return a rejected ChatTurnOutcome; none may resubmit or spend budget.
    """

    def plan_story(
        self, request_text: str, *, aspect_ratio: str = "9:16", target_seconds: int = 60
    ) -> StoryPlan: ...

    def revise_draft(self, draft: StoryPlan, instruction: str) -> StoryPlan: ...

    def plan_revision(
        self,
        base_version_id: str,
        shots: tuple[ShotSpec, ...],
        characters: tuple[CharacterCard, ...],
        instruction: str,
    ) -> RevisionPlan: ...
