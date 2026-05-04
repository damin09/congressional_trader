"""Shared fixtures for congressional_trader tests."""
from __future__ import annotations

import sys
from pathlib import Path

# Make the congressional_trader package importable when running pytest from repo root
sys.path.insert(0, str(Path(__file__).parent.parent))
