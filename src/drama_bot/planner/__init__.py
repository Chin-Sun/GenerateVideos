"""LLM screenwriter planner layer (proposals only, never video generation).
Responsible for: marking the planner layer: the deepseek-v3 screenwriter that turns natural
language into proposals.
Not responsible for: persistence, confirmation, budgets and video generation; core and media own
those.
Key exports: none; import `drama_bot.planner.service` (LLMPlanner, build_planner) or the
submodules directly.
Design and failure semantics: the planner may import only contracts, config and observability.
It never receives a VideoProvider, so an LLM can propose but never spend.
"""
