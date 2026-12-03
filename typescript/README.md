# Agentbrowser (TypeScript / Node.js)

TypeScript and Node.js Playwright launcher for Agentbrowser — a managed Firefox runtime built for web search, research automation, and AI agents.

## Installation

```bash
npm install agentbrowser playwright-core
npx agentbrowser fetch
```

## Usage

```ts
import { Agentbrowser, NewContext } from "agentbrowser";

const browser = await Agentbrowser({ headless: true });

// Default page
const page = await browser.newPage();
await page.goto("https://example.com");
console.log(await page.title());

// Additional isolated search context
const ctx = await NewContext(browser, { locale: "en-US" });
const page2 = await ctx.newPage();
await page2.goto("https://example.com");

await browser.close();
```

### Paced Input

```ts
import { Agentbrowser, paced, raw } from "agentbrowser";

const browser = await Agentbrowser({
  headless: true,
  paced_input: {
    mouse: paced(),
    scroll: raw(),
    seed: 1234,
  },
});
```

## Launch Options

| Option | Type | Default | Description |
|---|---|---|---|
| `headless` | `boolean \| "virtual" \| "virtual-gpu"` | `false` | Run headless, or headed on Xvfb / Xorg virtual display on Linux. |
| `os` | `string \| string[]` | host OS | Target desktop OS profile (`"windows"`, `"macos"`, `"linux"`). |
| `locale` | `string \| string[]` | auto | Browser locale(s), e.g. `"en-US"`. |
| `proxy` | `{ server, username?, password?, bypass? }` | `undefined` | Playwright proxy configuration (supports authenticated `socks5://`). |
| `geoip` | `boolean \| string` | `false` | Align timezone, geolocation, and locale with proxy exit IP. |
| `profile_preset` | `boolean` | `false` | Use recorded desktop presets instead of statistical sampling. |
| `paced_input` | `boolean \| object` | `false` | Enable deterministic pointer, scroll, and typing pacing. |
| `canvas_isolation` | `boolean` | auto on OS/GPU mismatch | Enable Firefox `privacy.resistFingerprinting` canvas/WebGL readback isolation. |
| `block_images` | `boolean` | `false` | Block image requests for faster text extraction. |
| `block_webrtc` | `boolean` | `false` | Disable WebRTC. |
| `block_webgl` | `boolean` | `false` | Disable WebGL. |
| `executable_path` | `string` | `undefined` | Path to a locally built Agentbrowser binary. |

## Scripts

```bash
pnpm run build      # Compile TypeScript and copy data assets
pnpm run typecheck  # Run tsc --noEmit
pnpm run check      # Run Biome linter/formatter checks
pnpm test           # Run Vitest unit tests
```
