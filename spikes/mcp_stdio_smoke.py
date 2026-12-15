"""Smoke test: launch the server over real stdio and speak MCP to it.

Raw JSON-RPC (newline-delimited): initialize -> initialized ->
tools/list -> device_connect (mocked? no: live COM8 when present).

Run:  python spikes/mcp_stdio_smoke.py
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "stdio-smoke", "version": "0"},
    },
}
INITIALIZED = {
    "jsonrpc": "2.0",
    "method": "notifications/initialized",
}
TOOLS_LIST = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
DEVICE_STATUS = {
    "jsonrpc": "2.0", "id": 3, "method": "tools/call",
    "params": {"name": "device_status", "arguments": {}},
}
RESOURCES_LIST = {"jsonrpc": "2.0", "id": 4,
                  "method": "resources/list"}
PROMPTS_LIST = {"jsonrpc": "2.0", "id": 5,
                "method": "prompts/list"}
RESOURCE_READ = {
    "jsonrpc": "2.0", "id": 6, "method": "resources/read",
    "params": {"uri": "device://info"},
}


def main() -> int:
    proc = subprocess.Popen(
        [sys.executable, "-m", "canhacker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(REPO_ROOT),
        text=True,
        encoding="utf-8",
    )
    try:
        for request in (INITIALIZE, INITIALIZED, TOOLS_LIST,
                        DEVICE_STATUS, RESOURCES_LIST, PROMPTS_LIST,
                        RESOURCE_READ):
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
            if "id" not in request:
                continue  # notification: no response expected
            assert proc.stdout is not None
            line = proc.stdout.readline()
            message = json.loads(line)
            label = request["method"]
            if label == "initialize":
                info = message["result"]["serverInfo"]
                print(f"initialize: {info['name']} v{info.get('version', '?')}")
                caps = message["result"].get("capabilities", {})
                print(f"capabilities: {sorted(caps)}")
            elif label == "tools/list":
                tools = message["result"]["tools"]
                names = sorted(tool["name"] for tool in tools)
                print(f"tools/list: {len(names)} tools")
                print("  " + ", ".join(names))
            elif label == "tools/call":
                content = message["result"]["content"][0]["text"]
                payload = json.loads(content)
                print(f"device_status: ok={payload['ok']} "
                      f"connected={payload['connected']}")
            elif label == "resources/list":
                resources = message["result"]["resources"]
                uris = sorted(resource["uri"] for resource in resources)
                print(f"resources/list: {len(uris)} static resources")
                print("  " + ", ".join(uris))
            elif label == "prompts/list":
                prompts = message["result"]["prompts"]
                names = sorted(prompt["name"] for prompt in prompts)
                print(f"prompts/list: {len(names)} prompts")
                print("  " + ", ".join(names))
            elif label == "resources/read":
                content = message["result"]["contents"][0]["text"]
                payload = json.loads(content)
                print(f"resources/read device://info: "
                      f"connected={payload['connected']}")
        print("stdio smoke: PASS")
        return 0
    finally:
        if proc.stdin:
            proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        stderr = proc.stderr.read() if proc.stderr else ""
        if stderr.strip():
            print(f"--- server stderr ---\n{stderr[:2000]}")


if __name__ == "__main__":
    raise SystemExit(main())
