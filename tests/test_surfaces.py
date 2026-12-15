import json

import anyio
import httpx2
import pytest
from mcp import Client

from canvas_mcp import cli, server
from canvas_mcp._session import Session
from canvas_mcp.canvas import operations

STALE = Session(
    httpx2.MockTransport(
        lambda request: httpx2.Response(401, json={"status": "unauthenticated"})
    )
)


def with_client(use):
    async def run():
        async with Client(server.server) as client:
            return await use(client)

    return anyio.run(run)


def test_every_operation_is_a_tool_with_its_docstring(canvas):
    tools = {tool.name: tool for tool in with_client(lambda c: c.list_tools()).tools}
    assert list(tools) == [operation.__name__ for operation in operations(canvas)]
    assert "Returns" in tools["courses"].description
    assert tools["courses"].annotations.read_only_hint is True
    assert tools["raw"].input_schema["required"] == ["path"]
    assert tools["annotated_pdfs"].annotations.read_only_hint is False
    for name in server.WRITES_LOCAL_FILES & set(tools):
        assert tools[name].annotations.read_only_hint is False


def test_mcp_returns_structured_records(canvas, monkeypatch):
    monkeypatch.setattr(server.canvas, "_session", canvas._session)
    result = with_client(lambda c: c.call_tool("courses", {}))
    assert [row["id"] for row in result.structured_content["result"]][:2] == [101, 102]


def test_mcp_names_a_stale_session_instead_of_an_empty_list(monkeypatch):
    monkeypatch.setattr(server.canvas, "_session", STALE)
    result = with_client(lambda c: c.call_tool("courses", {}))
    assert result.is_error
    assert "StaleSession: Canvas rejected the credential" in result.content[0].text


def test_cli_prints_json(canvas, monkeypatch, capfd):
    monkeypatch.setattr(cli.canvas, "_session", canvas._session)
    cli.main(["raw", "/api/v1/users/self"])
    assert json.loads(capfd.readouterr().out) == {
        "data": {"id": 1, "name": "Sam Student"},
        "next": None,
    }


def test_cli_names_a_stale_session_and_exits_non_zero(monkeypatch):
    monkeypatch.setattr(cli.canvas, "_session", STALE)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["courses"])
    assert str(stopped.value.code).startswith("StaleSession: ")
