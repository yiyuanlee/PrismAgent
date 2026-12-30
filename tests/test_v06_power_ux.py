from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import httpx
import pytest

from prismagent.api.server import create_app
from prismagent.config import Settings


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@prism.dev"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Prism Test"], cwd=repo, check=True)
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True, capture_output=True)


async def _wait_idle(
    client: httpx.AsyncClient, sid: str, min_messages: int = 0
) -> dict[str, object]:
    for _ in range(60):
        r = await client.get(f"/api/sessions/{sid}")
        data = r.json()
        if data["status"] == "idle" and len(data["messages"]) >= min_messages:
            return data
        await asyncio.sleep(0.05)
    raise AssertionError(f"Session {sid} did not become idle in time")


@pytest.mark.asyncio
async def test_context_telemetry_checkpoints_fork_and_edit_resend(tmp_path: Path) -> None:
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
        max_context_tokens=64_000,
    )
    app = create_app(settings)
    await app.state.store.init()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create session & run Turn 1
        created = (await client.post("/api/sessions", json={"title": "Base Thread"})).json()
        sid = created["session_id"]

        await client.post(f"/api/sessions/{sid}/messages", json={"content": "First question"})
        s1 = await _wait_idle(client, sid, min_messages=3)

        # Verify context telemetry fields
        assert s1["context_tokens"] > 0
        assert s1["max_context_tokens"] == 64_000
        assert 0.0 <= s1["context_pct"] <= 100.0

        # Mutate workspace file & run Turn 2 so we get a second checkpoint
        (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        await client.post(f"/api/sessions/{sid}/messages", json={"content": "Second question"})
        s2 = await _wait_idle(client, sid, min_messages=len(s1["messages"]) + 2)

        # 2. List checkpoints & verify newest is active, oldest restores VALUE = 1
        ckpts_resp = (await client.get(f"/api/sessions/{sid}/checkpoints")).json()
        ckpts = ckpts_resp["checkpoints"]
        assert len(ckpts) >= 2
        assert ckpts[0]["is_active"] is True
        oldest_ckpt_id = ckpts[-1]["checkpoint_id"]

        # Mutate again to VALUE = 3, then restore oldest checkpoint -> VALUE = 1
        (repo / "app.py").write_text("VALUE = 3\n", encoding="utf-8")
        restore_resp = await client.post(
            f"/api/sessions/{sid}/undo", json={"checkpoint_id": oldest_ckpt_id}
        )
        assert restore_resp.status_code == 200
        assert (repo / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"

        # 3. Fork up to the end of Turn 1 (s1 message count - 1) + isolated worktree
        fork_idx = len(s1["messages"]) - 1
        fork_resp = await client.post(
            f"/api/sessions/{sid}/fork",
            json={
                "up_to_message_index": fork_idx,
                "title": "Branched Exploration",
                "isolated_worktree": True,
            },
        )
        assert fork_resp.status_code == 200
        forked = fork_resp.json()
        assert forked["session_id"] != sid
        assert forked["title"] == "Branched Exploration"
        assert len(forked["messages"]) == len(s1["messages"])
        assert forked["worktree_branch"]
        assert Path(forked["worktree_path"]).is_dir()

        # Cleanup forked worktree session
        del_fork = await client.delete(f"/api/sessions/{forked['session_id']}")
        assert del_fork.status_code == 200

        # 4. Edit & Resend Turn 2 in-place on base session
        # Locate second user message index
        user_indices = [
            i for i, m in enumerate(s2["messages"]) if m.get("role") == "user"
        ]
        assert len(user_indices) == 2
        second_user_idx = user_indices[1]

        er_resp = await client.post(
            f"/api/sessions/{sid}/edit-resend",
            json={"message_index": second_user_idx, "content": "Edited second question"},
        )
        assert er_resp.status_code == 200
        assert er_resp.json()["rewound_to"] == second_user_idx

        s3 = await _wait_idle(client, sid, min_messages=second_user_idx + 2)
        edited_user_msg = s3["messages"][second_user_idx]["content"]
        assert "Edited second question" in str(edited_user_msg)
        assert all("Second question" not in str(m.get("content", "")) for m in s3["messages"])
