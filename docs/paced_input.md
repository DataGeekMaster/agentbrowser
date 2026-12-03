# Driver-side paced input

The browser does not pace or synthesize input trajectories on its own. Each
Juggler input command Playwright sends becomes one native-shaped event matching
the target OS ([input-dispatch.md](input-dispatch.md) describes each shape per
OS), and the browser adds no paths, pacing, splitting, or randomness of its own.
Pointer paths, dwell delays, typing cadence, and notched wheel scroll steps are
planned in the driver process and sent as standard Playwright calls.

Keeping these two responsibilities separate ensures single events match native
OS event properties while custom or external input drivers never receive a
second layer of unexpected browser delays on top of their own timing.

## Pacing engines

`paced_input` is a launch option in both the Python and TypeScript launchers.
Each channel (`mouse`, `keyboard`, `scroll`) runs an engine in the driver process:

```python
from agentbrowser.paced_input import paced, raw

paced_input = {"mouse": paced(), "scroll": raw(), "seed": 1234, "settings": {"typing": {"wpm": 70}}}
```

- `paced()` uses Agentbrowser's built-in deterministic pacing engine
  (`input_engine`), calibrated for desktop interaction profiles on each OS
  ([`ci/tribal-rules.yml`](../ci/tribal-rules.yml), the `paced_input-*` rules).
  It plans timing for the launched browser's target OS, because input semantics
  belong to the browser instance rather than individual contexts. Python and
  TypeScript use identical algorithms so a given `seed` plans the same sequence
  in both runtimes.
- `paced(**parts)` replaces one or more parts (`move`, `press`, `point`,
  `reaches`, `into_view`, `wheel`, `type`, `key`) with a custom function while
  keeping defaults for the rest; see the README's "Replacing a part" section for
  the callback signatures.
- `raw()` dispatches Playwright's own calls without extra pacing.
- `paced_input=True` enables `paced()` on every channel, and omitted channels in a
  dict default to `paced()`. `paced_input=None` or `False` (the default) uses
  `raw()` everywhere.
- `settings` configures mouse, scroll, and typing parameters (`speed_factor`,
  `overshoot`, `dwell_ms`, `hold_ms`, `wpm`, `mistake_rate`, `pause_rate`,
  `device`, `step_px`, `variation`), validated before launch. A given `seed`
  derives a consistent per-session parameter profile via
  `input_engine.profile_from_seed(seed, settings, os)`. Agentbrowser targets a
  mouse pointer device by default unless `settings["scroll"]["device"]` selects
  `"trackpad"`.
- Nothing about `paced_input` enters the browser's C++ config layer. Earlier
  placeholder config keys remain marked `removed` in
  `browser/settings/properties.json`.

The driver engine owns timing and motion: pointer paths, pre-press dwell,
hold duration, inter-key intervals, Shift modifier lead/trail timing, and scroll
segmentation into wheel steps. The browser owns individual event geometry and
properties (`deltaMode`, `wheelDelta`, move coalescing, fractional coordinates),
which external callers cannot construct directly
([`paced_input-timing-is-the-engine-and-shape-is-the-browser`](../ci/tribal-rules.yml)).

The engines wrap Playwright's input methods on the client
(`python/src/agentbrowser/_paced_input_playwright.py` and
`typescript/src/_paced_input_playwright.ts`). Each page receives an
`input_engine.Actions` instance whose host dispatches events through Playwright's
input API. On a `raw()` channel, parts forward directly to Playwright (`mouse.move`
sends one move and `scroll_into_view_if_needed` uses Playwright scrolling). No
injected helper code ever executes in page content; the browser guard test is
`browser/tests/playwright/patches/paced-input.py`.

A paced click uses `input_engine`'s click flow rather than Playwright's: it
scrolls the target into view step by step while waiting for each wheel event to
settle, picks a point inside the visible region, moves there, waits the planned
dwell time, and presses and holds in place. Playwright's built-in click issues an
extra synthetic move right before pressing, which the browser would count toward
multi-click spacing ([Click count](input-dispatch.md#click-count)). Before
pressing, `input_engine` runs a read-only hit test in the page's isolated world
to confirm the element is enabled and unobstructed at `(x, y)`. Covered or
unready coordinates trigger re-aiming under Playwright's retry schedule until the
call times out with a descriptive `TimeoutError`. `trial=True` delegates directly
to Playwright, and `force=True` skips the hit test.

## Seeds

`seed` (an integer in `[0, 2^32)`) initializes one Mulberry32 PRNG stream for the
browser via `input_engine.make_rng(seed)`, shared across pages and channels so two
pages do not repeat identical trajectories. Both Python and TypeScript are tested
against the reference timeline in `browser/tests/paced_input/sequence.json`. When
`seed` is omitted, each launch draws a fresh random seed.

## Single-command timing inside the browser

A few individual commands still apply brief intra-command timing in Juggler so a
single high-level API call emits valid event sequences rather than zero-ms
overlapping transitions:

- **Paste.** `fill()` and `keyboard.insert_text()` send `Page.insertText`, which
  Juggler executes as Ctrl+V (Cmd+V on macOS) wrapped around Firefox's built-in
  paste. The modifier leads V by ~60 ms, V is held ~116 ms, and the modifier
  releases ~40 ms later.
- **Shifted characters.** `keyboard.press("A")` or typing `!` holds Shift around
  the key with the same lead and trail timing.
- **Cancelled paste fallback.** If page script cancels the paste shortcut, the
  text is typed key by key using realistic inter-key intervals.

These apply to raw Playwright calls; when the driver engine already holds Shift,
Juggler omits duplicate Shift events. Intra-command delays are sampled from
`input/InputTiming.js` using the distributions cited in
[`input-dispatch.md`](input-dispatch.md) and never pace one Playwright command
against the next. Mouse moves are also throttled at >= 8 ms (125 Hz polling rate),
which is transparent to any driver emitting moves at 8 ms or slower.
