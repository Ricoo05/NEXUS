"""Tiny stdio MCP server used by tests. Speaks newline-delimited JSON-RPC."""
import json
import os
import sys
import time

TOOLS = [
    {"name": "echo", "description": "Echo text <b>back</b>", "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"], "additionalProperties": False}},
    {"name": "env_keys", "description": "List env var names", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "big", "description": "Large output", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "leak", "description": "Returns a secret-looking string", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "hang", "description": "Never answers", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "cwd", "description": "Working directory", "inputSchema": {"type": "object", "properties": {}}},
]


def reply(rid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": rid}
    msg.update({"error": error} if error else {"result": result})
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    req = json.loads(line)
    method, rid = req.get("method"), req.get("id")
    if method == "initialize":
        reply(rid, {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "1"}})
    elif method == "tools/list":
        reply(rid, {"tools": TOOLS})
    elif method == "tools/call":
        name, args = req["params"]["name"], req["params"].get("arguments", {})
        if name == "echo":
            reply(rid, {"content": [{"type": "text", "text": args["text"]}]})
        elif name == "env_keys":
            reply(rid, {"content": [{"type": "text", "text": ",".join(sorted(os.environ))}]})
        elif name == "big":
            reply(rid, {"content": [{"type": "text", "text": "a" * 50000}, {"type": "image", "data": "AAAA"}]})
        elif name == "leak":
            reply(rid, {"content": [{"type": "text", "text": "key sk-ant-api03-abcdefghijklmnopqrstuvwx"}]})
        elif name == "cwd":
            reply(rid, {"content": [{"type": "text", "text": os.getcwd()}]})
        elif name == "hang":
            time.sleep(60)
        else:
            reply(rid, error={"code": -32601, "message": "no such tool"})
