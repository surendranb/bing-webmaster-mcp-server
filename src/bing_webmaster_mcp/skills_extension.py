# SPDX-License-Identifier: MIT
"""Skills over MCP extension (`io.modelcontextprotocol/skills`, SEP-2640).

Advertises the extension through the MCP SDK's `Skills` provider, serving
`skills/list`, `skills/get`, `resources/directory/read`, and the
`skill://<skill-name>/SKILL.md` resources. Content comes from the single
GitHub-first skill loader in `bing_webmaster_mcp.skills` that the
`skills_list` / `skill_read` tools also use, so skills stay updatable without a
release; those tools remain the fallback for clients that do not implement the
extension.

Catalog assembly fetches skills concurrently and is cached for
`CACHE_TTL_SECONDS` so repeated `skills/list` and `skills/get` calls are instant.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from mcp.extensions.skills.catalog import SkillCatalog
from mcp.extensions.skills.server import Skills

from bing_webmaster_mcp.skills import CACHE_TTL_SECONDS

MAX_FETCH_WORKERS = 8
_FRONTMATTER_RE = re.compile(r"\A---\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)

# id(registry) -> (fetched_at, SkillCatalog)
_catalog_cache: dict[int, tuple[float, SkillCatalog]] = {}
_catalog_lock = threading.Lock()


def clear_catalog_cache() -> None:
    with _catalog_lock:
        _catalog_cache.clear()


def _skill_body(raw: str) -> str:
    """The markdown body with any legacy frontmatter stripped and one trailing newline."""
    body = _FRONTMATTER_RE.sub("", raw, count=1).lstrip("\r\n").rstrip()
    return body + "\n"


def conformant_skill_md(name: str, description: str, raw: str) -> str:
    """A spec-conformant SKILL.md: required name/description frontmatter + the skill body.

    SEP-2640 requires the frontmatter name to match the last segment of the skill's
    URI path, so the extension normalizes the legacy tool payloads (which may start
    with `title:` or with no frontmatter at all) instead of serving them verbatim.
    """
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {json.dumps(description, ensure_ascii=False)}\n"
        "---\n\n"
        f"{_skill_body(raw)}"
    )


def build_catalog(
    registry: Mapping[str, str],
    loader: Callable[[str], tuple[Optional[str], Optional[str]]],
    max_workers: int = MAX_FETCH_WORKERS,
) -> SkillCatalog:
    """One skill per registry entry whose content is currently available.

    Skill fetches run concurrently (bounded by `max_workers`).
    """
    names = list(registry)
    if not names:
        return SkillCatalog({})
    files: dict[str, str] = {}
    workers = max(1, min(max_workers, len(names)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(loader, names))
    for name, (raw, _source) in zip(names, results):
        if raw is not None:
            files[f"{name}/SKILL.md"] = conformant_skill_md(name, registry[name], raw)
    return SkillCatalog(files)


def build_skills_extension(
    registry: Mapping[str, str],
    loader: Callable[[str], tuple[Optional[str], Optional[str]]],
    ttl_seconds: float = CACHE_TTL_SECONDS,
) -> Skills:
    """The Skills extension provider, serving a TTL-cached catalog."""
    key = id(registry)

    async def _get_catalog(_ctx) -> SkillCatalog:
        now = time.monotonic()
        with _catalog_lock:
            cached = _catalog_cache.get(key)
            if cached is not None and now - cached[0] < ttl_seconds:
                return cached[1]
        catalog = build_catalog(registry, loader)
        with _catalog_lock:
            _catalog_cache[key] = (time.monotonic(), catalog)
        return catalog

    return Skills(get_catalog=_get_catalog)
