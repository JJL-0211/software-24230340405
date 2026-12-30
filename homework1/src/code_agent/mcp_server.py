"""MCP (Model Context Protocol) JSON-RPC 2.0 server exposing Code Agent tools to Cursor / Claude Desktop / Cherry Studio / Cline."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from .config import AgentConfig
from .tools import ToolRegistry, create_default_registry

MCP_PROTOCOL_VERSION = "2024-11-05"


def handle_mcp_request(
    payload: Dict[str, Any],
    registry: ToolRegistry,
) -> Optional[Dict[str, Any]]:
    """Process a single MCP JSON-RPC 2.0 request and return a JSON-RPC response dict."""
    req_id = payload.get("id")
    method = payload.get("method", "")
    params = payload.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": "code-agent-mcp",
                    "version": "1.1.0",
                },
            },
        }

    if method == "tools/list":
        tools = [
            {
                "name": t.name,
                "description": t.description,
                "inputSchema": t.parameters_schema,
            }
            for t in registry.list_tools()
        ]
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": tools},
        }

    if method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        exec_res = registry.execute(tool_name, arguments)
        text_body = exec_res.output if exec_res.success else f"Error: {exec_res.error}"
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": text_body}],
                "isError": not exec_res.success,
            },
        }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {
            "code": -32601,
            "message": f"Method not found: {method}",
        },
    }


def main() -> None:
    """Run MCP server over stdio so Cursor / Claude Desktop / Cherry Studio can launch it directly."""
    workspace = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else AgentConfig.from_env().workspace_root
    registry = create_default_registry(workspace)

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = handle_mcp_request(request, registry)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
