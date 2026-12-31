"""Fixture with an unrepresentable typed ``main()`` signature (must be skipped)."""

from __future__ import annotations


def main(mapping: dict[str, int], count: int = 1) -> None:
    print(mapping, count)
