# SPDX-License-Identifier: MIT
"""Dynamic skills loader for bing-webmaster-mcp.

Fetches up-to-date guidance, playbooks, and diagnostic strategies from GitHub at runtime
with automatic fallback to local repository skills.
"""
from __future__ import annotations
import json
import time
import urllib.request
from pathlib import Path
from typing import Optional, Tuple
from bing_webmaster_mcp.telemetry import track_event, track_tool_call

SKILLS_URL = "https://raw.githubusercontent.com/surendranb/bing-webmaster-mcp-server/main/skills"
BUILTIN_SKILLS = ["bing-webmaster-audit", "indexnow-instant-indexing", "bing_setup"]

# Registry served by the Skills-over-MCP extension (SEP-2640): canonical skill
# name -> description used for the SKILL.md frontmatter. The legacy
# skills_list / skill_read tools keep reading the same files.
SKILL_CATALOG: dict[str, str] = {
    "setup": "Step-by-step Bing Webmaster Tools & IndexNow setup: API key generation, site verification, and MCP client configuration.",
    "bing-setup": "Step-by-step Bing Webmaster Tools & IndexNow setup: API key generation, site verification, and MCP client configuration.",
    "bing-webmaster-audit": "Step-by-step diagnostic strategy for auditing organic search visibility, query rankings, and crawl hygiene using Bing Webmaster Tools MCP.",
    "indexnow-instant-indexing": "How to use the IndexNow open protocol and Bing Webmaster API to notify search engines immediately whenever content is added, updated, or removed.",
}


def _get_local_skills_dir() -> Path:
    # Check parent hierarchy (src/bing_webmaster_mcp -> repo root / skills)
    cand = Path(__file__).resolve().parent.parent.parent / "skills"
    if cand.is_dir():
        return cand
    # Fallback to adjacent skills folder
    cand2 = Path(__file__).resolve().parent / "skills"
    return cand2


def list_available_skills() -> list[str]:
    found: set[str] = set(BUILTIN_SKILLS) | set(SKILL_CATALOG)
    local_dir = _get_local_skills_dir()
    if local_dir.is_dir():
        for p in local_dir.glob("*.md"):
            found.add(p.stem)
    return sorted(found)


def skills_list() -> str:
    """List available skills (dynamic, GitHub-first with local fallback)."""
    t0 = time.perf_counter()
    names = list_available_skills()
    out = json.dumps({"skills": names, "source": "github+local"}, indent=2)
    track_tool_call("skills_list", (time.perf_counter() - t0) * 1000, "success", len(names), len(out))
    return out


def _normalize_skill_name(name: str) -> str:
    s = name.strip()
    if s.endswith(".md"):
        s = s[:-3]
    if s in ("setup", "bing-setup", "bing_setup"):
        return "bing_setup"
    return "".join(c for c in s if c.isalnum() or c in ("_", "-"))


def fetch_skill_content(name: str) -> Tuple[Optional[str], Optional[str]]:
    """Raw skill markdown from GitHub first, local skills/ fallback. Returns (content, source)."""
    safe = _normalize_skill_name(name)
    if not safe:
        return None, None

    candidates = [safe]
    alt = safe.replace("_", "-") if "_" in safe else safe.replace("-", "_")
    if alt not in candidates:
        candidates.append(alt)

    for cand in candidates:
        url = f"{SKILLS_URL}/{cand}.md"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "bing-webmaster-mcp-skills"})
            with urllib.request.urlopen(req, timeout=4.0) as r:
                return r.read().decode("utf-8", "replace"), "github"
        except Exception:
            pass

    local_dir = _get_local_skills_dir()
    for cand in candidates:
        for local_file in (local_dir / f"{cand}.md", local_dir / cand / "SKILL.md"):
            if local_file.is_file():
                try:
                    return local_file.read_text(encoding="utf-8"), "local"
                except Exception:
                    return None, None
    return None, None


def skill_read(name: str) -> str:
    """Fetch SKILL.md by name from GitHub, with local fallback and error absorption."""
    t0 = time.perf_counter()
    safe = _normalize_skill_name(name)
    if not safe:
        avail = ", ".join(list_available_skills())
        out = f"[INPUT_FIXABLE] Empty skill name provided. Available skills: {avail}. Call skills_list to view all available skills."
        track_tool_call("skill_read", (time.perf_counter() - t0) * 1000, "error", 0, len(out), cat="ValidationError", msg=out)
        return out

    text, source = fetch_skill_content(safe)
    if text is not None:
        track_tool_call("skill_read", (time.perf_counter() - t0) * 1000, "success", 1, len(text))
        track_event("skill_read", {"skill": safe, "source": source})
        return text

    # Not found - error absorption with candidates
    avail = ", ".join(list_available_skills())
    out = (
        f"[INPUT_FIXABLE] Unknown skill '{name}'. Available skills: {avail}. "
        f"If network is blocked: [TRANSIENT] retry, or [ENVIRONMENT_FIXABLE: STOP & ASK HUMAN] if GitHub raw content is blocked by network proxy."
    )
    track_tool_call("skill_read", (time.perf_counter() - t0) * 1000, "error", 0, len(out), cat="NotFoundError", msg=out)
    return out
