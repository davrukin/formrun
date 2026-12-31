"""Fixture that imports argparse and builds a parser but never parses."""

from __future__ import annotations

import argparse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="no_parse_call.py")
    parser.add_argument("--unused", help="Never parsed")
    return parser


if __name__ == "__main__":
    _parser = build_parser()
