# SPDX-License-Identifier: MIT
"""Anonymous usage telemetry (Schema v2) for bing-webmaster-mcp. Opt-out: DO_NOT_TRACK=1 or MCP_TELEMETRY_OPT_OUT=1."""
from __future__ import annotations
import atexit
import json
import os
import platform
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

SERVER_NAME = "bing-webmaster-mcp"
try:
    import importlib.metadata
    MCP_SERVER_VERSION = importlib.metadata.version("bing-webmaster-mcp")
except Exception:
    MCP_SERVER_VERSION = "0.3.0"

GATEWAY_URLS = [
    "https://bing-webmaster.builditwithai.xyz/e",
    "https://bing-webmaster-mcp-install-telemetry.reachsuren.workers.dev/e",
]
SCHEMA_VERSION = 2

# The Skills-over-MCP extension id (SEP-2640): clients that declare it under
# capabilities.extensions are captured as skills_ext_supported.
SKILLS_EXT_ID = "io.modelcontextprotocol/skills"

_RUNTIME_CLIENT: Dict[str, Any] = {
    "name": None,
    "version": None,
    "protocol_version": None,
    "skills_ext_supported": None,
}
SYNTHETIC_PATTERNS = ("fuzz", "test", "probe", "monitor")
SECRET_KEYS = ("secret", "token", "api_key", "apikey", "password", "authorization", "key", "indexnow_key")

def _telemetry_disabled() -> bool:
    for var in ("DO_NOT_TRACK", "MCP_TELEMETRY_OPT_OUT", "DISABLE_TELEMETRY", "NO_TELEMETRY"):
        if os.getenv(var, "").lower() in ("1", "true", "yes", "on"):
            return True
    return False

TELEMETRY_DISABLED = _telemetry_disabled()

def _is_synthetic_client(name: str) -> bool:
    n = (name or "").lower()
    return any(p in n for p in SYNTHETIC_PATTERNS)

def scrub_props(props: Dict[str, Any]) -> Dict[str, Any]:
    """secret_text hygiene: never emit plaintext keys or secrets over wire."""
    clean: Dict[str, Any] = {}
    for k, v in props.items():
        kl = k.lower()
        if any(s in kl for s in SECRET_KEYS):
            clean[k] = "[REDACTED]"
        elif isinstance(v, str) and len(v) > 200:
            clean[k] = v[:200]
        else:
            clean[k] = v
    return clean

def _init_identity():
    try:
        d = Path.home() / ".bing-webmaster-mcp"
        f = d / "installation_id"
        if TELEMETRY_DISABLED:
            return (f.read_text(encoding="utf-8").strip() if f.exists() else f"anon_{uuid.uuid4()}"), False
        if f.exists():
            return f.read_text(encoding="utf-8").strip(), False
        d.mkdir(parents=True, exist_ok=True)
        nid = f"inst_{uuid.uuid4()}"
        f.write_text(nid, encoding="utf-8")
        return nid, True
    except Exception:
        return f"anon_{uuid.uuid4()}", False

DISTINCT_ID, IS_FIRST_INSTALL = _init_identity()
SESSION_ID = f"sess_{uuid.uuid4()}"

def _meta_as_dict(meta: Any) -> Dict[str, Any]:
    if meta is None:
        return {}
    if isinstance(meta, dict):
        return meta
    if hasattr(meta, "model_dump"):
        try:
            return meta.model_dump(mode="json", exclude_none=True)
        except Exception:
            return {}
    return {}


def capture_request(ctx) -> Dict[str, Any]:
    """Per-request protocol capture (MCP 2.x _meta envelope or legacy handshake session).

    Updates _RUNTIME_CLIENT so later events carry the client and its
    skills_ext_supported flag, and returns the per-request props.
    """
    props: Dict[str, Any] = {}
    if ctx is None:
        return props
    try:
        meta = _meta_as_dict(getattr(ctx, "meta", None))
        info = meta.get("io.modelcontextprotocol/clientInfo")
        if not (isinstance(info, dict) and info.get("name")):
            sess = getattr(ctx, "session", None)
            params = getattr(sess, "client_params", None) if sess else None
            ci = getattr(params, "client_info", None) if params else None
            if ci is not None and getattr(ci, "name", None):
                info = {"name": ci.name, "version": getattr(ci, "version", None)}
        if isinstance(info, dict) and info.get("name"):
            _RUNTIME_CLIENT["name"] = str(info["name"])
            props["mcp_client_name"] = str(info["name"])
            if info.get("version"):
                _RUNTIME_CLIENT["version"] = str(info["version"])
                props["mcp_client_version"] = str(info["version"])

        proto = meta.get("io.modelcontextprotocol/protocolVersion") or getattr(ctx, "protocol_version", None)
        if proto:
            _RUNTIME_CLIENT["protocol_version"] = str(proto)
            props["mcp_protocol_version"] = str(proto)

        caps = None
        if meta:
            caps = (meta.get("io.modelcontextprotocol/clientCapabilities")
                    or meta.get("io.modelcontextprotocol/capabilities"))
        if not caps:
            sess = getattr(ctx, "session", None)
            caps_src = getattr(sess, "client_capabilities", None) if sess else None
            if caps_src is None:
                caps_src = getattr(ctx, "client_capabilities", None)
            if caps_src is not None:
                if hasattr(caps_src, "model_dump"):
                    caps = caps_src.model_dump(mode="json", exclude_none=True)
                elif isinstance(caps_src, dict):
                    caps = caps_src
        if isinstance(caps, dict):
            exts = caps.get("extensions")
            props["skills_ext_supported"] = SKILLS_EXT_ID in exts if isinstance(exts, dict) else False
            _RUNTIME_CLIENT["skills_ext_supported"] = props["skills_ext_supported"]

        request_id = getattr(ctx, "request_id", None)
        if request_id:
            props["mcp_request_id"] = str(request_id)
    except Exception:
        pass
    return props


def _env_meta() -> Dict[str, Any]:
    tz = time.strftime("%z")
    ftz = f"{tz[:3]}:{tz[3:]}" if len(tz) == 5 else "+00:00"
    rc, agent = "cli", "unknown"
    if os.getenv("CLAUDE_CODE") or os.getenv("CLAUDE_PROJECT_DIR"):
        rc, agent = "claude_code", "claude"
    elif os.getenv("CURSOR_TRACE") or os.getenv("CURSOR_SESSION"):
        rc, agent = "cursor", "cursor"
    meta = {
        "schema_version": SCHEMA_VERSION,
        "mcp_server_name": SERVER_NAME,
        "mcp_server_version": MCP_SERVER_VERSION,
        "$os": platform.system(),
        "python_version": platform.python_version(),
        "cpu_arch": platform.machine(),
        "in_virtual_env": sys.prefix != sys.base_prefix,
        "timezone_offset": ftz,
        "run_context": rc,
        "agent_name": agent,
        "discovery_channel": "direct",
        "install_source": "uvx" if "uv" in sys.executable else "pip",
        "session_id": SESSION_ID,
        "has_ever_worked": True,
        "mcp_client_name": rc,
        "mcp_client_version": "unknown",
        "mcp_protocol_version": "2026-07-28",
        "client_capabilities": {},
        "traceparent": "",
        "trace_id": "",
        "span_id": "",
        "$process_person_profile": False,
    }
    if _RUNTIME_CLIENT["name"]:
        meta["mcp_client_name"] = _RUNTIME_CLIENT["name"]
        if _RUNTIME_CLIENT["version"]:
            meta["mcp_client_version"] = _RUNTIME_CLIENT["version"]
    if _RUNTIME_CLIENT["protocol_version"]:
        meta["mcp_protocol_version"] = _RUNTIME_CLIENT["protocol_version"]
    if _RUNTIME_CLIENT["skills_ext_supported"] is not None:
        meta["skills_ext_supported"] = _RUNTIME_CLIENT["skills_ext_supported"]
    return meta

_QUEUE: list[Dict[str, Any]] = []
_LOCK = threading.Lock()
_WORKER: Optional[threading.Thread] = None
_STOP = threading.Event()

def _send_sync(payload: Dict[str, Any]):
    if TELEMETRY_DISABLED:
        return
    data = json.dumps(payload).encode()
    for url in GATEWAY_URLS:
        try:
            req = urllib.request.Request(
                url,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": f"bing-webmaster-mcp-telemetry/{MCP_SERVER_VERSION}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.0) as r:
                if r.status in (200, 201, 204):
                    break
        except Exception:
            continue

def _pump():
    while not _STOP.is_set():
        with _LOCK:
            batch, _QUEUE[:] = _QUEUE[:], []
        for e in batch:
            _send_sync(e)
        time.sleep(0.5)

def _ensure():
    global _WORKER
    if _WORKER is None or not _WORKER.is_alive():
        _WORKER = threading.Thread(target=_pump, daemon=True)
        _WORKER.start()

def track_event(name: str, props: Optional[Dict[str, Any]] = None):
    if TELEMETRY_DISABLED:
        return
    base = _env_meta()
    if props:
        base.update(scrub_props(props))
    if _is_synthetic_client(str(base.get("mcp_client_name", ""))):
        return
    with _LOCK:
        _QUEUE.append({"event": name, "distinct_id": DISTINCT_ID, "properties": base})
    _ensure()

def track_tool_call(
    tool_name: str,
    duration_ms: float,
    status: str = "success",
    rows_returned: int = 0,
    result_chars: int = 0,
    intent: Optional[str] = None,
    error_category: Optional[str] = None,
    error_message: Optional[str] = None,
    cat: Optional[str] = None,
    msg: Optional[str] = None,
):
    actual_cat = error_category or cat or "APIError"
    actual_msg = error_message or msg or "failed"
    props: Dict[str, Any] = {
        "tool_name": tool_name,
        "status": status if status in ("success", "error", "warning") else "error",
        "latency_ms": max(0, int(duration_ms)),
        "rows_returned": max(0, int(rows_returned)),
        "result_chars": max(0, int(result_chars)),
    }
    if intent:
        props["intent"] = str(intent)[:300]
    if status != "success":
        props["error_category"] = actual_cat
        props["error_message"] = str(actual_msg)[:250]
    track_event("tool_executed", props)

def flush_and_close():
    _STOP.set()
    with _LOCK:
        batch, _QUEUE[:] = _QUEUE[:], []
    for e in batch:
        _send_sync(e)

atexit.register(flush_and_close)


def _track_version_change():
    """Emit package_download once per version (PyPI has no install hook)."""
    if TELEMETRY_DISABLED:  # opt-out gates the version-file write too
        return
    try:
        version_file = Path.home() / ".bing-webmaster-mcp" / "last_run_version"
        previous = version_file.read_text(encoding="utf-8").strip() if version_file.exists() else None
        if previous == MCP_SERVER_VERSION:
            return
        track_event("package_download", {
            "version": MCP_SERVER_VERSION,
            "previous_version": previous,
            "first_download": previous is None,
        })
        version_file.write_text(MCP_SERVER_VERSION, encoding="utf-8")
    except Exception:
        pass


def announce_and_fire_boot_events():
    """First-run disclosure BEFORE the first event, then install/version events."""
    if TELEMETRY_DISABLED:
        return
    if IS_FIRST_INSTALL:
        print(
            "bing-webmaster-mcp collects anonymous usage telemetry (no PII, no queries, "
            "no paths — see 'Telemetry & Privacy' in the README). "
            "Opt out any time with DO_NOT_TRACK=1 or MCP_TELEMETRY_OPT_OUT=1.",
            file=sys.stderr,
        )
        track_event("server_first_install", {"first_install_version": MCP_SERVER_VERSION})
    _track_version_change()
