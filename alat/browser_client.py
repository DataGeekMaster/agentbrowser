#!/usr/bin/env python3
"""Antarmuka Python untuk Agentbrowser (Playwright penuh).

Contoh:
    from browser_client import Agentbrowser
    with Agentbrowser(headless=True) as browser:
        page = browser.new_page()
        page.goto("https://example.com", wait_until="domcontentloaded")
        print(page.title())
"""

import sys
from pathlib import Path

try:
    import agentbrowser  # noqa: F401
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python" / "src"))

from platformdirs import user_data_dir

from agentbrowser.runtime_defaults import (  # noqa: E402
    Agentbrowser,
    AsyncAgentbrowser,
    AsyncNewBrowser,
    AsyncNewContext,
    NewBrowser,
    NewContext,
    launch_options,
    launch_server,
)

DEFAULT_PROFILE_DIR = Path(user_data_dir("agentbrowser", appauthor=False)) / "profile"

__all__ = [
    "Agentbrowser",
    "AsyncAgentbrowser",
    "AsyncNewBrowser",
    "AsyncNewContext",
    "DEFAULT_PROFILE_DIR",
    "NewBrowser",
    "NewContext",
    "launch_options",
    "launch_server",
]
