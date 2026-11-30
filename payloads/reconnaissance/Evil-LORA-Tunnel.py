#!/usr/bin/env python3
"""Open the shared Evil-LORA-Tunnel recorder from the reconnaissance menu."""

from pathlib import Path
import runpy


if __name__ == "__main__":
    recorder = Path(__file__).resolve().parents[1] / "hardware" / "Evil-LORA-Tunnel.py"
    runpy.run_path(str(recorder), run_name="__main__")
