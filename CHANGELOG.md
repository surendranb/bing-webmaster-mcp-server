# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.1] - 2026-12-27

Skills-over-MCP extension fixes.

### Fixed

- **Cached skills catalog**: `skills/list` and `skills/get` serve a catalog cached for 5 minutes (`CACHE_TTL_SECONDS`) instead of rebuilding it on every request, so repeated extension calls stay instant.
- **Parallel GitHub fetches**: catalog assembly fetches every playbook concurrently (bounded to 8 workers) instead of one at a time, cutting cold-start latency.
- **Canonical SKILL.md loader**: skills are resolved from GitHub's canonical `skills/<name>/SKILL.md` layout, with the bundled `skills/` directory as the offline fallback. Fetched skill content is cached with the same 5-minute TTL. The legacy flat `skills/<name>.md` layout was removed.
- **Canonical skill names**: `setup` is now the canonical name; the duplicate `bing-setup` registry entry is gone, and `bing-setup` / `bing_setup` / `setup.md` still resolve to `setup`.
- **Extension-first instructions**: server instructions now direct clients that advertise `io.modelcontextprotocol/skills` to call `skills/list` and read `skill://<name>/SKILL.md` (or `skills/get`) first, falling back to the `skills_list()` / `skill_read(name)` tools only when the client does not support the extension.
