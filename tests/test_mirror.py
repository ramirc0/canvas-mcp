import os
from pathlib import Path

import pytest

from canvas_mcp import _mirror
from canvas_mcp.errors import CanvasError


@pytest.mark.parametrize(
    ("given", "safe"),
    [
        ("lecture.pdf", "lecture.pdf"),
        ("../../.hidden/evil.py", "evil.py"),
        ("..\\..\\boot.ini", "boot.ini"),
        ("..", "unnamed"),
        (".bashrc", "bashrc"),
        ("a\x00b\nc.txt", "a_b_c.txt"),
        ("  ", "unnamed"),
    ],
)
def test_names_cannot_climb_hide_or_carry_control_characters(given, safe):
    assert _mirror.safe_name(given) == safe


def test_long_names_are_capped_and_keep_their_extension():
    name = _mirror.safe_name("é" * 300 + ".pdf")
    assert len(name.encode()) <= 200 and name.endswith(".pdf")


def test_mirror_follows_modules_and_separates_colliding_names(canvas):
    report = canvas.mirror(101)
    root = Path(report.root)
    assert root.name == "101-BIO 500"
    assert report.downloaded == [
        "01-Week 1/lecture (501).pdf",
        "01-Week 1/lecture (502).pdf",
    ]
    stored = root / report.downloaded[0]
    assert stored.read_bytes() == b"lecture bytes"
    assert stored.stat().st_mode & 0o777 == 0o644
    assert not list(root.rglob("*.part"))


def test_second_run_downloads_nothing(canvas):
    canvas.mirror(101)
    again = canvas.mirror(101)
    assert (again.downloaded, again.unchanged) == ([], 2)


def test_a_file_changed_on_canvas_is_fetched_again(canvas):
    first = canvas.mirror(101)
    stale = Path(first.root) / first.downloaded[0]
    os.utime(stale, (0, 0))
    assert canvas.mirror(101).downloaded == [first.downloaded[0]]


def test_a_file_the_student_edited_is_kept(canvas):
    first = canvas.mirror(101)
    edited = Path(first.root) / first.downloaded[0]
    edited.write_text("my notes")
    again = canvas.mirror(101)
    assert again.edited_locally == [first.downloaded[0]]
    assert edited.read_text() == "my notes"


def test_unviewed_required_files_are_left_for_the_student(canvas):
    skipped = canvas.mirror(101).skipped
    assert [s.title for s in skipped] == ["Protocol"]
    assert "open it in Canvas first" in skipped[0].reason


def test_hostile_names_stay_inside_the_course_directory(canvas, tmp_path):
    report = canvas.mirror(102)
    assert report.downloaded == ["01-Escape/evil.py"]
    inside = Path(report.root)
    written = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert written == [inside / "01-Escape" / "evil.py"]
    assert written[0].stat().st_mode & 0o111 == 0


def test_locked_denied_and_truncated_files_are_reported_not_fatal(canvas):
    reasons = {s.title: s.reason for s in canvas.mirror(102).skipped}
    assert reasons["Exam key"] == "Locked until 12 Dec."
    assert "denies" in reasons["Staff only"]
    assert "arrived as 13 bytes, expected 99" in reasons["short.pdf"]
    assert not list(Path(canvas.mirror(102).root).rglob("*.part"))


def test_a_symlinked_target_is_refused(canvas, tmp_path):
    root = Path(canvas.mirror(101).root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "linked").symlink_to(outside)
    with pytest.raises(CanvasError, match="refused to write outside"):
        canvas.file(course=101, file=501)
    assert list(outside.iterdir()) == []


def test_file_lands_under_linked(canvas):
    stored = canvas.file(course=101, file=503)
    assert stored.path.endswith("101-BIO 500/linked/protocol.pdf")
    assert canvas.file(course=101, file=503).state == "unchanged"
