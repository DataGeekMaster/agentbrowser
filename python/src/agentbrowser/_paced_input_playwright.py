"""
Client-side paced input adapter for Playwright pages.

Each page of a Browser or BrowserContext with ``paced_input`` enabled receives
an ``input_engine.Actions`` instance that plans pointer curves, typing cadence,
and scroll adjustments using Playwright's own input calls so pages observe
standard trusted events.
"""

from __future__ import annotations

import asyncio
import inspect
import secrets
import time
from contextvars import ContextVar
from functools import wraps
from typing import Any, Callable, Dict, Generator, Mapping, Optional, Tuple

from playwright._impl._errors import TimeoutError as PlaywrightTimeoutError

from ._warnings import ConfigWarning
from .driver_defaults import FILL_NEEDS_CLICK
from .input_engine import HIT_TEST_JS, Actions, Missed, make_rng, profile_from_seed, run_async, run_sync
from .paced_input import PacedInput, normalize

Flow = Generator[Any, Any, Any]

# True while a caller-supplied override part runs: its Playwright calls pass straight through.
_IN_PART = ContextVar('agentbrowser_paced_in_part', default=False)
# Timeout of the action running in this task, for host page queries.
_TIMEOUT: ContextVar[Optional[float]] = ContextVar('agentbrowser_paced_timeout', default=None)

_SETUP = '_agentbrowser_paced'
_ACTIONS = '_agentbrowser_actions'
_ROUTED_FRAMES = '_agentbrowser_paced_routed'

_VIEWPORT = '() => [innerWidth, innerHeight]'
_FRAME_ORIGIN = 'e => { if (window === window.top) return null; const r = e.getBoundingClientRect(); return [r.x, r.y]; }'


class _Host:
    """Host bridge adapting input_engine actions onto one Playwright page."""

    def __init__(self, page: Any, is_async: bool) -> None:
        self.page = page
        self.is_async = is_async
        mouse, keyboard = page.mouse, page.keyboard
        self.raw_move, self._down, self._up, self._wheel = mouse.move, mouse.down, mouse.up, mouse.wheel
        self._key_down, self._key_up, self._insert_text = keyboard.down, keyboard.up, keyboard.insert_text

    def run(self, flow: Flow) -> Any:
        return run_async(flow) if self.is_async else run_sync(flow)

    def move(self, x: float, y: float) -> Any:
        return self.raw_move(x, y)

    def click(self, button: str, click_count: int, hold_ms: float) -> Any:
        return self.run(self._click(button, click_count, hold_ms))

    def _click(self, button: str, click_count: int, hold_ms: float) -> Flow:
        yield self._down(button=button, click_count=click_count)
        yield self.sleep(hold_ms)
        yield self._up(button=button, click_count=click_count)

    def down(self, button: str) -> Any:
        return self._down(button=button)

    def up(self, button: str) -> Any:
        return self._up(button=button)

    def wheel(self, dx: float, dy: float) -> Any:
        return self._wheel(dx, dy)

    def key_down(self, key: str) -> Any:
        return self._key_down(key)

    def key_up(self, key: str) -> Any:
        return self._key_up(key)

    def insert_text(self, text: str) -> Any:
        return self._insert_text(text)

    def evaluate(self, target: Any, fn: str, arg: Any) -> Any:
        return target.evaluate(fn, arg, timeout=_TIMEOUT.get())

    def offset(self, target: Any) -> Any:
        return self.run(self._offset(target))

    def _offset(self, target: Any) -> Flow:
        timeout = _TIMEOUT.get()
        origin = yield target.evaluate(_FRAME_ORIGIN, timeout=timeout)
        if origin is None:
            return (0, 0)
        box = yield target.bounding_box(timeout=timeout)
        return None if box is None else (box['x'] - origin[0], box['y'] - origin[1])

    def viewport(self) -> Any:
        return self.page.evaluate(_VIEWPORT)

    def now(self) -> float:
        return time.monotonic() * 1000

    def sleep(self, ms: float) -> Any:
        return asyncio.sleep(ms / 1000) if self.is_async else time.sleep(ms / 1000)


# ---- parts -------------------------------------------------------------------

def _raw_move(host: _Host, x: float, y: float, *, play: Any, **_: Any) -> Any:
    return play([('move', x, y, 0)])


def _raw_into_view(host: _Host, target: Any, **_: Any) -> Any:
    return _locator_original(target, 'scroll_into_view_if_needed')(target, timeout=_TIMEOUT.get())


_RAW_PARTS: Dict[str, Dict[str, Callable[..., Any]]] = {
    'mouse': {'move': _raw_move},
    'keyboard': {},
    'scroll': {'into_view': _raw_into_view},
}


def _callers_part(fn: Callable[..., Any], page: Any, is_async: bool) -> Callable[..., Any]:
    """Wrap a custom part override with the page argument and recursion guard."""
    if is_async:
        async def part(host: _Host, *args: Any, **kwargs: Any) -> Any:
            token = _IN_PART.set(True)
            try:
                result = fn(page, *args, **kwargs)
                return (await result) if inspect.isawaitable(result) else result
            finally:
                _IN_PART.reset(token)
    else:
        def part(host: _Host, *args: Any, **kwargs: Any) -> Any:
            token = _IN_PART.set(True)
            try:
                return fn(page, *args, **kwargs)
            finally:
                _IN_PART.reset(token)

    return part


class _Setup:
    """Resolved paced_input configuration and shared PRNG for one browser session."""

    def __init__(self, engines: Mapping[str, Any], seed: int, settings: Mapping[str, Any], os: str, is_async: bool) -> None:
        self.engines = dict(engines)
        self.os = os
        self.is_async = is_async
        # One stream for every page so two pages do not replay identical sequences.
        self.rng = make_rng(seed)
        scroll = {'device': 'mouse', **(settings.get('scroll') or {})}
        self.settings = profile_from_seed(seed, {**settings, 'scroll': scroll}, os)

    def drives(self, channel: str) -> bool:
        """Whether the paced engine drives `channel` for the current call."""
        return self.engines[channel]['engine'] == 'paced' and not _IN_PART.get()

    def actions(self, page: Any) -> Actions:
        parts: Dict[str, Callable[..., Any]] = {}
        for channel, engine in self.engines.items():
            if engine['engine'] == 'raw':
                parts.update(_RAW_PARTS[channel])
            else:
                parts.update({name: _callers_part(fn, page, self.is_async)
                              for name, fn in engine['options'].items()})
        return Actions(
            _Host(page, self.is_async), self.rng, os=self.os, settings=self.settings,
            asynchronous=self.is_async, parts=parts,
        )


# ---- flows -------------------------------------------------------------------

def _timed(timeout: Optional[float], flow: Flow) -> Flow:
    token = _TIMEOUT.set(timeout)
    try:
        return (yield from flow)
    finally:
        _TIMEOUT.reset(token)


def _locator_original(locator: Any, name: str) -> Callable[..., Any]:
    return _LOCATOR_ORIGINALS[type(locator)][name]


def _timeout_of(locator: Any, params: Mapping[str, Any]) -> float:
    timeout = params.get('timeout')
    return locator.page._impl_obj._timeout_settings.timeout() if timeout is None else timeout


def _reach(actions: Actions, locator: Any, name: str, params: Mapping[str, Any], timeout: float) -> Flow:
    """Click/hover a locator via input_engine, raising Playwright's timeout error on miss."""
    try:
        yield from actions.click(
            locator,
            button=params.get('button') or 'left',
            click_count=params.get('click_count') or (2 if name == 'dblclick' else 1),
            modifiers=params.get('modifiers') or (),
            position=params.get('position'),
            force=bool(params.get('force')),
            press=name != 'hover',
            timeout=timeout,
        )
    except Missed as missed:
        raise PlaywrightTimeoutError(f'Timeout {timeout:g}ms exceeded: {name} {missed}') from None


def _pointer(setup: _Setup, actions: Actions, locator: Any, original: Callable[..., Any],
             params: Dict[str, Any], name: str) -> Optional[Flow]:
    """click / dblclick / hover / check / uncheck."""
    if params.get('trial') or not (setup.drives('mouse') or setup.drives('scroll')):
        return None
    timeout = _timeout_of(locator, params)

    def flow() -> Flow:
        if not setup.drives('mouse'):
            yield from actions.into_view(locator)
            return (yield original(locator, **params))
        checkbox = name in ('check', 'uncheck')
        if checkbox and (yield locator.is_checked(timeout=timeout)) == (name == 'check'):
            return None
        yield from _reach(actions, locator, name, params, timeout)
        if checkbox and (yield locator.is_checked(timeout=timeout)) != (name == 'check'):
            raise RuntimeError(f'Clicking the checkbox did not change its state ({name})')
        return None

    return _timed(timeout, flow())


def _click_to_focus(setup: _Setup, actions: Actions, locator: Any, params: Mapping[str, Any]) -> Flow:
    """Click to focus before fill() when needed."""
    timeout = _timeout_of(locator, params)
    if not (yield locator.evaluate(FILL_NEEDS_CLICK, timeout=timeout)):
        return
    yield from actions.into_view(locator)
    if (yield locator.evaluate(HIT_TEST_JS, None, timeout=timeout)) is not None:
        return
    if setup.drives('mouse'):
        yield from _reach(actions, locator, 'click', {'force': params.get('force')}, timeout)
    else:
        yield _locator_original(locator, 'click')(locator, timeout=timeout, force=params.get('force'))


def _keys(kind: str, text_param: str) -> Callable[..., Optional[Flow]]:
    """fill / type / press_sequentially / press on a locator."""

    def make(setup: _Setup, actions: Actions, locator: Any, original: Callable[..., Any],
             params: Dict[str, Any]) -> Optional[Flow]:
        keyboard, scroll = setup.drives('keyboard'), setup.drives('scroll') and kind != 'press'
        mouse = setup.drives('mouse') and kind == 'fill'
        if not (keyboard or mouse or scroll):
            return None
        text = params[text_param]

        def flow() -> Flow:
            if scroll:
                yield from actions.into_view(locator)
            if kind == 'fill':
                yield from _click_to_focus(setup, actions, locator, params)
            if not keyboard or text == '':
                return (yield original(locator, **params))
            timeout = params.get('timeout')
            if kind == 'fill':
                yield locator.select_text(force=params.get('force'), timeout=timeout)
            else:
                yield locator.focus(timeout=timeout)
            return (yield from (actions.key(text) if kind == 'press' else actions.type(text)))

        return _timed(params.get('timeout'), flow())

    return make


def _scroll_locator(setup: _Setup, actions: Actions, locator: Any, original: Callable[..., Any],
                    params: Dict[str, Any]) -> Optional[Flow]:
    if not setup.drives('scroll'):
        return None
    return _timed(params.get('timeout'), actions.into_view(locator))


def _pointing(name: str) -> Callable[..., Optional[Flow]]:
    return lambda setup, actions, locator, original, params: _pointer(setup, actions, locator, original, params, name)


_LOCATOR_FLOWS: Dict[str, Callable[..., Optional[Flow]]] = {
    'click': _pointing('click'),
    'dblclick': _pointing('dblclick'),
    'hover': _pointing('hover'),
    'check': _pointing('check'),
    'uncheck': _pointing('uncheck'),
    'fill': _keys('fill', 'value'),
    'type': _keys('type', 'text'),
    'press_sequentially': _keys('type', 'text'),
    'press': _keys('press', 'key'),
    'scroll_into_view_if_needed': _scroll_locator,
}
_LOCATOR_ORIGINALS: Dict[type, Dict[str, Callable[..., Any]]] = {}


def _patch_locator_class(cls: type) -> None:
    """Route Locator input methods through input_engine on pages with paced_input."""
    if cls in _LOCATOR_ORIGINALS:
        return
    originals = _LOCATOR_ORIGINALS[cls] = {name: getattr(cls, name) for name in _LOCATOR_FLOWS}

    for name, original in originals.items():
        def make(name: str, original: Callable[..., Any]) -> Callable[..., Any]:
            @wraps(original)
            def method(self: Any, *args: Any, **kwargs: Any) -> Any:
                setup: Optional[_Setup] = getattr(self.page, _SETUP, None)
                if setup is None:
                    return original(self, *args, **kwargs)
                params = dict(inspect.signature(original).bind(self, *args, **kwargs).arguments)
                params.pop('self', None)
                actions: Actions = getattr(self.page, _ACTIONS)
                flow = _LOCATOR_FLOWS[name](setup, actions, self, original, params)
                return original(self, **params) if flow is None else actions.run(flow)

            return method

        setattr(cls, name, make(name, original))


_PAGE_ROUTES = {
    'click': ('mouse', 'scroll'),
    'dblclick': ('mouse', 'scroll'),
    'hover': ('mouse', 'scroll'),
    'check': ('mouse', 'scroll'),
    'uncheck': ('mouse', 'scroll'),
    'fill': ('mouse', 'keyboard', 'scroll'),
    'type': ('keyboard', 'scroll'),
    'press': ('keyboard',),
}


def _paced_on(setup: _Setup, channels: Tuple[str, ...]) -> bool:
    return any(setup.engines[channel]['engine'] == 'paced' for channel in channels)


def _attach_page(page: Any, setup: _Setup) -> None:
    if getattr(page, _SETUP, None) is not None:
        return
    actions = setup.actions(page)
    host: _Host = actions.host
    setattr(page, _ACTIONS, actions)
    setattr(page, _SETUP, setup)
    _patch_locator_class(type(page.locator('html')))
    mouse, keyboard = page.mouse, page.keyboard
    raw_click, raw_dblclick, raw_type, raw_press = mouse.click, mouse.dblclick, keyboard.type, keyboard.press

    @wraps(host.raw_move)
    def move(x: float, y: float, **kwargs: Any) -> Any:
        if setup.drives('mouse'):
            return actions.run(actions.move(x, y))
        actions.moved(x, y)
        return host.raw_move(x, y, **kwargs)

    def clicking(original: Callable[..., Any], double: bool) -> Callable[..., Any]:
        @wraps(original)
        def click(x: float, y: float, **kwargs: Any) -> Any:
            if not setup.drives('mouse'):
                actions.moved(x, y)
                return original(x, y, **kwargs)
            count = 2 if double else kwargs.get('click_count') or 1
            return actions.run(actions.click_at(x, y, kwargs.get('button') or 'left', count))

        return click

    def driven(channel: str, original: Callable[..., Any], flow: Callable[..., Flow]) -> Callable[..., Any]:
        @wraps(original)
        def method(*args: Any, **kwargs: Any) -> Any:
            return actions.run(flow(*args, **kwargs)) if setup.drives(channel) else original(*args, **kwargs)

        return method

    mouse.move = move
    mouse.click = clicking(raw_click, False)
    mouse.dblclick = clicking(raw_dblclick, True)
    mouse.wheel = driven('scroll', host._wheel, lambda delta_x, delta_y: actions.wheel(delta_x, delta_y))
    keyboard.type = driven('keyboard', raw_type, lambda text, delay=None: actions.type(text))
    keyboard.press = driven('keyboard', raw_press, lambda key, delay=None: actions.key(key))

    for name, channels in _PAGE_ROUTES.items():
        if _paced_on(setup, channels):
            setattr(page, name, _routed(getattr(page, name), page, name))
    _patch_frame_class(type(page.main_frame))


def _routed(original: Callable[..., Any], owner: Any, name: str) -> Callable[..., Any]:
    @wraps(original)
    def method(selector: str, *args: Any, **kwargs: Any) -> Any:
        params = dict(inspect.signature(original).bind(selector, *args, **kwargs).arguments)
        params.pop('selector')
        strict = params.pop('strict', None)
        locator = owner.locator(selector)
        return getattr(locator if strict else locator.first, name)(**params)

    return method


def _patch_frame_class(cls: type) -> None:
    """Route Frame selector input methods for pages using paced_input."""
    if _ROUTED_FRAMES in cls.__dict__:
        return
    setattr(cls, _ROUTED_FRAMES, True)
    for name, channels in _PAGE_ROUTES.items():
        def make(original: Callable[..., Any], name: str, channels: Tuple[str, ...]) -> Callable[..., Any]:
            @wraps(original)
            def method(self: Any, *args: Any, **kwargs: Any) -> Any:
                setup: Optional[_Setup] = getattr(self.page, _SETUP, None)
                if setup is None or not _paced_on(setup, channels):
                    return original(self, *args, **kwargs)
                return _routed(original.__get__(self), self, name)(*args, **kwargs)

            return method

        setattr(cls, name, make(getattr(cls, name), name, channels))


def _attach_context(context: Any, setup: _Setup) -> None:
    if getattr(context, _SETUP, None) is not None:
        return
    setattr(context, _SETUP, setup)
    context.on('page', lambda page: _attach_page(page, setup))
    for page in context.pages:
        _attach_page(page, setup)


def _is_async(target: Any) -> bool:
    from playwright._impl._async_base import AsyncBase

    return isinstance(target, AsyncBase)


def check(paced_input: Any, is_async: bool) -> PacedInput:
    """Validate and normalize a ``paced_input`` configuration before launch."""
    checked = normalize(paced_input)
    if not is_async:
        for channel, engine in checked.engines.items():
            for name, fn in engine['options'].items():
                if inspect.iscoroutinefunction(fn):
                    raise ValueError(
                        f'paced_input["{channel}"]: paced({name}={getattr(fn, "__name__", fn)}) is async, but this '
                        'is the sync API. Pass a plain function, or use AsyncAgentbrowser.'
                    )
    return checked


def attach(
    target: Any,
    paced_input: Any,
    os: str,
    suppress_warnings: Optional[bool] = None,
    is_async: Optional[bool] = None,
) -> Any:
    """Attach paced_input engines to a Browser or BrowserContext."""
    if is_async is None:
        is_async = _is_async(target)
    engines, seed, settings = check(paced_input, is_async)
    if all(engine['engine'] == 'raw' for engine in engines.values()):
        return target
    if getattr(target, _SETUP, None) is not None:
        raise ValueError('paced_input is already attached to this browser')
    impl = getattr(target, '_impl_obj', None)
    if getattr(getattr(impl, '_connection', None), 'is_remote', False):
        ConfigWarning.warn('paced_input_remote', suppress_warnings)

    setup = _Setup(engines, secrets.randbits(32) if seed is None else seed, settings, os, is_async)

    if not hasattr(target, 'new_context'):
        _attach_context(target, setup)
        return target

    setattr(target, _SETUP, setup)
    for context in target.contexts:
        _attach_context(context, setup)

    def on_context(context: Any) -> Any:
        _attach_context(context, setup)
        return context

    def on_page(page: Any) -> Any:
        _attach_context(page.context, setup)
        _attach_page(page, setup)
        return page

    for name, then in (('new_context', on_context), ('new_page', on_page)):
        original = getattr(target, name)

        def make(original: Callable[..., Any], then: Callable[[Any], Any]) -> Callable[..., Any]:
            if is_async:
                @wraps(original)
                async def method(*args: Any, **kwargs: Any) -> Any:
                    return then(await original(*args, **kwargs))
            else:
                @wraps(original)
                def method(*args: Any, **kwargs: Any) -> Any:
                    return then(original(*args, **kwargs))

            return method

        setattr(target, name, make(original, then))
    return target
