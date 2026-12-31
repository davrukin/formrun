"""Unit tests for terminal path-drop decoding helpers."""

from __future__ import annotations

from pathlib import Path

from formrun.form import decode_file_url, describe_path_existence, parse_dropped_paths


def test_decode_file_url() -> None:
    assert decode_file_url("file:///Users/me/My%20File.txt") == "/Users/me/My File.txt"
    assert (
        decode_file_url("file://localhost/tmp/dir%20name/a%27b.txt")
        == "/tmp/dir name/a'b.txt"
    )
    assert decode_file_url("/plain/path.txt") == "/plain/path.txt"
    assert decode_file_url("https://example.com/file.txt") == "https://example.com/file.txt"


def test_parse_dropped_paths_terminal_app_escaped() -> None:
    raw = r"/Users/me/My\ Folder/file\ 1.txt "
    assert parse_dropped_paths(raw) == ["/Users/me/My Folder/file 1.txt"]

    two = r"/Users/me/dir\ a/file\ 1.txt /Users/me/dir\ b/file\ 2.txt "
    assert parse_dropped_paths(two) == [
        "/Users/me/dir a/file 1.txt",
        "/Users/me/dir b/file 2.txt",
    ]


def test_parse_dropped_paths_quoted_styles() -> None:
    single = "'/Users/me/one file.txt' '/Users/me/two file.txt'"
    assert parse_dropped_paths(single) == [
        "/Users/me/one file.txt",
        "/Users/me/two file.txt",
    ]
    double = '"/Users/me/file \'1\'.txt" "/Users/me/file 2.txt"'
    assert parse_dropped_paths(double) == [
        "/Users/me/file '1'.txt",
        "/Users/me/file 2.txt",
    ]


def test_parse_dropped_paths_file_urls_and_newlines() -> None:
    pasted = "file:///tmp/first%20file.txt\nfile://localhost/tmp/second%20file.txt\n"
    assert parse_dropped_paths(pasted) == [
        "/tmp/first file.txt",
        "/tmp/second file.txt",
    ]


def test_parse_dropped_paths_empty_or_malformed() -> None:
    assert parse_dropped_paths("") is None
    assert parse_dropped_paths("   \n\t  ") is None
    assert parse_dropped_paths("'/unterminated/quote path.txt") is None


def test_describe_path_existence(tmp_path: Path) -> None:
    f = tmp_path / "exists.txt"
    f.write_text("hi", encoding="utf-8")
    d = tmp_path / "subdir"
    d.mkdir()
    missing = tmp_path / "not_there.txt"

    assert describe_path_existence(str(f)) == (True, "Exists (file)")
    assert describe_path_existence(str(d)) == (True, "Exists (directory)")
    assert describe_path_existence(str(missing)) == (False, "Does not exist yet")
