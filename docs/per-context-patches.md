# Per-context profile patches

`AGENTBROWSER_CONFIG` sets one profile for the whole browser. The per-context patches
let each Playwright context carry its own, so one Agentbrowser process can run many
independent sessions. The launchers use them through `NewContext()`
([Python](../python/README.md#one-browser-many-sessions),
[TypeScript](../typescript/README.md#one-browser-many-contexts)); this page is
for people working on the patches or driving the browser without a launcher.

## The setters

Each per-context patch adds a function to `window`. A setter stores its value
for the calling window's context, and is gone before any page script runs
(`window-setter-seal.patch`).

| Function | Patch | What a page sees |
|---|---|---|
| `setTimezone(tz)` | `timezone-override.patch` | `Date`, `Intl.DateTimeFormat` and every other time API |
| `setScreenDimensions(w, h)` | `screen-override.patch` | `screen.width`, `screen.height`, matching CSS media features |
| `setScreenColorDepth(depth)` | `screen-override.patch` | `screen.colorDepth` |
| `setNavigatorPlatform(platform)` | `navigator-override.patch` | `navigator.platform` |
| `setNavigatorOscpu(oscpu)` | `navigator-override.patch` | `navigator.oscpu` |
| `setNavigatorHardwareConcurrency(cores)` | `navigator-override.patch` | `navigator.hardwareConcurrency` |
| `setNavigatorAppVersion(appVersion)` | `navigator-override.patch` | `navigator.appVersion`, in workers too |
| `setNavigatorUserAgent(ua)` | `navigator-override.patch` | `navigator.userAgent`, in workers too |
| `setWebRTCIPv4(ip)` | `webrtc-ip-override.patch` | ICE candidates, SDP, `getStats()` |
| `setWebRTCIPv6(ip)` | `webrtc-ip-override.patch` | The same, for IPv6 |
| `setWebGLVendor(vendor)` | `webgl-override.patch` | `UNMASKED_VENDOR_WEBGL` |
| `setWebGLRenderer(renderer)` | `webgl-override.patch` | `UNMASKED_RENDERER_WEBGL` |
| `setFontList(fonts)` | `font-list-override.patch` | Which fonts exist (comma-separated, case-insensitive) |
| `setSpeechVoices(voices)` | `speech-voices-override.patch` | `speechSynthesis.getVoices()` (comma-separated names, or a JSON `{"speechd": grid}` for a Linux profile) |

Supporting patches, with no setter of their own:

| Patch | Provides |
|---|---|
| `font-isolation.patch` | The context id on each font group |
| `cross-process-storage.patch` | `SearchContextStore`, the per-context store, with the IPC that makes a value set in one process readable in every other, and the guard and removal every setter uses |

There is no canvas pixel noise, no audio noise and no glyph-spacing noise: each
produces output a standard build does not ([`ci/tribal-rules.yml`](../ci/tribal-rules.yml)). A
browser launched with `canvas_isolation=True` returns random canvas readback, as
`privacy.resistFingerprinting` does, for every context.

## Using the setters

Call them from `addInitScript`, which runs before page scripts on every new
page, frame and navigation. The `typeof` guards keep the script harmless on a
build without the patches.

```javascript
import { firefox } from "playwright-core";

const browser = await firefox.launch({ executablePath: "/path/to/agentbrowser-bin" });
const context = await browser.newContext();
await context.addInitScript((v) => {
  const w = window;
  if (typeof w.setTimezone === "function") w.setTimezone(v.timezone);
  if (typeof w.setScreenDimensions === "function") w.setScreenDimensions(v.width, v.height);
  if (typeof w.setNavigatorPlatform === "function") w.setNavigatorPlatform(v.platform);
  if (typeof w.setWebRTCIPv4 === "function") w.setWebRTCIPv4(v.webrtcIp);
}, {
  timezone: "America/New_York",
  width: 1920,
  height: 1080,
  platform: "Win32",
  webrtcIp: "203.0.113.1",
});
const page = await context.newPage();
await page.goto("https://example.com");
await browser.close();
```

Values set this way must still describe one consistent machine. The launchers'
`generate_context_profile()` (`browser_profiles.py`) draws them together and
builds this script; prefer it to hand-picked values.

## Architecture

### Storage

All setters share `SearchContextStore`, a mutex-protected key-value store
keyed by `userContextId` (each Playwright context is a Firefox container with
its own id).

| Step | Write path |
|---|---|
| 1 | The setter resolves `userContextId` from the window's `BrowsingContext`. |
| 2 | The value goes into the in-process cache. |
| 3 | It is also written as a pref with the `agentbrowser.ctx.` prefix (every type serialized as a string). |
| 4 | In a content process, it is sent to the parent with sync IPC (`SendSearchContextPut`). |
| 5 | Navigator, screen, timezone and WebGL also store it under id 0, for workers that cannot resolve their context. Fonts, voices and WebRTC do not. |

| Tier | Read path |
|---|---|
| 1 | The in-process cache |
| 2 | Firefox prefs, which Firefox syncs to every content process (main thread only) |

Off the main thread (workers, HarfBuzz, the compositor) only tier 1 is read;
the main thread keeps it a mirror of every `agentbrowser.ctx.` pref. There is no
read from the parent: a put reaches the parent synchronously, and the pref
update it sends each content process is queued ahead of any later document
load there, so a document never needs it. Asking the parent cost the first
read of each unset key 16-54 ms, which page timing can observe.

Getters a page can call in a loop (navigator, screen, timezone, WebGL vendor
and renderer) read through `GetUint`, `GetBool` and `GetString`
taking a prefix literal and the id (`"nav_hwc_", id`). Each thread memoizes
those answers, keyed by prefix and id, until any write in the process bumps a
generation counter, so a repeat read builds no key and takes no lock and costs
what the stock getter does.

### Cross-process storage

`cross-process-storage.patch` adds a sync message to `PContent.ipdl`,
`SearchContextPut`. The parent accepts only pref names starting with
`agentbrowser.ctx.`. Put is synchronous so the value is in the
parent before any worker process starts. The patch also adds `agentbrowser.ctx.` to
`sDynamicPrefOverrideList` in `Preferences.cpp`, because Firefox otherwise
strips dynamically created string prefs from content processes.

Files: `dom/base/SearchContextStore.cpp/h`, `ContentParent.cpp/h`,
`PContent.ipdl`, `ipc/ipdl/sync-messages.ini`, `modules/libpref/Preferences.cpp`.

### Setter guard and removal

Every setter uses the same three `SearchContextStore` helpers:

| Helper | Used by | Does |
|---|---|---|
| `IsSetterOffered` | The setter's WebIDL `Func=` guard | False once the window is sealed or the context has used the setter |
| `MarkSetterUsed` | The setter, or its manager's `Set*` | Records the use in the shared store, so later documents of the context, in any process, are never offered it |
| `RemoveSetter` | The setter, after it runs | Deletes the name from the calling global |

### Context resolution and lookup order

Windows resolve the id from `BrowsingContext`, which exists before the
DocShell or Document attributes are populated:

```cpp
if (BrowsingContext* bc = win->GetBrowsingContext()) {
  userContextId = bc->OriginAttributesRef().mUserContextId;
}
```

Workers use `WorkerPrivate::GetOriginAttributes()`. A configured getter checks the
per-context value first, then `AGENTBROWSER_CONFIG` through `SearchEnvConfig`, then the
host value.

### Prefs that make it work

[`browser/settings/agentbrowser.cfg`](../browser/settings/agentbrowser.cfg):

| Pref | Why |
|---|---|
| `fission.autostart = true` | Disabled Fission breaks stock process isolation; cross-process storage makes per-context values work with it |
| `fission.webContentIsolationStrategy = 0` | Cross-site iframes stay in their parent's process. Set by Juggler when a driver is attached; otherwise Firefox's default |

`dom.ipc.processCount` and `dom.ipc.processPrelaunch.enabled` are not overridden: a prelaunched process takes its context's values like any other (measured 2026-10-26, 3 contexts x 3 rounds).

## Patch details

| Patch | Hooks | Notes |
|---|---|---|
| `timezone-override.patch` | SpiderMonkey `DateTimeInfo` per realm (`JS::SetRealmTimeZoneOverride`), `nsGlobalWindowOuter::SetNewDocument`, `WorkerPrivate::GetOrCreateGlobalScope` | The only patch inside SpiderMonkey. Re-applied on navigation and in dedicated, shared and service workers; also sets a process-wide override. Invalid IDs throw `TypeError`. |
| `screen-override.patch` | `nsScreen::GetRect`, `nsDeviceContext`, `nsMediaFeatures.cpp` | CSS `device-width` and `color` agree with `screen.*`. |
| `navigator-override.patch` | `Navigator::GetPlatform`, `GetOscpu`, `HardwareConcurrency`, `GetUserAgent`, `GetAppVersion`; the `WorkerNavigator` versions of platform, cores, UA and appVersion | Falls back to `navigator.*` in `AGENTBROWSER_CONFIG`. |
| `webrtc-ip-override.patch` | `SanitizeSDPForIPLeak`, `CandidateReady`, candidate `.address`/`.relatedAddress`, `getStats()`, `UpdateDefaultCandidate`, `NrSocketBase::CreateSocket` | Forces `default_address_only` while enabled; loopback, link-local and private addresses are left alone. UDP candidate ports come from the ephemeral range of the profile's OS (`SearchEnvConfig::TargetEphemeralPorts()`), so a Windows profile on Linux uses a Windows port range. |
| `webgl-override.patch` | `ClientWebGLContext::GetParameter` | Per context: vendor and renderer. Global only (`AGENTBROWSER_CONFIG`): parameters, extensions, shader precision. Works from `OffscreenCanvas` in workers. |
| `font-list-override.patch` | `gfxPlatformFontList::FindAndAddFamiliesLocked` | A thread-local context id, set by an RAII guard in `FontFaceSet::Check/Load` and `gfxFontGroup::EnsureFontList`, avoids changing ~50 signatures. The list is in the shared store, so it holds in every content process. An `OffscreenCanvas` in a worker takes the worker's context (`font-isolation.patch`); other worker lookups are not filtered. |
| `speech-voices-override.patch` | `SpeechSynthesis::GetVoices` | Filters the real list by name; a listed voice that is not installed is left out. |

Global-only patches (no setter) read `AGENTBROWSER_CONFIG` at startup:

| Patch | Config keys | Effect |
|---|---|---|
| `geolocation-override.patch` | `geolocation:latitude`, `geolocation:longitude`, `geolocation:accuracy` | Returns these coordinates and grants the permission. Per context, use Playwright's `geolocation` option. |
| `locale-override.patch` | `locale:*`, `navigator.language` | `navigator.language`, `Accept-Language`, `Intl`, the OS locale. |
| `force-default-pointer.patch` | `navigator.maxTouchPoints` | CSS `pointer` reports a fine pointer on desktop. |

Every patch that reads `AGENTBROWSER_CONFIG` is listed in
[`browser/patches/patch-dependencies.md`](../browser/patches/patch-dependencies.md).

## Build notes

| Topic | Rule |
|---|---|
| `SOURCES` vs `UNIFIED_SOURCES` | Manager `.cpp` files go in `SOURCES`, because unified builds that include `SearchContextStore.h` hit `mozilla::dom::mozilla::dom::`. `SearchContextStore.cpp` and `TimezoneManager.cpp` compile unified. |
| `EXPORTS` | Each patch adds its own `EXPORTS.mozilla.dom += [...]` next to its `SOURCES`, to avoid conflicts in the sorted list. |
| WebIDL | Each setter has its own `partial interface Window` block. |

## Where the launcher's values come from

`NewBrowser` puts one profile in `AGENTBROWSER_CONFIG`; `NewContext` builds a
per-context init script. The bundled statistical profile sampler
(`profile_sampler/`) draws both by default.
`profile_preset=True` (or `preset=` for `NewContext`) opts into recorded
real-device presets instead:

| Bundle | Firefox | Presets (macOS / Windows / Linux) |
|---|---|---|
| `profile-presets-v150.json` | 149 and newer (`PRESETS_V150_MIN_FF`) | 285 (58 / 168 / 59) |
| `profile-presets.json` | older | 113 (25 / 71 / 17) |

The User-Agent's version is rewritten to the running browser's.

| Value | Source |
|---|---|
| UA, platform, cores, oscpu | Bundled sampler or the preset; UA version set to the browser's |
| Screen, color depth | Bundled sampler or the preset |
| WebGL | One GPU from the recorded Firefox distribution on that OS, weighted by its share and checked against the machine (`coherence.gpu_fits_machine()`); `webgl_for_gpu()` adds its parameters, extensions and shader precisions |
| Fonts | `_generate_random_font_subset()`: one OS-version base plus measured additions ([FONTS.md](FONTS.md)); never from presets |
| Voices | `draw_voice_config()`, from `voice-manifests.json`, seeded by the profile; never from presets. A Linux profile's voices come from the same Ubuntu release as its fonts, sent as a `voices:speechd` grid (languages x variants) that `SearchEnvConfig::ExpandSpeechdGrid` expands: ~14000 voice objects do not fit in the environment. macOS uses the list measured on macOS 27 with its system voice default; Windows its OneCore packs |
| Timezone | The preset, or `timezone` in `AGENTBROWSER_CONFIG` (from geoip); with a proxy, `NewContext` looks it up from the exit IP |
| WebRTC IP | `NewContext`'s `webrtc_ip` or the proxy's exit IP, to the IPv4 or IPv6 setter; an invalid address raises `InvalidIP` |
| Geolocation | The `geolocation` argument, via Playwright |

## Known limitations

These patches control what APIs report. They cannot change how the host OS
renders, so some signals still reflect the real OS:

| Signal | Why |
|---|---|
| Text rendering | Core Text, DirectWrite and FreeType rasterize the same font differently, which shows in canvas hashes |
| GPU rasterization | Canvas and WebGL output carry the host GPU driver's rasterization |
| System colors | `AccentColor` and system colors differ by OS and desktop |
| Shader precision behaviour | Actual precision follows the real driver even when the reported formats are configured |

Run each profile on the OS it targets. The per-context patches give each
context an independent session profile on the same OS, not a different OS. Where that is
not possible, launch with `canvas_isolation=True`: canvas and WebGL readback then
return random data, which covers the two rasterization rows above. A browser
launched without it gives its contexts the host's OS and GPU, and `NewContext`
raises for another OS or GPU.

The settings that make a Windows profile on another host behave as Windows
([HOST-PARITY.md](HOST-PARITY.md): CRT math, keyboard, behaviour prefs,
scrollbars) are prefs and launch config, not per-context setters. They follow
the OS the browser was launched with: every context on a browser launched as
Windows gets them, and no context on a browser launched as another OS does.
`NewContext` does not refuse the mix, since a launch without `os` draws its OS
and the refusal would depend on the draw.
