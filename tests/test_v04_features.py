from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from httpx import ASGITransport, AsyncClient

from prismagent.api.server import create_app
from prismagent.config import Settings


async def _git(args: list[str], cwd: Path) -> None:
    proc = await asyncio.create_subprocess_exec(
        "git",
        *args,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await proc.communicate()
    assert proc.returncode == 0


async def test_git_worktree_parallel_isolation_merge_and_cleanup(tmp_path: Path) -> None:
    await _git(["init", "-b", "main"], tmp_path)
    await _git(["config", "user.email", "test@prism.dev"], tmp_path)
    await _git(["config", "user.name", "Prism Test"], tmp_path)
    (tmp_path / "base.py").write_text("VALUE = 1\n")
    await _git(["add", "base.py"], tmp_path)
    await _git(["commit", "-m", "initial commit"], tmp_path)

    settings = Settings(
        llm_provider="mock",
        workspace_root=tmp_path,
        db_path=tmp_path / "data" / "wt.db",
        artifacts_dir=tmp_path / "data" / "artifacts",
    )
    api = create_app(settings)
    await api.state.store.init()

    transport = ASGITransport(app=api)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/api/sessions",
            json={"title": "Parallel Feature", "mode": "code", "isolated_worktree": True},
        )
        assert created.status_code == 200
        body = created.json()
        sid = body["session_id"]
        wt_path = Path(body["worktree_path"])
        assert wt_path.exists()
        assert body["worktree_branch"].startswith("prism/")

        # Mutate ONLY inside isolated worktree; main repo stays untouched
        (wt_path / "feature.py").write_text("FEATURE_OK = True\n")
        assert not (tmp_path / "feature.py").exists()

        # Merge isolated worktree cleanly back into main
        merged = await client.post(
            f"/api/sessions/{sid}/worktree/merge",
            json={"commit_message": "feat: add isolated feature"},
        )
        assert merged.status_code == 200
        assert merged.json()["merged"] == "true"
        assert (tmp_path / "feature.py").exists()
        assert "FEATURE_OK = True" in (tmp_path / "feature.py").read_text()

        # Discard/remove worktree cleanly
        deleted = await client.delete(f"/api/sessions/{sid}/worktree")
        assert deleted.status_code == 200
        assert not wt_path.exists()


async def test_research_apply_to_workspace_bridge(tmp_path: Path) -> None:
    settings = Settings(
        llm_provider="mock",
        workspace_root=tmp_path,
        db_path=tmp_path / "bridge.db",
        artifacts_dir=tmp_path / "artifacts",
    )
    api = create_app(settings)
    await api.state.store.init()

    transport = ASGITransport(app=api)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Run a mock Deep Research session to completion
        start = await client.post(
            "/api/research", json={"topic": "Sandboxing Architecture", "require_approval": False}
        )
        assert start.status_code == 200
        res_id = start.json()["session_id"]

        for _ in range(40):
            st = (await client.get(f"/api/research/{res_id}")).json()
            if st["status"] == "completed":
                break
            await asyncio.sleep(0.05)

        # Bridge completed research report into a new grounded Workspace Agent session
        bridged = await client.post(
            f"/api/research/{res_id}/apply-to-workspace",
            json={"mode": "plan", "instruction": "Apply recommendations to sandbox.py"},
        )
        assert bridged.status_code == 200
        agent_sid = bridged.json()["session_id"]
        assert bridged.json()["source_research_id"] == res_id
        assert bridged.json()["mode"] == "plan"

        agent_sess = (await client.get(f"/api/sessions/{agent_sid}")).json()
        assert agent_sess["source_research_id"] == res_id
        assert any(
            "<research_handoff" in str(m.get("content", "")) for m in agent_sess["messages"]
        )


async def test_extensions_crud_learn_and_live_mcp_hot_mount(tmp_path: Path) -> None:
    settings = Settings(
        llm_provider="mock",
        workspace_root=tmp_path,
        db_path=tmp_path / "ext.db",
        artifacts_dir=tmp_path / "artifacts",
    )
    api = create_app(settings)
    await api.state.store.init()

    transport = ASGITransport(app=api)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Save & fetch PRISM.md project instructions
        put_instr = await client.put(
            "/api/extensions/instructions",
            json={"content": "# PRISM.md\nAlways run pytest before commit.\n"},
        )
        assert put_instr.status_code == 200

        # 2. Create, list, and delete workspace skill
        sk = await client.post(
            "/api/extensions/skills",
            json={
                "name": "release-flow",
                "description": "Verify release checklist",
                "body": "Run tests and tag version.",
            },
        )
        assert sk.status_code == 200
        assert sk.json()["name"] == "release-flow"

        ext = (await client.get("/api/extensions")).json()
        assert "Always run pytest" in ext["instructions"]["content"]
        assert any(s["name"] == "release-flow" for s in ext["skills"])

        del_sk = await client.delete("/api/extensions/skills/release-flow")
        assert del_sk.status_code == 200

        # 3. /learn distillation from an agent session
        created = await client.post("/api/sessions", json={"title": "Debug Flow"})
        sid = created.json()["session_id"]
        await client.post(f"/api/sessions/{sid}/messages", json={"content": "Inspect files"})
        for _ in range(30):
            s = (await client.get(f"/api/sessions/{sid}")).json()
            if s["status"] == "idle" and len(s["messages"]) >= 3:
                break
            await asyncio.sleep(0.05)

        learned = await client.post(f"/api/sessions/{sid}/learn", json={"target": "skill"})
        assert learned.status_code == 200
        assert learned.json()["name"] == "verify-before-commit"
        assert (tmp_path / ".prism" / "skills" / "verify-before-commit" / "SKILL.md").exists()

        # 4. Live MCP hot-mount without server restart
        try:
            mcp_res = await client.post(
                "/api/extensions/mcp",
                json={
                    "name": "live_prism",
                    "command": sys.executable,
                    "args": ["-m", "prismagent.mcp.server"],
                    "env": {
                        "PRISM_LLM_PROVIDER": "mock",
                        "PRISM_ARTIFACTS_DIR": str(tmp_path / "mcp_art"),
                    },
                },
            )
            assert mcp_res.status_code == 200
            assert "mcp_live_prism__web_search" in mcp_res.json()["mounted_tools"]
        finally:
            await api.state.mcp_manager.close()
            await api.state.runtime.shutdown()
