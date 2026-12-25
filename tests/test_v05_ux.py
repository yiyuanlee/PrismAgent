from __future__ import annotations

import asyncio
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


async def test_multi_workspace_switching_and_session_crud(tmp_path: Path) -> None:
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    repo_a.mkdir()
    repo_b.mkdir()
    (repo_a / "a.py").write_text("A = 1\n")
    (repo_b / "b.py").write_text("B = 2\n")

    settings = Settings(
        llm_provider="mock",
        workspace_root=repo_a,
        db_path=tmp_path / "v05.db",
        artifacts_dir=tmp_path / "artifacts",
    )
    api = create_app(settings)
    await api.state.store.init()

    transport = ASGITransport(app=api)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create a thread in repo_a, rename it, verify workspace filter
        c_a = await client.post("/api/sessions", json={"title": "Initial A"})
        assert c_a.status_code == 200
        sid_a = c_a.json()["session_id"]

        renamed = await client.patch(f"/api/sessions/{sid_a}", json={"title": "Renamed A"})
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "Renamed A"

        # 2. Browse parent directory and switch to repo_b
        br = await client.get("/api/workspaces/browse", params={"path": str(tmp_path)})
        assert br.status_code == 200
        dir_names = [d["name"] for d in br.json()["directories"]]
        assert "repo_a" in dir_names and "repo_b" in dir_names

        sw = await client.post("/api/workspaces/switch", json={"path": str(repo_b)})
        assert sw.status_code == 200
        assert sw.json()["workspace_name"] == "repo_b"

        ws_list = (await client.get("/api/workspaces")).json()
        assert ws_list["active_name"] == "repo_b"
        assert len(ws_list["workspaces"]) >= 2

        # Files now reflect repo_b
        files_b = (await client.get("/api/workspace/files")).json()
        assert any(e["path"] == "b.py" for e in files_b["entries"])
        assert not any(e["path"] == "a.py" for e in files_b["entries"])

        # Sessions filtered by repo_b should not include repo_a's thread
        sess_b = (
            await client.get("/api/sessions", params={"workspace_root": str(repo_b)})
        ).json()["sessions"]
        assert all(s["session_id"] != sid_a for s in sess_b)

        # 3. Delete session cleanly
        del_resp = await client.delete(f"/api/sessions/{sid_a}")
        assert del_resp.status_code == 200
        assert (await client.get(f"/api/sessions/{sid_a}")).status_code == 404


async def test_ai_commit_message_generation_from_diff(tmp_path: Path) -> None:
    await _git(["init", "-b", "main"], tmp_path)
    await _git(["config", "user.email", "test@prism.dev"], tmp_path)
    await _git(["config", "user.name", "Prism Test"], tmp_path)
    target = tmp_path / "calc.py"
    target.write_text("def add(x, y):\n    return x - y\n")
    await _git(["add", "calc.py"], tmp_path)
    await _git(["commit", "-m", "init"], tmp_path)

    settings = Settings(
        llm_provider="mock",
        workspace_root=tmp_path,
        db_path=tmp_path / "data" / "cm.db",
        artifacts_dir=tmp_path / "data" / "artifacts",
    )
    api = create_app(settings)
    await api.state.store.init()

    transport = ASGITransport(app=api)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        c = await client.post("/api/sessions", json={"title": "Fix Add", "isolated_worktree": True})
        assert c.status_code == 200
        sid = c.json()["session_id"]
        wt_path = Path(c.json()["worktree_path"])

        # Modify file inside worktree
        (wt_path / "calc.py").write_text("def add(x, y):\n    return x + y\n")

        gen = await client.post(f"/api/sessions/{sid}/commit-message")
        assert gen.status_code == 200
        assert gen.json()["message"] == "feat(workspace): refine module logic and tests"

        # Cleanup worktree
        await client.delete(f"/api/sessions/{sid}")
