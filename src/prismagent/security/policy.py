from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from prismagent.schemas import ApprovalMode, ApprovalRule, RiskLevel

SENSITIVE_PATTERNS = (
    ".ssh/*",
    ".aws/*",
    ".gnupg/*",
    "*.pem",
    "*.key",
    "*id_rsa*",
    "*id_ed25519*",
)

DANGEROUS_COMMAND_PATTERNS = [
    re.compile(r"\brm\s+-[^\s]*r[^\s]*f|\brm\s+-[^\s]*f[^\s]*r", re.IGNORECASE),
    re.compile(r"\bsudo\b", re.IGNORECASE),
    re.compile(r"\bmkfs\b|\bdd\s+if=", re.IGNORECASE),
    re.compile(r"\bgit\s+push\b[^\n]*(--force|-f)\b", re.IGNORECASE),
    re.compile(r"\bgit\s+reset\s+--hard\b", re.IGNORECASE),
    re.compile(r"(curl|wget)[^\n]*\|\s*(sh|bash|zsh)\b", re.IGNORECASE),
    re.compile(r"\bchmod\s+777\b", re.IGNORECASE),
    re.compile(r":\(\)\s*\{\s*:\|:\s*&\s*\}\s*;", re.IGNORECASE),
]

SAFE_READONLY_COMMAND_PREFIXES = (
    "ls",
    "pwd",
    "cat ",
    "head ",
    "tail ",
    "wc ",
    "which ",
    "echo ",
    "git status",
    "git diff",
    "git log",
    "git branch",
    "pytest",
    "python -m pytest",
    "uv run pytest",
    "ruff check",
    "mypy ",
)


def assert_workspace_path(workspace_root: Path, target: str) -> Path:
    """Resolve target path and verify it stays strictly within workspace_root (symlink-safe)."""
    root = workspace_root.resolve()
    raw_path = Path(target)
    candidate = raw_path.resolve() if raw_path.is_absolute() else (root / raw_path).resolve()

    if not candidate.is_relative_to(root):
        raise PermissionError(
            f"Path escape blocked: '{target}' resolves outside workspace '{root}'."
        )

    rel = candidate.relative_to(root).as_posix()
    for pat in SENSITIVE_PATTERNS:
        if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(candidate.name, pat):
            raise PermissionError(f"Access to sensitive file '{rel}' is restricted by policy.")
    return candidate


def classify_command(command: str) -> Literal["safe_readonly", "normal", "dangerous"]:
    """Classify a shell command into safe_readonly, normal, or dangerous."""
    stripped = command.strip()
    for pattern in DANGEROUS_COMMAND_PATTERNS:
        if pattern.search(stripped):
            return "dangerous"
    # Disallow chaining when marking as safe_readonly
    if not any(tok in stripped for tok in ("&&", "||", ";", "|", ">", "`", "$(")):
        for prefix in SAFE_READONLY_COMMAND_PREFIXES:
            if stripped == prefix.strip() or stripped.startswith(prefix):
                return "safe_readonly"
    return "normal"


@dataclass
class PolicyDecision:
    action: Literal["allow", "ask", "deny"]
    reason: str
    allowlist_key: str = ""


class PolicyEngine:
    """Evaluates whether a tool call should be auto-approved, paused for HITL, or denied."""

    def __init__(self, workspace_root: Path, sandbox_enabled: bool = True) -> None:
        self.workspace_root = workspace_root.resolve()
        self.sandbox_enabled = sandbox_enabled

    @staticmethod
    def build_allowlist_key(tool_name: str, arguments: dict[str, Any]) -> str:
        if tool_name == "run_command":
            cmd = str(arguments.get("command", "")).strip()
            first_token = cmd.split()[0] if cmd.split() else "sh"
            return f"exec:{first_token}"
        return f"tool:{tool_name}"

    @staticmethod
    def suggest_rule_pattern(tool_name: str, arguments: dict[str, Any]) -> str | None:
        if tool_name != "run_command":
            return None
        cmd = str(arguments.get("command", "")).strip()
        if not cmd:
            return None
        parts = cmd.split()
        if len(parts) >= 2 and parts[0] in {"npm", "yarn", "pnpm", "git", "python", "python3", "uv", "cargo", "go", "docker"}:
            return f"{parts[0]} {parts[1]} *"
        return f"{parts[0]} *"

    @staticmethod
    def _matches_rule(command: str, pattern: str) -> bool:
        cmd = command.strip()
        pat = pattern.strip()
        if not cmd or not pat:
            return False
        if fnmatch.fnmatch(cmd, pat):
            return True
        # Treat "pytest *" as also matching bare "pytest"
        return pat.endswith(" *") and cmd == pat[:-2].strip()

    def evaluate(
        self,
        tool_name: str,
        risk_level: RiskLevel,
        arguments: dict[str, Any],
        approval_mode: ApprovalMode,
        session_allowlist: list[str],
        persistent_rules: list[ApprovalRule] | None = None,
    ) -> PolicyDecision:
        allow_key = self.build_allowlist_key(tool_name, arguments)

        # 1. Validate path arguments against Workspace Path Jail
        for path_key in ("path", "cwd"):
            val = arguments.get(path_key)
            if isinstance(val, str) and val.strip():
                try:
                    assert_workspace_path(self.workspace_root, val)
                except PermissionError as exc:
                    return PolicyDecision(action="deny", reason=str(exc), allowlist_key=allow_key)

        # 2. Shell command evaluation with persistent deny/allow rules
        if tool_name == "run_command":
            cmd = str(arguments.get("command", ""))
            rules = persistent_rules or []

            # Explicit persistent DENY rules always win (even under full-auto)
            for rule in rules:
                if rule.effect == "deny" and self._matches_rule(cmd, rule.pattern):
                    return PolicyDecision(
                        action="deny",
                        reason=f"Blocked by persistent deny rule `{rule.pattern}`.",
                        allowlist_key=allow_key,
                    )

            cmd_class = classify_command(cmd)
            if cmd_class == "dangerous":
                return PolicyDecision(
                    action="ask",
                    reason=f"High-risk command detected: `{cmd[:120]}`",
                    allowlist_key=allow_key,
                )

            # Persistent ALLOW rules auto-approve non-dangerous commands
            for rule in rules:
                if rule.effect == "allow" and self._matches_rule(cmd, rule.pattern):
                    return PolicyDecision(
                        action="allow",
                        reason=f"Matched persistent allow rule `{rule.pattern}` ({rule.scope}).",
                        allowlist_key=allow_key,
                    )

            if allow_key in session_allowlist:
                return PolicyDecision(
                    action="allow",
                    reason=f"Matched session allowlist ({allow_key}).",
                    allowlist_key=allow_key,
                )
            if approval_mode == "full-auto":
                if not self.sandbox_enabled:
                    return PolicyDecision(
                        action="ask",
                        reason="full-auto requires sandbox for command execution.",
                        allowlist_key=allow_key,
                    )
                return PolicyDecision(
                    action="allow",
                    reason="Approved by full-auto policy (sandboxed).",
                    allowlist_key=allow_key,
                )
            if approval_mode == "auto-edit" and cmd_class == "safe_readonly":
                return PolicyDecision(
                    action="allow",
                    reason="Safe read-only/test command auto-approved.",
                    allowlist_key=allow_key,
                )
            return PolicyDecision(
                action="ask",
                reason=f"Execute shell command: `{cmd[:120]}`",
                allowlist_key=allow_key,
            )

        # 3. Read tools are always safe inside workspace
        if risk_level == "read":
            return PolicyDecision(
                action="allow",
                reason="Read-only tool inside workspace.",
                allowlist_key=allow_key,
            )

        # 4. Session allowlist check for non-command tools
        if allow_key in session_allowlist:
            return PolicyDecision(
                action="allow",
                reason=f"Matched session allowlist ({allow_key}).",
                allowlist_key=allow_key,
            )

        # 5. Write / Network / Exec policies by approval_mode
        if risk_level == "write":
            if approval_mode in {"auto-edit", "full-auto"}:
                return PolicyDecision(
                    action="allow",
                    reason=f"Workspace write auto-approved under '{approval_mode}' mode.",
                    allowlist_key=allow_key,
                )
            return PolicyDecision(
                action="ask",
                reason=f"Modify workspace file via `{tool_name}`.",
                allowlist_key=allow_key,
            )

        if risk_level == "network":
            if approval_mode == "full-auto":
                return PolicyDecision(
                    action="allow",
                    reason="Network tool auto-approved under full-auto.",
                    allowlist_key=allow_key,
                )
            # Built-in web search/fetch/verify are low-risk read-only network lookups
            if tool_name in {"web_search", "fetch_webpage", "deep_research", "verify_web_page"}:
                return PolicyDecision(
                    action="allow",
                    reason="Read-only web research tool allowed.",
                    allowlist_key=allow_key,
                )
            return PolicyDecision(
                action="ask",
                reason=f"External network/MCP tool `{tool_name}` requires approval.",
                allowlist_key=allow_key,
            )

        # Default fallback for exec
        if approval_mode == "full-auto" and self.sandbox_enabled:
            return PolicyDecision(
                action="allow",
                reason="Exec tool allowed under sandboxed full-auto.",
                allowlist_key=allow_key,
            )
        return PolicyDecision(
            action="ask",
            reason=f"Tool `{tool_name}` ({risk_level}) requires approval.",
            allowlist_key=allow_key,
        )
