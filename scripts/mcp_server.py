"""Prototype MCP server over stdio: one tool per command of the ``gallica`` CLI
(roadmap G, phase 5). No dependency beyond the SDK.

    python scripts/mcp_server.py

Messages are JSON-RPC 2.0, one per line (MCP stdio transport). The server answers
``initialize``, ``ping``, ``tools/list`` and ``tools/call``. A call runs the command
in-process exactly as the CLI does: same client, same pacing of requests under the
quota policy, same JSON envelope, returned as text and as ``structuredContent``.
``corpus``, ``alto``, ``image``, ``export`` and ``export-csv`` write files where they are
told to: run the server only for a client you trust with that.

This is a prototype, kept to show that the descriptors in ``agent/mcp-tools.json``
are enough to wire the SDK to an agent; it is not part of the public API.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from collections.abc import Iterable, Mapping
from typing import IO, Any

from gallica import __version__, cli

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602


class _Refused(ValueError):
    """Arguments the command cannot take."""


def _subparsers() -> Mapping[str, argparse.ArgumentParser]:
    action = next(
        action
        for action in cli.build_parser()._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    return action.choices


def _tools() -> dict[str, dict[str, Any]]:
    return {str(tool["name"]): tool for tool in cli.mcp_tools()}


def argv_for(command: str, arguments: Mapping[str, object]) -> list[str]:
    """The command line that runs ``command`` with the tool ``arguments``."""
    parser = _subparsers()[command]
    actions = [action for action in parser._actions if not isinstance(action, argparse._HelpAction)]
    known = {action.dest for action in actions}
    unknown = sorted(set(arguments) - known)
    if unknown:
        raise _Refused(f"unknown arguments: {', '.join(unknown)}")
    positionals: list[str] = []
    options: list[str] = []
    for action in actions:
        if action.dest not in arguments:
            continue
        value = arguments[action.dest]
        if isinstance(action, argparse._StoreTrueAction):
            if not isinstance(value, bool):
                raise _Refused(f"{action.dest} must be a boolean")
            if value:
                options.append(action.option_strings[-1])
            continue
        if action.nargs == "*":
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise _Refused(f"{action.dest} must be a list of strings")
            positionals += value
            continue
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise _Refused(f"{action.dest} must be a string or an integer")
        if action.option_strings:
            # In one word: a value such as "-1" would pass for an option.
            options.append(f"{action.option_strings[-1]}={value}")
        else:
            positionals.append(str(value))
    return [command, *options, "--", *positionals] if positionals else [command, *options]


def call_tool(name: str, arguments: Mapping[str, object]) -> dict[str, Any]:
    """Run one tool; a refused or failed call is a result with ``isError``."""
    tool = _tools().get(name)
    if tool is None:
        raise KeyError(name)
    command = name.removeprefix("gallica_").replace("_", "-")
    try:
        argv = argv_for(command, arguments)
    except _Refused as exc:
        return _error_result(str(exc))
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        cli.main(argv)
    payload = json.loads(stdout.getvalue())
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": not payload["ok"],
    }


def _error_result(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def handle(message: object) -> dict[str, Any] | None:
    """The response to one JSON-RPC message (``None`` for a notification)."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _rpc_error(None, INVALID_REQUEST, "not a JSON-RPC 2.0 message")
    identifier = message.get("id")
    method = message.get("method")
    params = message.get("params") or {}
    if "id" not in message:  # notification: never answered
        return None
    if not isinstance(method, str) or not isinstance(params, dict):
        return _rpc_error(identifier, INVALID_REQUEST, "method and params are required")
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
        result: dict[str, Any] = {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "gallica-sdk", "version": __version__},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {
            "tools": [
                {key: tool[key] for key in ("name", "description", "inputSchema")}
                for tool in _tools().values()
            ]
        }
    elif method == "tools/call":
        name, arguments = params.get("name"), params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return _rpc_error(identifier, INVALID_PARAMS, "name and arguments are required")
        try:
            result = call_tool(name, arguments)
        except KeyError:
            return _rpc_error(identifier, INVALID_PARAMS, f"unknown tool: {name}")
    else:
        return _rpc_error(identifier, METHOD_NOT_FOUND, f"unknown method: {method}")
    return {"jsonrpc": "2.0", "id": identifier, "result": result}


def _rpc_error(identifier: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": message}}


def serve(lines: Iterable[str], output: IO[str]) -> None:
    for line in lines:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            response: dict[str, Any] | None = _rpc_error(None, PARSE_ERROR, "invalid JSON")
        else:
            response = handle(message)
        if response is not None:
            output.write(json.dumps(response, ensure_ascii=False) + "\n")
            output.flush()


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout):  # MCP messages are UTF-8, also on Windows
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    serve(sys.stdin, sys.stdout)
