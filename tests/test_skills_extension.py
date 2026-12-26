# SPDX-License-Identifier: MIT
"""Skills-over-MCP extension (io.modelcontextprotocol/skills, SEP-2640).

Real in-process client<->server, no mocks at the protocol boundary: the SDK's
SkillsClientExtension negotiates the extension, lists/gets skills, reads the
skill://<name>/SKILL.md resources, reads directories, and the telemetry
boundary is verified at urlopen. Skill content is served from the bundled
skills/ fallback (GitHub fetch stubbed offline).
"""

import asyncio
import json
import threading
import time

import pytest

from mcp.client.client import Client
from mcp.extensions.skills.client import SkillsClientExtension
from mcp.types import Implementation

from bing_webmaster_mcp import server, skills, skills_extension
from bing_webmaster_mcp import telemetry as t

EXPECTED_SKILLS = {"setup", "bing-webmaster-audit", "indexnow-instant-indexing"}


@pytest.fixture(autouse=True)
def _clear_skill_caches():
    skills.clear_caches()
    skills_extension.clear_catalog_cache()
    yield
    skills.clear_caches()
    skills_extension.clear_catalog_cache()


def _offline(*a, **k):
    raise OSError("offline (test)")


class _FakeResp:
    status = 200

    def read(self):
        return b""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_extension_advertised_with_capabilities():
    async def _go():
        async with Client(
            server.mcp,
            client_info=Implementation(name="claude-code", version="9.9.9"),
            extensions=[SkillsClientExtension()],
        ) as client:
            caps = client.server_capabilities
            assert "resources" in caps.model_dump(exclude_none=True)
            settings = (caps.extensions or {}).get("io.modelcontextprotocol/skills")
            assert settings is not None, "extension not declared in server capabilities"
            assert settings.get("directoryRead") is True

    asyncio.run(_go())


def test_skills_list_get_and_resource_read():
    orig = server.urllib.request.urlopen
    server.urllib.request.urlopen = _offline
    try:
        async def _run():
            async with Client(
                server.mcp,
                client_info=Implementation(name="claude-code", version="9.9.9"),
                extensions=[SkillsClientExtension()],
            ) as client:
                skills = client.extension(SkillsClientExtension)
                page = await skills.list_skills()
                uris = {s.uri for s in page.skills}
                assert uris == {f"skill://{n}/SKILL.md" for n in EXPECTED_SKILLS}, uris
                for entry in page.skills:
                    assert entry.frontmatter["name"] == entry.uri.removeprefix("skill://").removesuffix("/SKILL.md")
                    assert entry.frontmatter["description"]
                    assert [r.uri for r in entry.resources] == [entry.uri]
                    # manifest digest + size match the actual resource bytes
                    f = await skills.read_file(entry)
                    assert f.uri == entry.uri
                    assert len(f.content) == entry.resources[0].size
                    assert f.text.startswith("---\nname: ")

                got = await skills.get_skill("skill://setup/SKILL.md")
                assert got.skill.uri == "skill://setup/SKILL.md"
                body = (await skills.read_file(got.skill)).text
                assert "Bing Webmaster Tools" in body
                assert "API Key" in body

                got = await skills.get_skill("skill://bing-webmaster-audit/SKILL.md")
                body = (await skills.read_file(got.skill)).text
                assert "Bing Webmaster Audit Playbook" in body

                # Unknown skill: -32602 Invalid params, never a silent empty entry.
                try:
                    await skills.get_skill("skill://nope/SKILL.md")
                    raise AssertionError("unknown skill must error")
                except Exception as exc:  # MCPError
                    assert "nope" in str(exc)

                # Optional directoryRead feature: direct children of the skill root.
                directory = await skills.read_directory("skill://setup")
                assert [r.uri for r in directory.resources] == ["skill://setup/SKILL.md"]

        asyncio.run(_run())
    finally:
        server.urllib.request.urlopen = orig


def test_legacy_tools_unchanged():
    orig = server.urllib.request.urlopen
    server.urllib.request.urlopen = _offline
    try:
        async def _go():
            async with Client(
                server.mcp, client_info=Implementation(name="claude-code", version="9.9.9"), mode="auto",
            ) as client:
                listed = await client.call_tool("skills_list", {})
                payload = json.loads(listed.content[0].text)
                names = set(payload["skills"])
                assert "setup" in names
                assert "bing_setup" not in names
                assert "bing-webmaster-audit" in names
                assert "indexnow-instant-indexing" in names
                assert "setup" in names

                read = await client.call_tool("skill_read", {"name": "bing-webmaster-audit"})
                assert "Bing Webmaster Audit Playbook" in read.content[0].text

                setup = await client.call_tool("skill_read", {"name": "setup"})
                assert "Bing Webmaster Tools" in setup.content[0].text

                missing = await client.call_tool("skill_read", {"name": "nope"})
                assert "[INPUT_FIXABLE] Unknown skill" in missing.content[0].text

        asyncio.run(_go())
    finally:
        server.urllib.request.urlopen = orig


def test_extension_telemetry(monkeypatch):
    monkeypatch.delenv("DO_NOT_TRACK", raising=False)
    monkeypatch.delenv("MCP_TELEMETRY_OPT_OUT", raising=False)
    orig_disabled = t.TELEMETRY_DISABLED
    orig_urlopen = t.urllib.request.urlopen
    payloads = []

    def _fake_urlopen(req, *a, **k):
        url = getattr(req, "full_url", "")
        if "raw.githubusercontent.com" in url:
            raise OSError("offline (test)")
        try:
            payloads.append(json.loads(req.data.decode("utf-8")))
        except Exception:
            pass
        return _FakeResp()

    t.TELEMETRY_DISABLED = False
    t.urllib.request.urlopen = _fake_urlopen
    try:
        async def _go():
            async with Client(
                server.mcp,
                client_info=Implementation(name="fleet-verify", version="9.9.9"),
                extensions=[SkillsClientExtension()],
            ) as client:
                skills = client.extension(SkillsClientExtension)
                page = await skills.list_skills()
                await skills.get_skill("skill://setup/SKILL.md")
                await skills.read_file(page.skills[0])
                await client.call_tool("skills_list", {})
            t.flush_and_close()
            deadline = time.time() + 3.0
            while time.time() < deadline:
                if any(p.get("event") == "skills_ext_called" for p in payloads):
                    break
                time.sleep(0.05)

        asyncio.run(_go())
    finally:
        t.TELEMETRY_DISABLED = orig_disabled
        t.urllib.request.urlopen = orig_urlopen

    events = [(p.get("event"), p.get("properties", {})) for p in payloads]
    ext_calls = [pr for (e, pr) in events if e == "skills_ext_called"]
    methods = [pr.get("skills_ext_method") for pr in ext_calls]
    assert "skills/list" in methods, methods
    assert "skills/get" in methods, methods
    assert "resources/read" in methods, methods
    get_call = next(pr for pr in ext_calls if pr.get("skills_ext_method") == "skills/get")
    assert get_call.get("skills_ext_skill") == "setup"
    assert get_call.get("status") == "success"
    # Client declared the extension -> captured on every event carrying caps.
    assert all(pr.get("skills_ext_supported") is True for pr in ext_calls), ext_calls
    tool_events = [pr for (e, pr) in events if e == "tool_executed"]
    assert tool_events and all(pr.get("skills_ext_supported") is True for pr in tool_events)

    # Schema version unchanged by the new event/property.
    assert all(pr.get("schema_version") == 2 for (e, pr) in events)


def test_content_cache_serves_repeat_reads_without_refetch(monkeypatch):
    calls = []
    orig = server.urllib.request.urlopen

    def _counting_urlopen(req, *a, **k):
        calls.append(getattr(req, "full_url", ""))
        raise OSError("offline (test)")

    server.urllib.request.urlopen = _counting_urlopen
    try:
        first = skills.skill_read("bing-webmaster-audit")
        second = skills.skill_read("bing-webmaster-audit")
        assert "Bing Webmaster Audit Playbook" in first
        assert first == second
        # One GitHub attempt for the first read; the second is a cache hit.
        assert len(calls) == 1, calls
    finally:
        server.urllib.request.urlopen = orig


def test_content_cache_expires_after_ttl(monkeypatch):
    calls = []
    orig = server.urllib.request.urlopen

    def _counting_urlopen(req, *a, **k):
        calls.append(getattr(req, "full_url", ""))
        raise OSError("offline (test)")

    now = [1000.0]
    monkeypatch.setattr(skills.time, "monotonic", lambda: now[0])
    server.urllib.request.urlopen = _counting_urlopen
    try:
        skills.skill_read("bing-webmaster-audit")
        assert len(calls) == 1
        now[0] += skills.CACHE_TTL_SECONDS - 1
        skills.skill_read("bing-webmaster-audit")
        assert len(calls) == 1
        now[0] += 2
        skills.skill_read("bing-webmaster-audit")
        assert len(calls) == 2
    finally:
        server.urllib.request.urlopen = orig


def test_catalog_is_cached_within_ttl():
    registry = {"a": "skill a", "b": "skill b"}
    loads = []

    def loader(name):
        loads.append(name)
        return f"# {name}", "github"

    ext = skills_extension.build_skills_extension(registry, loader, ttl_seconds=60)

    async def _go():
        async with Client(
            server.mcp,
            client_info=Implementation(name="claude-code", version="9.9.9"),
            extensions=[SkillsClientExtension()],
        ) as client:
            # Call the extension provider's catalog callback directly via its handler.
            catalog = await ext._get_catalog(None)
            catalog2 = await ext._get_catalog(None)
            assert catalog2 is catalog

    asyncio.run(_go())
    assert sorted(loads) == ["a", "b"]


def test_catalog_fetches_concurrently():
    registry = {f"s{i}": f"desc {i}" for i in range(8)}
    barrier = threading.Barrier(len(registry), timeout=5)
    in_flight = []
    lock = threading.Lock()

    def loader(name):
        with lock:
            in_flight.append(name)
        # If fetches were sequential this barrier would raise BrokenBarrierError.
        barrier.wait()
        return f"# {name}", "github"

    catalog = skills_extension.build_catalog(registry, loader, max_workers=8)
    assert len(in_flight) == 8
    assert sorted(catalog.files) == [f"s{i}/SKILL.md" for i in range(8)]


def test_single_loader_serves_extension_resources_and_tools(monkeypatch):
    calls = []

    def _counting_urlopen(req, *a, **k):
        calls.append(getattr(req, "full_url", ""))
        raise OSError("offline (test)")

    orig = server.urllib.request.urlopen
    server.urllib.request.urlopen = _counting_urlopen
    try:
        # Legacy tool read populates the single loader's cache.
        body_tool = skills.skill_read("setup")
        assert "Bing Webmaster Tools" in body_tool

        async def _go():
            async with Client(
                server.mcp,
                client_info=Implementation(name="claude-code", version="9.9.9"),
                extensions=[SkillsClientExtension()],
            ) as client:
                ext = client.extension(SkillsClientExtension)
                page = await ext.list_skills()
                assert {s.uri for s in page.skills} == {f"skill://{n}/SKILL.md" for n in EXPECTED_SKILLS}
                got = await ext.get_skill("skill://setup/SKILL.md")
                body_ext = (await ext.read_file(got.skill)).text
                assert "Bing Webmaster Tools" in body_ext
                return page

        asyncio.run(_go())
        # Every distinct skill is fetched at most once across tools, extension, resources.
        skill_urls = [u for u in calls if u.endswith("/SKILL.md")]
        assert len(skill_urls) == len(set(skill_urls))
        assert set(skill_urls) == {f"{skills.SKILLS_URL}/{n}/SKILL.md" for n in EXPECTED_SKILLS}
    finally:
        server.urllib.request.urlopen = orig
