"""Startup banner — DELTA wordmark + tagline."""

from __future__ import annotations

_WORDMARK = (
    " ____  _____ _   _____  _    ",
    "|  _ \\| ____| | |_   _|/ \\   ",
    "| | | |  _| | |   | | / _ \\  ",
    "| |_| | |___| |___| |/ ___ \\ ",
    "|____/|_____|_____|_/_/   \\_\\",
)

_TAGLINE = "DELTA — Autonomous Desktop AI Assistant"


def print_banner(quiet: bool = False) -> None:
    """Print the DELTA startup banner. No-op when quiet."""
    if quiet:
        return
    try:
        from rich.console import Console

        console = Console()
        for line in _WORDMARK:
            console.print(line, style="bold bright_blue", highlight=False, markup=False)
        console.print(f"      {_TAGLINE}", style="cyan", highlight=False, markup=False)
        console.print()
    except ImportError:
        for line in _WORDMARK:
            print(line)
        print(f"      {_TAGLINE}")
        print()
