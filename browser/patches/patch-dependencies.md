# Patch Dependencies

Quick reference for the shared infrastructure patches build on. `scripts/patch.py`
applies every `patches/**/*.patch` in order of file name, so the
`playwright/0-*` and `playwright/1-*` patches go first and the rest follow
alphabetically. Each patch is generated against a tree with every earlier one
applied, and many hunks use an earlier patch's lines as context, so they apply
only in that order. The dependencies below are the ones a patch needs to
compile.

## searchcfg (SearchEnvConfig)

`additions/searchcfg/SearchEnvConfig.hpp` reads the emulation config (`AGENTBROWSER_CONFIG` /
`agentbrowser.cfg`) through `SearchEnvConfig::GetBool()`, `GetString()`, `GetUint32()`
and friends. `GetBool()` is false for an unset key; `GetOptionalBool()` is for
the rare caller that must tell unset from false. `TargetOSFor()` is the one
reading of a `navigator.platform` as an OS. `GetTargetOS()` is the launch's,
for process-wide decisions only (`font-filter-overrides.patch`'s bundled fonts, the
WebRTC host socket's port range in `webrtc-ip-override.patch`); anything a page
can observe asks `NavigatorManager::GetTargetOS()` (`navigator-override.patch`)
for its own context's OS, which is that context's `navigator.platform` when it
set one and the launch's otherwise.
`scripts/copy-additions.sh` copies it into the source tree before any patch
applies. A patch that calls SearchEnvConfig from a directory whose `moz.build` does
not already see `/searchcfg` must add `LOCAL_INCLUDES += ["/searchcfg"]` itself.

Config keys are declared in `settings/properties.json`; a key a patch reads must
be listed there.

### Patches that read config

| Patch | Config keys |
|-------|-------------|
| `audio-context-override.patch` | `AudioContext:sampleRate`, `AudioContext:outputLatency`, `AudioContext:maxChannelCount` |
| `chromeutil.patch` | `debug` |
| `profile-injection.patch` | `navigator.*`, `screen.*`, `window.*` |
| `font-filter-overrides.patch` | `fonts`, `navigator.platform` |
| `font-system-fonts-css2.patch` | `navigator.platform`, `window.devicePixelRatio` |
| `force-default-pointer.patch` | `navigator.maxTouchPoints` |
| `geolocation-override.patch` | `geolocation:*` |
| `locale-override.patch` | `locale:*`, `navigator.language` |
| `media-codec-override.patch` | `media:emulate_codecs` (bypasses `PDMFactory::Supports()` in `MP4Decoder`/`MatroskaDecoder` so `canPlayType()`/`isTypeSupported()` avoid host codec dependency, and answers `decodingInfo()` to match) |
| `media-device-override.patch` | `mediaDevices:*` |
| `native-line-break.patch` | the launch OS via `GetTargetOS()` (no config key) |
| `navigator-override.patch` | `navigator.*` |
| `network-patches.patch` | `headers.*`, `navigator.userAgent` |
| `no-css-animations.patch` | `instantAnimations` |
| `screen-override.patch` | `screen.*` |
| `system-ui-font-override.patch` | `navigator.platform` |
| `timezone-override.patch` | `timezone` |
| `touchscreen-profile-override.patch` | `navigator.maxTouchPoints` |
| `virtual-display-claimed-screen.patch` | `screen.width`, `screen.height`, `screen.avail*` (the X screen reports the claimed screen when it is smaller) |
| `voice-override.patch` | `voices`, `voices:speechd`, `voices:blockIfNotDefined` |
| `webgl-override.patch` | `webGl:*`, `webGl2:*` |
| `webrtc-ip-override.patch` | `webrtc:ipv4`, `webrtc:ipv6`, `navigator.platform` |
| `windows-keyboard.patch` | `input:windowsKeyboard` (launch-wide: the shortcut tables and GTK's key handling are process-level) |
| `zz-stock-cost-parity.patch` | `navigator.hardwareConcurrency`, `navigator.maxTouchPoints`, `screen.*` (re-orders the getters above so stock's work runs first) |

To regenerate the list: `grep -l 'SearchEnvConfig::' patches/*.patch`.

### Includes another patch provides

Some patches call SearchEnvConfig from a file or directory that an earlier patch
already set up, and do not add the include or `LOCAL_INCLUDES` themselves:

| Patch | Relies on |
|-------|-----------|
| `force-default-pointer.patch` | `screen-override.patch` for `SearchEnvConfig.hpp` in `layout/style/nsMediaFeatures.cpp`; `font-filter-overrides.patch` for `/searchcfg` in `layout/style/moz.build` |
| `media-device-override.patch` | `audio-context-override.patch` for `/searchcfg` in `dom/media/moz.build` |
| `system-ui-font-override.patch` | `font-filter-overrides.patch` for `SearchEnvConfig.hpp` in `gfx/thebes/gfxPlatformFontList.cpp` and `/searchcfg` in `gfx/thebes/moz.build` |
| `touchscreen-profile-override.patch` | `navigator-override.patch` for `SearchEnvConfig.hpp` in `dom/base/Navigator.cpp` |
| `font-list-override.patch` | `font-isolation.patch` for `gfxFontGroup::mUserContextId` |
| `timezone-override.patch`, `webrtc-ip-override.patch` | `audio-context-override.patch` for `SearchContextStore.h` in `dom/base/nsGlobalWindowInner.cpp` |
| `font-system-fonts-css2.patch`, `system-ui-font-override.patch`, `webrtc-ip-override.patch`, `zz-stock-cost-parity.patch` | `navigator-override.patch` for `NavigatorManager::GetTargetOS()` |
| `per-context-http-user-agent.patch` | `navigator-override.patch` for `NavigatorManager::GetUserAgent()` (exported as `mozilla/dom/NavigatorManager.h`); `cross-process-storage.patch` for reading the context's value in the parent and worker processes |
| `virtual-display-claimed-screen.patch` | `windows-keyboard.patch` for `/searchcfg` in `widget/gtk/moz.build` |
| `windows-keyboard.patch` | `touchscreen-profile-override.patch` for `/searchcfg` in `dom/events/moz.build` |
| `zz-stock-cost-parity.patch` | `cross-process-storage.patch` for `SearchContextStore::Generation()`; `screen-override.patch` for `ScreenDimensionManager` in `dom/base/nsScreen.cpp` |

## SearchContextStore

Per-context values set from Playwright (WebRTC IP, timezone,
screen, navigator, WebGL, font list, voices, ...) are kept in
`SearchContextStore`, which `cross-process-storage.patch` adds under
`dom/base/` with its cross-process put/get IPC. Every content process reads it:
a context's documents can land in any of them, and only the first document
calls the setter. The same patch provides the guard and removal every setter
uses (`IsSetterOffered`, `MarkSetterUsed`, `RemoveSetter`), and
`window-setter-seal.patch` adds its seal check to `IsSetterOffered`.

`SearchContextStore::UserContextId()` is the one way a patch finds the
context a value is stored under: the principal of the node, document or window
at hand. A browsing context is not used, because a document created by
`document.implementation.createHTMLDocument()` or `DOMParser` has none, while it
shares its creator's principal. A value is stored only under its own context;
nothing writes a fallback copy under context 0.

## Driver input and the page's globals

- `input-coalescing-parity.patch` uses `mJugglerEventId` and the
  `juggler-mouse-event-hit-renderer` ack from `playwright/0-playwright.patch`.
  Its JS half is in `additions/juggler` (`MouseDispatch.sendQueuedMove`,
  `PageHandler.beforeDispatch`), and either half without the other wedges
  every move until the ack deadline.
- `drag-source-events.patch` extends the drag branch that
  `playwright/0-playwright.patch` adds to `nsContentUtils::SynthesizeMouseEvent`.
- `isolated-world-global-order.patch` stands alone. It recognises Juggler as
  the scripted caller (its `resource://gre/modules/juggler/` modules, and the
  sandboxes those modules create, whose location names them) and leaves the
  interfaces it creates undefined on the page's window until the page uses
  them. It edits `Codegen.py` (the window Xray's resolve on the window), so
  every generated binding rebuilds, and `BindingUtils.h`
  (`DoGetOrCreateDOMReflector`), which most of `dom/` includes.

## WebRTC behind a proxy

`webrtc-socks5-udp.patch` builds on two earlier patches and uses their lines as
context:

- `webrtc-proxy-local-network.patch` keeps UDP host sockets behind a proxy and
  limits them to the local network (`NrSocketBase::RefusesDestination`). The
  new patch adds `NrUdpRelaySocket`, which sends the rest through a SOCKS5 UDP
  ASSOCIATE relay on the tab's proxy, and makes a refused destination fail at
  once instead of being dropped silently.
- `webrtc-ip-override.patch` rewrites candidate, SDP and `getStats()` addresses
  to `webrtc:ipv4`/`ipv6`; it makes up host candidates when none reached the
  page, never a srflx. It also decides whether a page is behind a proxy
  (`ShouldForceProxy`): Juggler records each proxy it sets, which decides for a
  document with no HTTP channel, so a direct launch stays direct and a proxied
  one never gathers around its proxy. The new patch keeps a srflx or
  relay address gathered through the proxy as it is, because a page's own STUN
  server already saw that address. Behind an HTTP proxy, or a SOCKS5 proxy that
  refuses UDP, no srflx surfaces: the page reads a machine whose UDP is
  blocked, not one that made a STUN answer up.

ICE sockets live in the socket process, and proxies are resolved in the
parent. The patch adds an optional `LoadInfoArgs` to the existing
`PProxyConfigLookup` constructor (`netwerk/ipc`), so the parent resolves the
proxy with the tab's load info, as it does for the tab's own loads. Juggler's
per-context proxy filter then picks that context's proxy. The SOCKS5 control
connection (`WebrtcUdpAssociation`) runs in the socket process, so the relay
sees the control connection and the datagrams come from the same address.

## Backports

These patches carry upstream Firefox changes that `browser/upstream.sh`'s
version does not have yet. Drop each one when the Firefox it moves to ships
the change.

None at present. Firefox 159 ships the startup import of the bundled OneCRL
list ([Bug 2084311](https://bugzilla.mozilla.org/show_bug.cgi?id=2084311)),
which `remote-security-settings.patch` carried for 158.0.1.

## Playwright

Everything else is written against a tree that already has
`playwright/0-playwright.patch` and `playwright/1-runtime-compat.patch` applied.
