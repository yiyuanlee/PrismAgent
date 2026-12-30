from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from prismagent.schemas import RiskLevel
from prismagent.tools.base import BaseTool

ERROR_MARKERS = (
    "__next_error__",
    "Unhandled Runtime Error",
    "Application error: a client-side exception",
    "Internal Server Error",
    "Traceback (most recent call last):",
    "ModuleNotFoundError:",
    "SyntaxError:",
)


class VerifyWebPageArgs(BaseModel):
    url: str = Field(..., description="Target HTTP/HTTPS URL (e.g. http://127.0.0.1:8000).")
    wait_ms: int = Field(
        default=1200,
        ge=0,
        le=10_000,
        description="Wait duration in ms after page load (Playwright mode).",
    )
    capture_screenshot: bool = Field(
        default=True,
        description="Capture PNG screenshot to artifacts dir when Playwright is installed.",
    )


class VerifyWebPageTool(BaseTool):
    """
    Self-verification tool for web apps & local dev servers.
    - When Playwright (`playwright.async_api`) is installed: launches headless Chromium,
      checks HTTP status, console/page errors, failed network requests, and saves a PNG screenshot.
    - Fallback (zero extra dependencies): uses httpx + BeautifulSoup to inspect HTTP status,
      title, error overlays/tracebacks, and linked same-origin static assets.
    """

    name = "verify_web_page"
    description = (
        "Inspect a live web page or local dev server URL (e.g. http://127.0.0.1:3000) to verify "
        "HTTP status, page title, console/runtime errors, static assets, and optionally capture "
        "a visual screenshot (when Playwright is installed)."
    )
    risk_level: RiskLevel = "network"
    is_concurrency_safe = True
    args_schema = VerifyWebPageArgs

    def __init__(self, artifacts_dir: Path) -> None:
        self.artifacts_dir = artifacts_dir

    async def run(self, **kwargs: Any) -> tuple[str, str | None]:
        url = str(kwargs.get("url", "")).strip()
        if not url.startswith(("http://", "https://")):
            return "Error: url must start with http:// or https://", None

        wait_ms = max(0, min(int(kwargs.get("wait_ms", 1200)), 10_000))
        want_shot = bool(kwargs.get("capture_screenshot", True))

        pw_result = await self._try_playwright(url, wait_ms=wait_ms, capture_screenshot=want_shot)
        if pw_result is not None:
            return pw_result

        return await self._fallback_httpx(url)

    async def _try_playwright(
        self, url: str, wait_ms: int, capture_screenshot: bool
    ) -> tuple[str, str | None] | None:
        try:
            from playwright.async_api import async_playwright  # type: ignore[import-not-found]
        except ImportError:
            return None

        started = time.perf_counter()
        console_errors: list[str] = []
        page_errors: list[str] = []
        failed_requests: list[str] = []
        screenshot_name: str | None = None

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page(viewport={"width": 1440, "height": 900})
                page.on(
                    "console",
                    lambda msg: console_errors.append(msg.text)
                    if msg.type == "error"
                    else None,
                )
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.on(
                    "response",
                    lambda resp: failed_requests.append(f"{resp.status} {resp.url}")
                    if resp.status >= 400
                    else None,
                )
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=15_000)
                if wait_ms > 0:
                    await page.wait_for_timeout(wait_ms)
                title = await page.title()
                body_text = (await page.inner_text("body"))[:600]
                status_code = resp.status if resp else 0

                if capture_screenshot:
                    self.artifacts_dir.mkdir(parents=True, exist_ok=True)
                    screenshot_name = f"verify_{uuid.uuid4().hex[:8]}.png"
                    shot_path = self.artifacts_dir / screenshot_name
                    await page.screenshot(path=str(shot_path), full_page=False)
                await browser.close()

            report = {
                "engine": "playwright",
                "url": url,
                "status_code": status_code,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 1),
                "title": title,
                "console_errors": console_errors[:20],
                "page_errors": page_errors[:20],
                "failed_requests": failed_requests[:20],
                "screenshot_url": f"/api/artifacts/{screenshot_name}" if screenshot_name else None,
                "text_excerpt": body_text.strip(),
                "passed": status_code < 400 and not console_errors and not page_errors,
            }
            return json.dumps(report, ensure_ascii=False, indent=2), screenshot_name
        except Exception:  # noqa: BLE001
            return None

    async def _fallback_httpx(self, url: str) -> tuple[str, str | None]:
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(url)
                latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
                html = resp.text
                soup = BeautifulSoup(html, "html.parser")
                title = soup.title.string.strip() if soup.title and soup.title.string else ""

                detected_errors = [m for m in ERROR_MARKERS if m in html]

                parsed_root = urlparse(url)
                asset_urls: list[str] = []
                for tag, attr in (("script", "src"), ("link", "href")):
                    for el in soup.find_all(tag):
                        href = el.get(attr)
                        if not isinstance(href, str) or not href.strip():
                            continue
                        full = urljoin(url, href.strip())
                        if urlparse(full).netloc == parsed_root.netloc:
                            asset_urls.append(full)
                        if len(asset_urls) >= 5:
                            break

                broken_assets: list[str] = []
                for asset_url in asset_urls[:5]:
                    try:
                        ar = await client.head(asset_url)
                        if ar.status_code >= 400:
                            broken_assets.append(f"{ar.status_code} {asset_url}")
                    except httpx.HTTPError as exc:
                        broken_assets.append(f"ERR {asset_url}: {exc}")

                text_excerpt = " ".join(soup.get_text(" ", strip=True).split())[:500]
                passed = resp.status_code < 400 and not detected_errors and not broken_assets
                report = {
                    "engine": "httpx_dom_verifier",
                    "url": str(resp.url),
                    "status_code": resp.status_code,
                    "latency_ms": latency_ms,
                    "title": title,
                    "detected_error_markers": detected_errors,
                    "broken_assets": broken_assets,
                    "checked_assets": len(asset_urls),
                    "text_excerpt": text_excerpt,
                    "passed": passed,
                    "tip": "Install optional Playwright (`pip install 'prismagent[browser]' && playwright install chromium`) for headless browser console/screenshot verification.",
                }
                return json.dumps(report, ensure_ascii=False, indent=2), None
        except httpx.HTTPError as exc:
            return f"Error verifying '{url}': {type(exc).__name__}: {exc}", None
