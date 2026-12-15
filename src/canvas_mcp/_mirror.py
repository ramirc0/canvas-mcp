"""Store course files under a dedicated root, treating them as untrusted."""

import os
from datetime import datetime
from pathlib import Path

from canvas_mcp._session import Session
from canvas_mcp.errors import CanvasError

NAME_LIMIT_BYTES = 200


def safe_name(name: str) -> str:
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join("_" if ord(ch) < 32 or ord(ch) == 127 else ch for ch in name)
    name = name.strip().lstrip(".") or "unnamed"
    stem, dot, extension = name.rpartition(".")
    if not stem:
        stem, dot, extension = name, "", ""
    while len((stem + dot + extension).encode()) > NAME_LIMIT_BYTES:
        stem = stem[:-1]
    return stem + dot + extension


def distinct_names(files: list[dict]) -> dict[int, str]:
    names = {file["id"]: safe_name(file["display_name"]) for file in files}
    taken = list(names.values())
    for id, name in names.items():
        if taken.count(name) > 1:
            stem, dot, extension = name.rpartition(".")
            names[id] = f"{stem} ({id}){dot}{extension}" if stem else f"{name} ({id})"
    return names


def part_for(target: Path, inside: Path) -> Path:
    """Return the path a download of `target` is written to before it lands.

    A target outside `inside` is refused.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or not target.resolve().is_relative_to(inside.resolve()):
        raise CanvasError(f"refused to write outside {inside}")
    return target.with_name(target.name + ".part")


def store_rendered(session: Session, url: str, target: Path, inside: Path) -> int:
    """Download a PDF the document viewer rendered and return its size.

    An earlier copy at `target` is replaced.
    """
    part = part_for(target, inside)
    written = session.download(url, part, "annotated PDF")
    with part.open("rb") as rendered:
        head = rendered.read(5)
    if head != b"%PDF-":
        part.unlink()
        raise CanvasError("the document viewer sent something other than a PDF")
    os.replace(part, target)
    return written


def store(session: Session, file: dict, target: Path, inside: Path) -> str:
    """Download `file` to `target` unless the local copy is current.

    Returns `downloaded`, `unchanged` or `edited locally`.
    """
    part = part_for(target, inside)
    updated = datetime.fromisoformat(file["updated_at"]).timestamp()
    if target.exists():
        local = target.stat()
        if local.st_size == file["size"] and local.st_mtime == updated:
            return "unchanged"
        if local.st_mtime > updated:
            return "edited locally"
    written = session.download(file["url"], part, f"file {file['id']}")
    if written != file["size"]:
        part.unlink()
        raise CanvasError(
            f"file {file['id']} arrived as {written} bytes, expected {file['size']}"
        )
    part.chmod(0o644)
    os.replace(part, target)
    os.utime(target, (updated, updated))
    return "downloaded"
