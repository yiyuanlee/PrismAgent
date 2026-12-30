from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from prismagent.api.server import create_app
from prismagent.config import Settings
from prismagent.schemas import ApprovalRule
from prismagent.security.policy import PolicyEngine


@pytest.mark.asyncio
async def test_v07_interactive_terminal_rules_and_editable_plan(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    sub = repo / "src"
    sub.mkdir()
    (sub / "hello.txt").write_text("prism-v07\n", encoding="utf-8")

    settings = Settings(
        llm_provider="mock",
        workspace_root=repo,
        db_path=tmp_path / "state.db",
        artifacts_dir=tmp_path / "artifacts",
        approval_mode="suggest",
        sandbox_backend="noop",
    )
    app = create_app(settings)
    await app.state.store.init()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Interactive Terminal: cd + command + path jail check
        cd_resp = await client.post("/api/terminal/exec", json={"command": "cd src", "cwd": "."})
        assert cd_resp.status_code == 200
        assert cd_resp.json()["cwd"] == "src"

        cat_resp = await client.post(
            "/api/terminal/exec", json={"command": "cat hello.txt", "cwd": "src"}
        )
        assert cat_resp.status_code == 200
        assert cat_resp.json()["exit_code"] == 0
        assert "prism-v07" in cat_resp.json()["stdout"]

        # Escape outside workspace must be blocked with 403
        esc_resp = await client.post(
            "/api/terminal/exec", json={"command": "cd ../..", "cwd": "src"}
        )
        assert esc_resp.status_code == 403

        # 2. Persistent Security Rules CRUD + PolicyEngine enforcement
        allow_rule = (
            await client.post(
                "/api/security/rules",
                json={"pattern": "pytest *", "effect": "allow", "scope": "workspace"},
            )
        ).json()
        deny_rule = (
            await client.post(
                "/api/security/rules",
                json={"pattern": "git push *", "effect": "deny", "scope": "global"},
            )
        ).json()

        listed = (await client.get("/api/security/rules")).json()["rules"]
        assert len(listed) == 2

        policy = PolicyEngine(workspace_root=repo, sandbox_enabled=True)
        rules = [ApprovalRule.model_validate(r) for r in listed]

        # Allow rule auto-approves pytest even under suggest mode
        d_allow = policy.evaluate(
            tool_name="run_command",
            risk_level="exec",
            arguments={"command": "pytest tests/test_a.py"},
            approval_mode="suggest",
            session_allowlist=[],
            persistent_rules=rules,
        )
        assert d_allow.action == "allow"

        # Deny rule blocks git push even under full-auto mode
        d_deny = policy.evaluate(
            tool_name="run_command",
            risk_level="exec",
            arguments={"command": "git push origin main"},
            approval_mode="full-auto",
            session_allowlist=[],
            persistent_rules=rules,
        )
        assert d_deny.action == "deny"

        # Delete rules cleanly
        assert (await client.delete(f"/api/security/rules/{allow_rule['rule_id']}")).status_code == 200
        assert (await client.delete(f"/api/security/rules/{deny_rule['rule_id']}")).status_code == 200
        assert (await client.get("/api/security/rules")).json()["rules"] == []

        # 3. Editable Plan Checklist API
        sess = (await client.post("/api/sessions", json={"title": "Plan Edit Test", "mode": "plan"})).json()
        sid = sess["session_id"]

        put_plan = await client.put(
            f"/api/sessions/{sid}/plan",
            json={
                "steps": [
                    {"title": "Audit database schema", "status": "done"},
                    {"title": "Add API endpoint", "status": "pending"},
                    {"title": "Skip legacy migration", "status": "skipped"},
                ]
            },
        )
        assert put_plan.status_code == 200
        saved_steps = put_plan.json()["plan_steps"]
        assert len(saved_steps) == 3
        assert saved_steps[0]["status"] == "done"
        assert saved_steps[2]["status"] == "skipped"
