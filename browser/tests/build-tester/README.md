# Agentbrowser Build Tester

Tests a raw Agentbrowser binary (Firefox) directly against the same browser compatibility and isolation checks used in the service tests. Use this to validate a binary before packaging/releasing — it bypasses the Python package entirely.

## Prerequisites

- Python 3.10+ (what `python/` requires)
- Node.js (for building the TypeScript checks bundle via `esbuild`)

## Setup

```bash
# Install npm deps (once — needed to build the checks bundle)
npm install

# Install Python deps
pip install -r requirements.txt   # installs -e ../../../python, this tree's package
```

## Usage

```bash
python scripts/run_tests.py <binary_path> [options]
```

**Example:**
```bash
python scripts/run_tests.py /path/to/agentbrowser-bin/agentbrowser
```

`./run_tests.sh <binary_path> [options]` does the setup for you: it installs the
npm dependencies and creates `.venv/` with this tree's `python/` package on first
run, then calls `run_tests.py`. It forwards every option below except `--json`.

In CI the suite runs through `python3 -m ci.run_build_tester --binary <path>`
from the repository root (see [`ci/README.md`](../../../ci/README.md)).

## Options

```
  binary_path           Path to the Agentbrowser (Firefox) binary
  --profile-count N     Number of profiles to test (1-8, default: 8)
  --secret KEY          HMAC signing key for certificate
  --save-cert PATH      Save certificate text to a file
  --no-cert             Skip certificate generation
  --json PATH           Write the full machine-readable result tree to PATH
```

## What It Tests

8 profiles total, run in two phases:

**Per-context phase (6 profiles)** — 3 macOS + 3 Linux profiles open simultaneously in a single browser instance, each with an isolated environment profile applied via `addInitScript`. Tests that profiles are unique and don't leak between contexts.

**Global phase (2 profiles)** — 1 macOS + 1 Linux profile launched with environment config passed via the `AGENTBROWSER_CONFIG` environment variable. Tests that browser-level profile configuration works correctly.

Each profile is scored across:

| Category | What it checks |
|---|---|
| Automation Detection | Clean page execution environment (no injected driver globals) |
| JS Engine | V8 vs SpiderMonkey signals |
| Property Consistency | Consistent property definitions and descriptors |
| Firefox APIs | Firefox-specific API presence |
| Cross-Signal | Consistency across navigator, screen, etc. |
| CSS Media | CSS media query and system style metrics |
| Canvas Consistency | Canvas output is deterministic across renders |
| WebGL Render | WebGL rendering hash |
| Audio Integrity | AudioContext output baseline |
| Font Platform | OS-consistent font availability |
| Speech Voices | Voice list matches declared OS |
| WebRTC | IP configuration (test IP configured) |
| Stability | Profile metrics stable over time |
| Headless Detection | Standard graphical runtime configuration |
| Match Results | Configured values actually appear in page |

A profile's grade is the share of its checks that pass: **A** 95% or more,
**B** 85%, **C** 75%, otherwise **F** (`scripts/grading.py`, shared with the
service tests).

## How It Differs from the Service Tests

| | Build Tester | Service Tests |
|---|---|---|
| Entry point | Raw binary path | `pip install agentbrowser` |
| Profile injection | Manual (`generate_context_profile` + init script) | Via `AsyncNewContext` API |
| Global mode | Yes (`AGENTBROWSER_CONFIG` env var) | No |
| Match validation | Yes (checks configured values match page) | No |
| Proxy support | No | Yes |
| Profile count | 8 (6 per-context + 2 global) | 6 (per-context only) |

## The Checks Bundle

`scripts/checks-bundle.js` is a compiled artifact built from the TypeScript sources in `src/`. A run rebuilds it whenever it is missing or older than any of them, so an edited check always takes effect.

Source files:
- `src/lib/checks/index.ts` — entry point
- `src/lib/checks/core.ts` — execution environment, JS engine, property consistency, etc.
- `src/lib/checks/extended.ts` — canvas, WebGL, fonts, audio, etc.
- `src/lib/checks/workers.ts` — worker thread consistency
- `src/lib/checks/collectors.ts` — environment telemetry collectors (hashes, WebRTC, stability)
