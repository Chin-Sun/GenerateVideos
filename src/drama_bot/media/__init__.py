"""External effects only; no durable state, no synthetic production fallback.
Responsible for: marking the media package: every external effect (PPAPI, downloads, FFmpeg,
Feishu).
Not responsible for: durable state, job scheduling or business rules (core owns those), and any
import of core or planner.
Key exports: none; import the concrete modules (provider, download, video, feishu, speech).
Design and failure semantics: media never keeps state and never fabricates output, so each
module raises a typed error instead of returning a placeholder.
"""
