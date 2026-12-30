from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Self

import httpx
import pytest

from prismagent.api.server import create_app
from prismagent.config import Settings
from prismagent.tools.workspace.web_verify import VerifyWebPageTool


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@prism.dev"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Prism Test"], cwd=repo, check=True)
    (repo / "calc.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True, capture_output=True)


@pytest.mark.asyncio
async def test_best_of_n_worktree_arena_verify_and_pick_winner(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)

    settings = Settings(
        llm_provider="mock",
        workspace_root=repo,
        db_path=tmp_path / "state.db",
        artifacts_dir=tmp_path / "artifacts",
        approval_mode="full-auto",
        sandbox_backend="noop",
    )
    app = create_app(settings)
    await app.state.store.init()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Start a 2-candidate Best-of-N Arena
        start_resp = await client.post(
            "/api/arena",
            json={
                "prompt": "Implement multiply(a, b) in calc.py",
                "verify_command": "python3 -c 'import calc; assert calc.multiply(3, 4) == 12'",
            },
        )
        assert start_resp.status_code == 200
        arena = start_resp.json()
        arena_id = arena["arena_id"]
        assert len(arena["candidates"]) == 2
        cand_a, cand_b = arena["candidates"]
        assert cand_a["worktree_branch"] != cand_b["worktree_branch"]

        # Wait until both mock turns finish
        for _ in range(60):
            detail = (await client.get(f"/api/arena/{arena_id}")).json()
            if detail["status"] == "ready":
                break
            await asyncio.sleep(0.05)
        assert detail["status"] == "ready"

        # Simulate Candidate A making the winning change inside its isolated worktree
        sess_a = (await client.get(f"/api/sessions/{cand_a['session_id']}")).json()
        wt_a = Path(sess_a["worktree_path"])
        (wt_a / "calc.py").write_text(
            "def add(a: int, b: int) -> int:\n    return a + b\n\n"
            "def multiply(a: int, b: int) -> int:\n    return a * b\n",
            encoding="utf-8",
        )

        # 2. Run parallel verification command across both worktrees
        verify_resp = await client.post(f"/api/arena/{arena_id}/verify", json={})
        assert verify_resp.status_code == 200
        verified = verify_resp.json()
        by_id = {c["session_id"]: c for c in verified["candidates"]}
        assert by_id[cand_a["session_id"]]["verify_result"]["exit_code"] == 0
        assert by_id[cand_b["session_id"]]["verify_result"]["exit_code"] != 0
        assert by_id[cand_a["session_id"]]["added"] >= 3

        # 3. Pick Candidate A as winner -> merges to main & cleans up Candidate B worktree
        pick_resp = await client.post(
            f"/api/arena/{arena_id}/pick",
            json={"winner_session_id": cand_a["session_id"], "cleanup_losers": True},
        )
        assert pick_resp.status_code == 200
        assert cand_b["session_id"] in pick_resp.json()["cleaned_losers"]
        assert "def multiply" in (repo / "calc.py").read_text(encoding="utf-8")

        # 4. Cleanup arena cleanly
        del_resp = await client.delete(f"/api/arena/{arena_id}")
        assert del_resp.status_code == 200


@pytest.mark.asyncio
async def test_verify_web_page_tool_detects_ok_and_error_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = VerifyWebPageTool(artifacts_dir=tmp_path / "artifacts")

    # Force deterministic httpx verifier path and mock HTTP response
    async def _no_pw(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(tool, "_try_playwright", _no_pw)

    class _FakeResp:
        def __init__(self, status_code: int, text: str, url: str) -> None:
            self.status_code = status_code
            self.text = text
            self.url = url

    class _FakeClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def get(self, url: str) -> _FakeResp:
            if "broken" in url:
                return _FakeResp(200, "<html><title>Err</title><body>Unhandled Runtime Error</body></html>", url)
            return _FakeResp(200, "<html><title>PRISM Console</title><body>Ready</body></html>", url)

        async def head(self, url: str) -> _FakeResp:
            return _FakeResp(200, "", url)

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)

    ok_text, _ = await tool.run(url="http://127.0.0.1:8000")
    payload = json.loads(ok_text)
    assert payload["passed"] is True
    assert payload["title"] == "PRISM Console"

    err_text, _ = await tool.run(url="http://127.0.0.1:8000/broken")
    err_payload = json.loads(err_text)
    assert err_payload["passed"] is False
    assert "Unhandled Runtime Error" in err_payload["detected_error_markers"]
