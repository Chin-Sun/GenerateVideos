"""Request models accepted by core: project creation and atomic multi-shot patches.

Responsible for: shape validation of caller input (duplicate shots, patch key allow-list).
Not responsible for: ownership or CAS checks, which need the database (service.py,
revisions.py), and not for natural-language understanding (planner, injected elsewhere).
Key exports: CreationRequest, PatchRequest, ALLOWED_PATCH_KEYS.
Design and failure semantics: models are frozen with extra="forbid" so a client cannot
smuggle an identity or an internal field; validation failure is a ValidationError (a
ValueError, mapped to HTTP 422). PatchRequest keeps accepting the legacy single-shot
`shot_id` + `patch` form by normalizing it into one ShotPatchOp.
"""
from typing import Literal

from pydantic import Field, model_validator

from drama_bot.contracts import FrozenModel, ShotPatchOp, ShotSpec

# Fields a patch may change. Anything else (shot_id, selected_asset_id) is internal state.
ALLOWED_PATCH_KEYS = frozenset({"prompt", "dialogue", "duration_seconds", "reference_asset_ids"})
MAX_SHOTS = 30  # Product bound for one local project; keeps one revision transaction small.


class CreationRequest(FrozenModel):
    name: str = Field(min_length=1)
    request_text: str = ""
    shots: tuple[ShotSpec, ...] = Field(min_length=1, max_length=MAX_SHOTS)
    aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"
    target_seconds: float = Field(default=60, gt=0)
    tolerance_seconds: float = Field(default=5, ge=0)
    preview: bool = True

    @model_validator(mode="after")
    def validate_shots(self):
        if len({s.shot_id for s in self.shots}) != len(self.shots):
            raise ValueError("duplicate shot_id")
        if not any(s.dialogue for s in self.shots):
            raise ValueError("中文对白剧情必须包含角色台词；请提交结构化分镜")
        if any(s.selected_asset_id for s in self.shots):
            raise ValueError("asset selection is managed internally")
        return self


class PatchRequest(FrozenModel):
    """Atomic revision of one or more shots against an expected head version (CAS)."""

    expected_head_version_id: str = Field(min_length=1)
    patches: tuple[ShotPatchOp, ...] = Field(min_length=1)
    # Shots regenerated without a spec change (RevisionPlan.affected minus patched shots).
    regenerate_shot_ids: tuple[str, ...] = ()
    # Set when a confirmed draft produced this patch; lets a replayed confirm find its version.
    source_draft_id: str | None = None

    @model_validator(mode="before")
    @classmethod
    def accept_legacy_single_shot(cls, data):
        """Fold the old `shot_id` + `patch` pair into `patches`; mixing both is ambiguous."""
        if not isinstance(data, dict) or not ({"shot_id", "patch"} & set(data)):
            return data
        if "patches" in data or not {"shot_id", "patch"} <= set(data):
            raise ValueError("use either patches or the legacy shot_id+patch pair")
        rest = {k: v for k, v in data.items() if k not in {"shot_id", "patch"}}
        return {**rest, "patches": ({"shot_id": data["shot_id"], "patch": data["patch"]},)}

    @model_validator(mode="after")
    def unique_shots(self):
        ids = [op.shot_id for op in self.patches]
        if len(set(ids)) != len(ids):
            raise ValueError("a shot may be patched only once per revision")
        return self

    @property
    def shot_id(self) -> str:
        """Legacy read view: the first patched shot."""
        return self.patches[0].shot_id

    @property
    def patch(self) -> dict:
        """Legacy read view: union of all op fields; reference ids are concatenated.

        Kept so assembly-time guards written for the single-shot form (runtime.py) still
        see a reference_asset_ids request hidden in any op of a multi-shot patch.
        """
        merged: dict = {}
        for op in self.patches:
            for key, value in op.patch.items():
                if key == "reference_asset_ids":
                    merged[key] = (*merged.get(key, ()), *value)
                else:
                    merged[key] = value
        return merged
