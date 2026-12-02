"""Portable relational persistence for projects, jobs, deliveries and conversations.

Responsible for: SQLAlchemy table definitions only, including the conversation tables
(ConversationSession, ConversationEvent, PlanDraft, ProjectCast) that make two-phase
drafts survive restarts.
Not responsible for: any behaviour, ownership checks or state transitions (service modules).
Key exports: Base, Project, Version, Shot, Asset, Job, Delivery, EventReceipt, Budget,
ConversationSession, ConversationEvent, PlanDraft, ProjectCast.
Design and failure semantics: `create_all` is the initial schema migration, so new tables
appear on an existing database but columns added to an old table would not; that is why the
conversation state lives in new tables instead of new columns. Versions and shots are
written once and never updated; a revision adds rows. A draft row never references a Job:
only confirmation creates jobs, which keeps unconfirmed drafts free of generation budget.
"""
from sqlalchemy import JSON, Column, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import declarative_base

Base = declarative_base()


class Project(Base):
    __tablename__ = "projects"
    id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False)
    owner_user_id = Column(String, nullable=False)
    name = Column(String, nullable=False)
    head_version_id = Column(String, nullable=False)
    created_at = Column(Float, nullable=False)


class Version(Base):
    __tablename__ = "versions"
    id = Column(String, primary_key=True)
    project_id = Column(String, nullable=False, index=True)
    parent_id = Column(String)
    number = Column(Integer, nullable=False)
    request_text = Column(String, nullable=False)
    patch_json = Column(JSON, nullable=False)
    settings_json = Column(JSON, nullable=False)
    created_at = Column(Float, nullable=False)
    __table_args__ = (UniqueConstraint("project_id", "number"),)


class Shot(Base):
    __tablename__ = "shots"
    version_id = Column(String, primary_key=True)
    shot_id = Column(String, primary_key=True)
    position = Column(Integer, nullable=False)
    spec_json = Column(JSON, nullable=False)


class Asset(Base):
    __tablename__ = "assets"
    id = Column(String, primary_key=True)
    project_id = Column(String, nullable=False, index=True)
    sha256 = Column(String, nullable=False)
    path = Column(String, nullable=False)
    mime = Column(String, nullable=False, default="video/mp4")
    duration_seconds = Column(Float, nullable=False)
    has_audio = Column(Integer, nullable=False)
    provenance = Column(String, nullable=False)
    provider_task_id = Column(String)
    quality_json = Column(JSON, nullable=False)
    license_json = Column(JSON, nullable=False, default=dict)


class Job(Base):
    __tablename__ = "jobs"
    id = Column(String, primary_key=True)
    project_id = Column(String, nullable=False, index=True)
    version_id = Column(String, nullable=False, index=True)
    shot_id = Column(String)
    kind = Column(String, nullable=False)
    state = Column(String, nullable=False, index=True)
    identity_json = Column(JSON, nullable=False)
    provider_task_id = Column(String)
    submission_intent = Column(JSON)
    lease_owner = Column(String)
    lease_token = Column(String)
    lease_expires_at = Column(Float, nullable=False, default=0)
    attempts = Column(Integer, nullable=False, default=0)
    next_run_at = Column(Float, nullable=False, default=0)
    error_json = Column(JSON)
    result_json = Column(JSON, nullable=False, default=dict)


class Delivery(Base):
    __tablename__ = "deliveries"
    id = Column(String, primary_key=True)
    version_id = Column(String, nullable=False)
    asset_id = Column(String, nullable=False)
    identity_json = Column(JSON, nullable=False)
    target_key = Column(String, nullable=False)
    purpose = Column(String, nullable=False)
    state = Column(String, nullable=False)
    file_key = Column(String)
    message_id = Column(String)
    attempts = Column(Integer, nullable=False, default=0)
    lease_owner = Column(String)
    lease_token = Column(String)
    lease_expires_at = Column(Float, nullable=False, default=0)
    error_json = Column(JSON)
    __table_args__ = (UniqueConstraint("version_id", "target_key", "purpose"),)


class EventReceipt(Base):
    __tablename__ = "event_receipts"
    tenant_id = Column(String, primary_key=True)
    event_id = Column(String, primary_key=True)
    job_id = Column(String, nullable=False)


class Budget(Base):
    __tablename__ = "budgets"
    authorization_id = Column(String, primary_key=True)
    used = Column(Integer, nullable=False, default=0)


class ConversationSession(Base):
    """One chat's pointer state, keyed by the fixed (tenant, chat, user) triple."""

    __tablename__ = "conversation_sessions"
    tenant_id = Column(String, primary_key=True)
    chat_id = Column(String, primary_key=True)
    user_id = Column(String, primary_key=True)
    active_project_id = Column(String)
    pending_draft_id = Column(String)
    updated_at = Column(Float, nullable=False)


class PlanDraft(Base):
    """A persisted LLM proposal.

    state: pending_confirmation | confirmed | superseded | cancelled | stale.
    """

    __tablename__ = "plan_drafts"
    id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False)
    chat_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    kind = Column(String, nullable=False)  # "story" (new project) or "revision" (patch)
    project_id = Column(String)  # revision drafts only
    base_version_id = Column(String)  # revision drafts only; the CAS head at proposal time
    request_text = Column(String, nullable=False)
    plan_json = Column(JSON, nullable=False)
    state = Column(String, nullable=False, index=True)
    result_json = Column(JSON)  # project/version/job ids once confirmed
    created_at = Column(Float, nullable=False)
    updated_at = Column(Float, nullable=False)


class ProjectCast(Base):
    """Character anchors of a project, so later revisions inject the same visuals/voices."""

    __tablename__ = "project_casts"
    project_id = Column(String, primary_key=True)
    characters_json = Column(JSON, nullable=False)


class ConversationEvent(Base):
    """Processed chat event and its response, so a replayed event never re-asks the LLM."""

    __tablename__ = "conversation_events"
    tenant_id = Column(String, primary_key=True)
    event_id = Column(String, primary_key=True)
    chat_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    response_json = Column(JSON, nullable=False)


DRAFT_PENDING = "pending_confirmation"
DRAFT_CONFIRMED = "confirmed"
DRAFT_SUPERSEDED = "superseded"
DRAFT_CANCELLED = "cancelled"
DRAFT_STALE = "stale"
