"""The `canvas` command: every operation of `Canvas` as a subcommand."""

import sys
from typing import Any

import cyclopts
import pydantic

from canvas_mcp.canvas import Canvas, operations
from canvas_mcp.errors import CanvasError

app = cyclopts.App(
    name="canvas",
    help="Read-only Canvas access for one student. Output is JSON.",
    result_action="return_value",
)
canvas = Canvas()
for operation in operations(canvas):
    app.command(operation)


def main(arguments: list[str] | None = None) -> None:
    """Run one operation and print its result as JSON.

    A `CanvasError` becomes a non-zero exit that names the failure.

    Examples
    --------
    >>> main(["raw", "/elsewhere"])
    Traceback (most recent call last):
    ...
    SystemExit: CanvasError: raw takes a path under /api/v1/ on the Canvas host
    """
    try:
        result = app(arguments)
    except CanvasError as error:
        sys.exit(f"{type(error).__name__}: {error}")
    if result is not None:
        print(pydantic.TypeAdapter(Any).dump_json(result, indent=2).decode())
