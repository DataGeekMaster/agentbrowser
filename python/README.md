# Agentbrowser (Python)

Python Playwright launcher and CLI for Agentbrowser — a managed Firefox runtime built for web search, research automation, and AI agents.

## Installation

```bash
pip install "agentbrowser[geoip] @ git+https://github.com/DataGeekMaster/agentbrowser.git#subdirectory=python"
agentbrowser fetch
```

## Usage

### Synchronous API

```python
from agentbrowser.sync_api import Agentbrowser

with Agentbrowser(headless=True) as browser:
    page = browser.new_page()
    page.goto("https://example.com")
    print(page.title())
```

### Asynchronous API

```python
import asyncio
from agentbrowser.async_api import AsyncAgentbrowser

async def main():
    async with AsyncAgentbrowser(headless=True) as browser:
        page = await browser.new_page()
        await page.goto("https://example.com")
        print(await page.title())

asyncio.run(main())
```

### Multiple Independent Contexts

Use `NewContext()` to run multiple isolated search sessions inside a single browser instance:

```python
from agentbrowser.sync_api import Agentbrowser, NewContext

with Agentbrowser(headless=True) as browser:
    ctx_a = NewContext(browser, locale="en-US")
    ctx_b = NewContext(browser, locale="de-DE")
    p1 = ctx_a.new_page()
    p2 = ctx_b.new_page()
    p1.goto("https://example.com")
    p2.goto("https://example.com")
```

## Launch Options

| Option | Type | Default | Description |
|---|---|---|---|
| `headless` | `bool \| "virtual" \| "virtual-gpu"` | `False` | Run headless, or headed on Xvfb / Xorg virtual display on Linux. |
| `os` | `str \| list[str]` | host OS | Target desktop OS profile (`"windows"`, `"macos"`, `"linux"`). |
| `locale` | `str \| list[str]` | auto | Browser locale(s), e.g. `"en-US"`. |
| `proxy` | `dict` | `None` | Playwright proxy dict (`server`, `username`, `password`, `bypass`). Supports authenticated `socks5://`. |
| `geoip` | `bool \| str` | `False` | Align timezone, geolocation, and locale with proxy exit IP (or explicit IP string). |
| `profile_preset` | `bool` | `False` | Use recorded desktop presets instead of statistical profile sampling. |
| `paced_input` | `bool \| dict` | `False` | Enable deterministic pointer, scroll, and typing pacing (`paced()` / `raw()`). |
| `canvas_isolation` | `bool` | auto on OS/GPU mismatch | Enable Firefox `privacy.resistFingerprinting` canvas/WebGL readback isolation. |
| `block_images` | `bool` | `False` | Block image requests to reduce bandwidth during text search. |
| `block_webrtc` | `bool` | `False` | Disable WebRTC in the browser session. |
| `block_webgl` | `bool` | `False` | Disable WebGL in the browser session. |
| `executable_path` | `str` | `None` | Path to a locally built Agentbrowser binary. |

## CLI Commands

```bash
agentbrowser fetch       # Download and install the paired browser build
agentbrowser list        # List installed browser builds
agentbrowser set <ver>   # Switch active browser build
agentbrowser remove      # Remove installed browser builds
agentbrowser server      # Start a Playwright WebSocket server
```
