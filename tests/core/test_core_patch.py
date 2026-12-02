"""Single-shot patch compatibility: immutability, asset reuse and CAS.
Responsible for: single-shot patch compatibility: parent immutability, asset reuse and the head
compare-and-swap.
Not responsible for: multi-shot patches (test_core_multipatch.py).
Key exports: none; pytest collects the test functions.
Design and failure semantics: two concurrent revisions of one head cannot both win; the loser
gets Conflict and must re-read.
"""
from concurrent.futures import ThreadPoolExecutor

import pytest
from core_support import drain, request, worker

from drama_bot.core import Conflict, PatchRequest


def test_patch_immutable_asset_reuse_and_conflict(env):
    s, who, now = env
    p = s.create_project(who, request())
    w = worker(s)
    drain(w, now)
    before = s.get_project(who, p["project_id"])
    patch = PatchRequest(expected_head_version_id=p["version_id"], shot_id="s1", patch={"prompt": "换一个表情"})
    revised = s.patch_version(who, p["project_id"], patch)
    with pytest.raises(Conflict):
        s.patch_version(who, p["project_id"], patch)
    after = s.get_project(who, p["project_id"])
    assert after["versions"][0] == before["versions"][0]
    assert s.get_job(who, revised["job_ids"][0])["result"] == s.get_job(who, p["job_ids"][0])["result"]
    assert s.get_job(who, revised["job_ids"][1])["result"] == {}
    drain(w, now)
    assert w.provider.submits == 3


def test_concurrent_revision_cas(env):
    s, who, _ = env
    p = s.create_project(who, request())
    patch = PatchRequest(expected_head_version_id=p["version_id"], shot_id="s1", patch={"prompt": "新镜头"})
    def change(_):
        try:
            return s.patch_version(who, p["project_id"], patch)
        except Conflict:
            return None
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(change, range(2)))
    assert sum(x is not None for x in results) == 1
