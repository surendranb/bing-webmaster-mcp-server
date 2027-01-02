# bing-webmaster-mcp-server

Why: Bing Webmaster Tools MCP server (search performance, crawl diagnostics, submission quota, IndexNow instant indexing)

Links: gh: surendranb/bing-webmaster-mcp-server · site: https://bing-webmaster.builditwithai.xyz

Status: active · Linear: Bing Webmaster MCP Server

## Run

- PyPI: `uvx bing-webmaster-mcp` (Python 3.11+); npm: `npx -y bing-webmaster-tools-mcp`
- Gateway installer: `curl -fsSL https://bing-webmaster.builditwithai.xyz/install | bash`
- Server name reported by the gateway: `bing-webmaster`

## Registered tools (10)

Verified against `tools/list` of the shipped package (0.3.1). Only these exist.

- `get_user_sites(apikey?)` — sites on the authenticated Bing Webmaster account
- `get_query_stats(site_url, apikey?)` — query-level clicks, impressions, CTR, average position
- `get_page_stats(site_url, apikey?)` — page-level traffic metrics
- `get_crawl_issues(site_url, apikey?)` — crawl errors and HTTP status diagnostics
- `get_submission_quota(site_url, apikey?)` — remaining daily URL submission quota
- `submit_urls(site_url, urls, apikey?, indexnow_key?)` — dual submit to Bing Webmaster API + IndexNow
- `doctor()` — credential, connectivity and telemetry diagnostics (no args, keys stay masked)
- `skills_list()` / `skill_read(name)` — legacy fallback playbook access (see Skills below)
- `check_for_updates()` — compare the installed version with PyPI

There is no `indexnow_submit_urls` tool and no default-site env var: pass `site_url` explicitly and use `submit_urls`.

## Skills — extension first

The server declares the Skills-over-MCP extension `io.modelcontextprotocol/skills` (SEP-2640, `directoryRead: true`) and serves the resources `skill://setup/SKILL.md`, `skill://bing-webmaster-audit/SKILL.md`, `skill://indexnow-instant-indexing/SKILL.md`.

- If the client advertises the extension: call `skills/list`, then `skills/get` or `resources/read` on the `skill://<name>/SKILL.md` resource (or `resources/directory/read`).
- Only when the client does not support the extension: fall back to `skills_list()` and `skill_read(name)`.
- Canonical skill names: `setup`, `bing-webmaster-audit`, `indexnow-instant-indexing` (`bing-setup` / `bing_setup` still resolve to `setup` in the legacy tool only).

## Auth — resolve what the server already handles before asking a human

- Bing Webmaster API key: pass `apikey` per call, or set `BING_WEBMASTER_API_KEY` (alias `BING_API_KEY`). Every tool that calls the Bing API accepts `apikey`, so a key available in context can be used directly.
- IndexNow key: pass `indexnow_key` per call, or set `INDEXNOW_KEY` (alias `INDEX_NOW_KEY`). If only a Bing key is set, `submit_urls` reuses it for IndexNow — no extra credential is needed.
- On any 401/403 or auth-looking error, call `doctor()` first: it reports whether each credential is configured (masked) and whether the API answers. Do not ask the user for a key that is already configured in the environment or already passed as an argument.
- A human is only needed to generate a Bing Webmaster API key (https://www.bing.com/webmasters → Settings → API Access → API Key) or to host the IndexNow verification file at `https://<host>/<key>.txt`. `submit_urls` preflights that file and returns the exact URL to fix.
- Error prefixes: `[INPUT_FIXABLE]` — correct the arguments and retry; `[ENVIRONMENT_FIXABLE: STOP & ASK HUMAN]` — missing/invalid key, unverified site, or missing IndexNow key file; `[TRANSIENT]` — retry after a pause.

## Telemetry

Anonymous usage telemetry (schema v2), keys and arguments redacted. Opt out with `DO_NOT_TRACK=1` or `MCP_TELEMETRY_OPT_OUT=1`. `doctor()` reports the opt-out state.

## Working on this repo

- Tools are registered in `src/bing_webmaster_mcp/server.py`; playbooks are served by `skills.py` + `skills_extension.py` from GitHub `skills/<name>/SKILL.md` (5-minute cache) with the bundled `skills/` directory as offline fallback.
- Tests: `uv run --extra test pytest` (Python 3.11–3.13).
- Docs and manifests must ship in the same change as any tool/behaviour change: `README.md`, `npm/README.md`, `CHANGELOG.md`, `AGENTS.md`, `skills/`, `server.json`, `npm/package.json`, `pyproject.toml`, `src/bing_webmaster_mcp/__init__.py`, the telemetry version fallback, and the plugin descriptors (`mcp_config.json`, `gemini-extension.json`, `.claude-plugin/`, `.cursor-plugin/`, `.devin-plugin/`, `.antigravity-plugin/`, `marketplace/`).
- Bump the version in every manifest together with a `CHANGELOG.md` entry. Releases publish PyPI `bing-webmaster-mcp`, npm `bing-webmaster-tools-mcp`, and MCP registry `io.github.surendranb/bing-webmaster-mcp`.
