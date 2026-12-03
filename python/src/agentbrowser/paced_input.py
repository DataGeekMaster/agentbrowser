"""
Per-channel paced pointer, keyboard, and scroll input, run by the driver.

    from agentbrowser.paced_input import paced, raw

    Agentbrowser(paced_input=True)                     # paced on every channel
    Agentbrowser(paced_input={
        "mouse": paced(move=my_move),
        "scroll": raw(),
        "settings": {"typing": {"wpm": 70}},
        "seed": 1234,
    })

The browser processes each Playwright call directly as dispatched events
(docs/input-dispatch.md). Input pacing is handled entirely client-side. A channel
(`mouse`, `keyboard`, `scroll`) uses one of:

    paced()     Deterministic timing, pointer trajectories, typing cadence,
                and scroll planning matched to desktop session profiles.
    raw()       Playwright's own calls, unchanged.

`paced(**parts)` replaces any part on its channel with a custom callable while
keeping defaults for the remaining parts (agentbrowser._paced_input_playwright).

`paced_input` may be None / False (every channel raw), True (every channel paced),
or a dict per channel plus optional "seed" and "settings"; omitted channels default
to `paced()`. Nothing about input pacing enters the browser's C++ config.
"""

from typing import Any, Dict, Mapping, NamedTuple, Optional, Tuple, Union

from .input_engine import resolve_settings

CHANNELS = ('mouse', 'keyboard', 'scroll')

# Parts each channel's paced() engine accepts for custom replacement.
CHANNEL_PARTS = {
    'mouse': ('move', 'press', 'point', 'reaches'),
    'keyboard': ('type', 'key'),
    'scroll': ('into_view', 'wheel'),
}

Engine = Dict[str, Any]
PacedInputSetting = Union[None, bool, Mapping[str, Any]]


def raw() -> Engine:
    """Playwright's own dispatch, unmodified."""
    return {'engine': 'raw', 'options': {}}


def paced(**options: Any) -> Engine:
    """
    Configure paced input on a channel. Keyword arguments replace individual parts
    with a custom function called as ``fn(page, *args, default, rng, play)``:

        mouse     move(x, y)  press(button, click_count)  point(box, attempt)
                  reaches(locator, x, y, pressing)
        keyboard  type(text)  key(key)
        scroll    into_view(locator)  wheel(dx, dy)

    ``default(*args)`` invokes the built-in part, ``rng()`` draws from the
    ``paced_input`` seed's stream, and ``play(steps)`` executes an event timeline.
    Timing preferences live under ``paced_input["settings"]``.
    """
    unknown = set(options) - {part for parts in CHANNEL_PARTS.values() for part in parts}
    if unknown:
        raise ValueError(
            f'paced() has no part {sorted(unknown)[0]!r}; the parts are {CHANNEL_PARTS} '
            '(speeds and the like belong in paced_input["settings"])'
        )
    for name, fn in options.items():
        if not callable(fn):
            raise ValueError(f'paced({name}=...) takes the function that replaces the part, got {fn!r}')
    return {'engine': 'paced', 'options': dict(options)}


_IN_BROWSER = (
    'the browser does not pace input natively: pass True, or paced() / raw() '
    'per channel (agentbrowser.paced_input)'
)


def _as_engine(channel: str, value: Any) -> Engine:
    if not isinstance(value, Mapping) or value.get('engine') not in ('paced', 'raw'):
        raise ValueError(f'paced_input["{channel}"]={value!r} is not an engine; {_IN_BROWSER}')
    options = value.get('options') or {}
    if value['engine'] == 'raw':
        if options:
            raise ValueError(f'paced_input["{channel}"]: raw() takes no options')
        return raw()
    engine = paced(**options)
    misplaced = sorted(set(options) - set(CHANNEL_PARTS[channel]))
    if misplaced:
        raise ValueError(
            f'paced_input["{channel}"]: paced({misplaced[0]}=...) is not a {channel} part; '
            f'the {channel} parts are {CHANNEL_PARTS[channel]}'
        )
    return engine


class PacedInput(NamedTuple):
    """A validated ``paced_input`` setting."""

    engines: Dict[str, Engine]
    seed: Optional[int]
    settings: Dict[str, Any]


def normalize(paced_input: PacedInputSetting) -> PacedInput:
    """Resolve engines per channel, optional PRNG seed, and normalized settings."""
    if paced_input is None or paced_input is False:
        return PacedInput({channel: raw() for channel in CHANNELS}, None, {})
    if paced_input is True:
        return PacedInput({channel: paced() for channel in CHANNELS}, None, {})
    if not isinstance(paced_input, Mapping):
        raise ValueError(f'paced_input={paced_input!r}: {_IN_BROWSER}')
    unknown = set(paced_input) - {*CHANNELS, 'seed', 'settings'}
    if unknown:
        raise ValueError(
            f'paced_input has no channel {sorted(unknown)}; '
            f'the channels are {CHANNELS}, plus "seed" and "settings"'
        )
    seed = paced_input.get('seed')
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**32):
        raise ValueError(f'paced_input["seed"] must be an integer in [0, 2**32), got {seed!r}')
    settings = paced_input.get('settings') or {}
    if not isinstance(settings, Mapping):
        raise ValueError(f'paced_input["settings"] must be a settings mapping, got {settings!r}')
    try:
        resolve_settings(dict(settings))
    except KeyError as e:
        raise ValueError(f'paced_input["settings"]: {e.args[0]}') from None
    engines = {channel: _as_engine(channel, paced_input.get(channel, paced())) for channel in CHANNELS}
    return PacedInput(engines, seed, dict(settings))


def attach(
    target: Any, paced_input: PacedInputSetting, os: str, suppress_warnings: Optional[bool] = None
) -> Any:
    """
    Attach ``paced_input`` engines to a Browser or BrowserContext connected
    externally (e.g. via ``connect()``). Launch the server without ``paced_input``;
    ``os`` ('macos', 'windows', or 'linux') specifies the target profile OS.
    """
    from ._paced_input_playwright import attach as attach_engines

    return attach_engines(target, paced_input, os, suppress_warnings=suppress_warnings)


def driven_channels(paced_input: PacedInputSetting) -> Tuple[str, ...]:
    """Return channels of ``paced_input`` driven by the client input engine."""
    engines = normalize(paced_input).engines
    return tuple(channel for channel in CHANNELS if engines[channel]['engine'] != 'raw')
