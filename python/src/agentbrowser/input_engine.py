"""
Driver-side paced input engine for web search automation.

Generates smooth pointer trajectories, notched wheel scrolls, keystroke pacing,
and hit-test reach retries in both synchronous and asynchronous Playwright flows.
"""

from __future__ import annotations

import inspect
import math
from typing import (
    Any,
    Callable,
    Dict,
    Generator,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

Flow = Generator[Any, Any, Any]

PARTS: Tuple[str, ...] = (
    'move',
    'press',
    'point',
    'reaches',
    'into_view',
    'wheel',
    'type',
    'key',
)


class Missed(Exception):
    """Raised when a pointer target could not be reached before timeout."""


HIT_TEST_JS = """(e, point) => {
  if (!e || !e.isConnected) return 'element is not attached to the DOM';
  if ('disabled' in e && e.disabled) return 'element is disabled';
  const doc = e.ownerDocument || document;
  const rect = e.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return 'element is not visible';
  const x = point && typeof point.x === 'number' ? point.x : rect.left + rect.width / 2;
  const y = point && typeof point.y === 'number' ? point.y : rect.top + rect.height / 2;
  const hit = doc.elementFromPoint(x, y);
  if (!hit) return 'element is outside of the viewport';
  if (hit === e || e.contains(hit) || hit.contains(e)) return null;
  const tag = (hit.localName || 'element').toLowerCase();
  const id = hit.id ? '#' + hit.id : '';
  return `<${tag}${id}> intercepts pointer events`;
}"""


SCROLL_PLAN_JS = """(e, opts) => {
  const pos = opts && typeof opts.finishPosition === 'number' ? opts.finishPosition : 0.45;
  const rect = e.getBoundingClientRect();
  const vh = window.innerHeight || document.documentElement.clientHeight || 0;
  const vw = window.innerWidth || document.documentElement.clientWidth || 0;
  const top = Math.max(rect.top, 0);
  const bottom = Math.min(rect.bottom, vh);
  const region = bottom > top
    ? { x: rect.left, y: top, width: rect.width, height: bottom - top }
    : null;
  const inView = rect.top >= 0 && rect.bottom <= vh && rect.width > 0 && rect.height > 0;
  const deltaY = rect.top + rect.height / 2 - vh * pos;
  const style = window.getComputedStyle ? window.getComputedStyle(e) : null;
  const borderLeft = style ? parseFloat(style.borderLeftWidth) || 0 : 0;
  const borderTop = style ? parseFloat(style.borderTopWidth) || 0 : 0;
  return {
    inView,
    deltaY,
    hoverX: vw / 2,
    hoverY: vh / 2,
    isPage: true,
    region,
    box: { x: rect.left, y: rect.top, width: rect.width, height: rect.height },
    borders: [borderLeft, borderTop],
  };
}"""


def make_rng(seed: Optional[int]) -> Callable[[], float]:
    """Deterministic Mulberry32 PRNG producing floats in [0, 1)."""
    if seed is None:
        import secrets

        state = secrets.randbits(32)
    else:
        state = int(seed) & 0xFFFFFFFF

    def next_float() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = state ^ (state >> 15)
        t = (t * (state | 1)) & 0xFFFFFFFF
        u = (t ^ (t >> 7)) * (t | 61) & 0xFFFFFFFF
        t = (t + u) & 0xFFFFFFFF
        return (t ^ (t >> 14)) / 4294967296.0

    return next_float


_SETTINGS_SCHEMA: Dict[str, Dict[str, Tuple[str, Any]]] = {
    'mouse': {
        'speed_factor': ('speed_factor', 1.0),
        'speedFactor': ('speed_factor', 1.0),
        'overshoot': ('overshoot', 0.25),
        'dwell_ms': ('dwell_ms', 45.0),
        'dwellMs': ('dwell_ms', 45.0),
        'hold_ms': ('hold_ms', 70.0),
        'holdMs': ('hold_ms', 70.0),
    },
    'typing': {
        'wpm': ('wpm', 65.0),
        'mistake_rate': ('mistake_rate', 0.02),
        'mistakeRate': ('mistake_rate', 0.02),
        'pause_rate': ('pause_rate', 0.04),
        'pauseRate': ('pause_rate', 0.04),
    },
    'scroll': {
        'device': ('device', 'mouse'),
        'speed_factor': ('speed_factor', 1.0),
        'speedFactor': ('speed_factor', 1.0),
        'step_px': ('step_px', 120.0),
        'stepPx': ('step_px', 120.0),
    },
}


def resolve_settings(settings: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Validate and normalize input pacing settings with defaults."""
    resolved: Dict[str, Any] = {
        'variation': 0.2,
        'mouse': {'speed_factor': 1.0, 'overshoot': 0.25, 'dwell_ms': 45.0, 'hold_ms': 70.0},
        'typing': {'wpm': 65.0, 'mistake_rate': 0.02, 'pause_rate': 0.04},
        'scroll': {'device': 'mouse', 'speed_factor': 1.0, 'step_px': 120.0},
    }
    if not settings:
        return resolved

    for key, val in settings.items():
        if key == 'variation':
            resolved['variation'] = float(val)
        elif key in _SETTINGS_SCHEMA:
            if not isinstance(val, Mapping):
                raise KeyError(f'paced: settings[{key!r}] must be a mapping')
            section_schema = _SETTINGS_SCHEMA[key]
            target_section = resolved[key]
            for sub_key, sub_val in val.items():
                if sub_key not in section_schema:
                    raise KeyError(f'paced: unknown settings key {sub_key!r}')
                canon, _ = section_schema[sub_key]
                target_section[canon] = sub_val if canon == 'device' else float(sub_val)
        else:
            raise KeyError(f'paced: unknown settings key {key!r}')

    if resolved['scroll']['device'] not in ('mouse', 'trackpad'):
        raise KeyError(f"paced: unknown scroll device {resolved['scroll']['device']!r}")
    return resolved


def profile_from_seed(
    seed: Optional[int], settings: Optional[Mapping[str, Any]], os: str = 'linux'
) -> Dict[str, Any]:
    """Derive per-session pacing profile around `settings` for `os`."""
    base = resolve_settings(settings)
    variation = max(0.0, float(base.get('variation', 0.2)))
    rng = make_rng(None if seed is None else (int(seed) ^ 0x9E3779B9) & 0xFFFFFFFF)

    def vary(value: float) -> float:
        if variation == 0.0:
            return value
        return value * (1.0 + (rng() * 2.0 - 1.0) * variation)

    os_scale = 1.05 if os == 'macos' else (1.0 if os == 'windows' else 0.98)
    return {
        'variation': variation,
        'mouse': {
            'speed_factor': max(0.1, vary(base['mouse']['speed_factor']) * os_scale),
            'overshoot': max(0.0, min(1.0, base['mouse']['overshoot'])),
            'dwell_ms': max(5.0, vary(base['mouse']['dwell_ms'])),
            'hold_ms': max(10.0, vary(base['mouse']['hold_ms'])),
        },
        'typing': {
            'wpm': max(5.0, vary(base['typing']['wpm'])),
            'mistake_rate': max(0.0, min(0.5, base['typing']['mistake_rate'])),
            'pause_rate': max(0.0, min(0.5, base['typing']['pause_rate'])),
        },
        'scroll': {
            'device': base['scroll']['device'],
            'speed_factor': max(0.1, vary(base['scroll']['speed_factor'])),
            'step_px': max(20.0, base['scroll']['step_px']),
        },
    }


def run_sync(flow: Any) -> Any:
    """Drive a generator flow synchronously, forwarding yielded exceptions."""
    if not inspect.isgenerator(flow):
        return flow
    value = None
    exc: Optional[BaseException] = None
    while True:
        try:
            yielded = flow.throw(exc) if exc is not None else flow.send(value)
        except StopIteration as stop:
            return stop.value
        exc = None
        try:
            value = run_sync(yielded) if inspect.isgenerator(yielded) else yielded
        except BaseException as err:
            exc = err


async def run_async(flow: Any) -> Any:
    """Drive a generator flow asynchronously, awaiting yielded coroutines/subflows."""
    if inspect.isawaitable(flow):
        return await flow
    if not inspect.isgenerator(flow):
        return flow
    value = None
    exc: Optional[BaseException] = None
    while True:
        try:
            yielded = flow.throw(exc) if exc is not None else flow.send(value)
        except StopIteration as stop:
            return stop.value
        exc = None
        try:
            if inspect.isgenerator(yielded):
                value = await run_async(yielded)
            elif inspect.isawaitable(yielded):
                value = await yielded
            else:
                value = yielded
        except BaseException as err:
            exc = err


def _validate_steps(steps: Iterable[Tuple[Any, ...]]) -> List[Tuple[Any, ...]]:
    validated = list(steps)
    for idx, step in enumerate(validated):
        if not isinstance(step, (tuple, list)) or len(step) < 2:
            raise ValueError(f'Invalid input timeline step at index {idx}: {step!r}')
        kind = step[0]
        t = step[-1]
        if isinstance(t, bool) or not isinstance(t, (int, float)) or t < 0:
            raise ValueError(f'Invalid timestamp at step {idx}: {t!r}')
        if kind == 'move':
            if len(step) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in step[1:3]):
                raise ValueError(f'Invalid move step at index {idx}: {step!r}')
        elif kind in ('down', 'up'):
            if len(step) != 3 or not isinstance(step[1], str):
                raise ValueError(f'Invalid button step at index {idx}: {step!r}')
        elif kind == 'wheel':
            if len(step) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in step[1:3]):
                raise ValueError(f'Invalid wheel step at index {idx}: {step!r}')
        elif kind == 'key':
            if len(step) != 4 or not isinstance(step[1], str) or step[2] not in ('down', 'up'):
                raise ValueError(f'Invalid key step at index {idx}: {step!r}')
        elif kind == 'text':
            if len(step) != 3 or not isinstance(step[1], str):
                raise ValueError(f'Invalid text step at index {idx}: {step!r}')
        elif kind == 'pause':
            if len(step) != 2:
                raise ValueError(f'Invalid pause step at index {idx}: {step!r}')
        else:
            raise ValueError(f'Unknown timeline step kind {kind!r} at index {idx}')
    validated.sort(key=lambda s: float(s[-1]))
    return validated


class Actions:
    """High-level input actions backed by a Playwright page host."""

    def __init__(
        self,
        host: Any,
        rng: Optional[Callable[[], float]] = None,
        *,
        os: str = 'linux',
        settings: Optional[Mapping[str, Any]] = None,
        asynchronous: bool = False,
        parts: Optional[Mapping[str, Callable[..., Any]]] = None,
    ) -> None:
        self.host = host
        self.rng = rng or make_rng(None)
        self.os = os
        self.settings = resolve_settings(settings)
        self.asynchronous = asynchronous
        self.parts = dict(parts or {})
        self._x = 0.0
        self._y = 0.0

    def moved(self, x: float, y: float) -> None:
        """Update tracked pointer position after a direct raw move."""
        self._x = float(x)
        self._y = float(y)

    def run(self, flow: Any) -> Any:
        """Execute a generator flow against this action instance's host."""
        return self.host.run(flow)

    def _run_timeline(self, steps: List[Tuple[Any, ...]]) -> Flow:
        start = float(self.host.now())
        for step in steps:
            due = start + float(step[-1])
            wait_ms = due - float(self.host.now())
            if wait_ms > 0:
                yield self.host.sleep(wait_ms)
            kind = step[0]
            if kind == 'move':
                self._x = float(step[1])
                self._y = float(step[2])
                yield self.host.move(self._x, self._y)
            elif kind == 'down':
                yield self.host.down(step[1])
            elif kind == 'up':
                yield self.host.up(step[1])
            elif kind == 'wheel':
                yield self.host.wheel(float(step[1]), float(step[2]))
            elif kind == 'key':
                if step[2] == 'down':
                    yield self.host.key_down(step[1])
                else:
                    yield self.host.key_up(step[1])
            elif kind == 'text':
                yield self.host.insert_text(step[1])

    def _play_cb(self) -> Callable[[Iterable[Tuple[Any, ...]]], Any]:
        def play(steps: Iterable[Tuple[Any, ...]]) -> Any:
            validated = _validate_steps(steps)
            flow = self._run_timeline(validated)
            return run_async(flow) if self.asynchronous else run_sync(flow)

        return play

    def _call_part(
        self,
        name: str,
        default_flow_fn: Callable[..., Flow],
        *args: Any,
    ) -> Flow:
        part = self.parts.get(name)
        if part is None:
            return (yield from default_flow_fn(*args))

        def default(*override_args: Any) -> Any:
            call_args = override_args if override_args else args
            flow = default_flow_fn(*call_args)
            return run_async(flow) if self.asynchronous else run_sync(flow)

        res = part(
            self.host,
            *args,
            default=default,
            rng=self.rng,
            play=self._play_cb(),
        )
        if inspect.isgenerator(res) or inspect.isawaitable(res):
            return (yield res)
        return res

    # ---- default flows -------------------------------------------------------

    def _default_move(self, x: float, y: float) -> Flow:
        sx, sy = self._x, self._y
        tx, ty = float(x), float(y)
        dx, dy = tx - sx, ty - sy
        dist = math.hypot(dx, dy)
        if dist < 1e-6:
            self._x, self._y = tx, ty
            return

        speed = max(0.1, float(self.settings['mouse']['speed_factor']))
        duration = max(20.0, min(900.0, (90.0 + dist * 0.55) / speed))
        steps_count = max(2, int(round(duration / 10.0)))

        # Perpendicular slight arc proportional to distance for curved motion
        perp_x = -dy / dist
        perp_y = dx / dist
        arc = (self.rng() - 0.5) * min(28.0, dist * 0.08)

        timeline: List[Tuple[Any, ...]] = []
        for i in range(1, steps_count + 1):
            u = i / steps_count
            eased = 3.0 * u * u - 2.0 * u * u * u
            bell = math.sin(math.pi * u) * arc
            px = sx + dx * eased + perp_x * bell
            py = sy + dy * eased + perp_y * bell
            if i == steps_count:
                px, py = tx, ty
            timeline.append(('move', px, py, duration * u))

        yield from self._run_timeline(timeline)

    def _default_press(self, button: str, click_count: int) -> Flow:
        dwell = max(5.0, float(self.settings['mouse']['dwell_ms']) * (0.7 + 0.6 * self.rng()))
        hold = max(12.0, float(self.settings['mouse']['hold_ms']) * (0.75 + 0.5 * self.rng()))
        yield self.host.sleep(dwell)
        for idx in range(max(1, int(click_count))):
            if idx > 0:
                yield self.host.sleep(max(30.0, hold * (0.8 + 0.4 * self.rng())))
            yield self.host.click(button, idx + 1, hold)

    def _default_point(self, box: Mapping[str, float], attempt: int) -> Flow:
        w = max(1.0, float(box['width']))
        h = max(1.0, float(box['height']))
        if attempt == 0:
            fx = 0.35 + self.rng() * 0.30
            fy = 0.35 + self.rng() * 0.30
        else:
            fx = 0.15 + self.rng() * 0.70
            fy = 0.15 + self.rng() * 0.70
        return (float(box['x']) + w * fx, float(box['y']) + h * fy)
        yield  # pragma: no cover -- keep generator type

    def _default_reaches(
        self, locator: Any, x: float, y: float, pressing: bool
    ) -> Flow:
        del pressing
        return (yield self.host.evaluate(locator, HIT_TEST_JS, {'x': x, 'y': y}))

    def _default_wheel(self, dx: float, dy: float) -> Flow:
        speed = max(0.1, float(self.settings['scroll']['speed_factor']))
        step_px = max(20.0, float(self.settings['scroll']['step_px']))
        total = max(abs(float(dx)), abs(float(dy)))
        if total < 1e-6:
            return
        if (
            self.settings['scroll']['device'] == 'mouse'
            and self.os in ('linux', 'windows')
            and abs(float(dx)) < 1e-6
        ):
            notches = max(1, int(round(abs(float(dy)) / 100.0)))
            sign = 1.0 if float(dy) >= 0 else -1.0
            t = 0.0
            timeline = []
            for _ in range(notches):
                timeline.append(('wheel', 0.0, sign * 100.0, t))
                t += (28.0 + self.rng() * 24.0) / speed
            yield from self._run_timeline(timeline)
            return
        n = max(1, min(16, int(math.ceil(total / step_px))))
        t = 0.0
        timeline = []
        sx_rem, sy_rem = float(dx), float(dy)
        for i in range(n):
            if i == n - 1:
                wx, wy = sx_rem, sy_rem
            else:
                frac = (1.0 / (n - i)) * (0.8 + 0.4 * self.rng())
                wx = float(dx) * frac if dx else 0.0
                wy = float(dy) * frac if dy else 0.0
                if abs(wy) > abs(sy_rem):
                    wy = sy_rem
                if abs(wx) > abs(sx_rem):
                    wx = sx_rem
            sx_rem -= wx
            sy_rem -= wy
            if abs(wx) >= 1e-6 or abs(wy) >= 1e-6:
                timeline.append(('wheel', wx, wy, t))
            t += (28.0 + self.rng() * 24.0) / speed
        if timeline:
            yield from self._run_timeline(timeline)

    def _default_into_view(self, locator: Any) -> Flow:
        for _ in range(24):
            plan = yield self.host.evaluate(locator, SCROLL_PLAN_JS, {'finishPosition': 0.45})
            if not plan or plan.get('inView'):
                return
            delta_y = float(plan.get('deltaY') or 0.0)
            if abs(delta_y) < 1.0:
                return
            hover_x = plan.get('hoverX')
            hover_y = plan.get('hoverY')
            if isinstance(hover_x, (int, float)) and isinstance(hover_y, (int, float)):
                if math.hypot(hover_x - self._x, hover_y - self._y) > 4.0:
                    yield from self.move(hover_x, hover_y)
            chunk = max(-480.0, min(480.0, delta_y))
            yield from self.wheel(0.0, chunk)
            yield self.host.sleep(40.0 + self.rng() * 35.0)

    def _default_type(self, text: str) -> Flow:
        wpm = max(5.0, float(self.settings['typing']['wpm']))
        char_ms = 60000.0 / (wpm * 5.0)
        t = 0.0
        timeline: List[Tuple[Any, ...]] = []
        for idx, ch in enumerate(text):
            hold = max(18.0, min(110.0, char_ms * (0.35 + self.rng() * 0.25)))
            gap = char_ms * (0.65 + self.rng() * 0.70)
            if idx > 0 and self.rng() < float(self.settings['typing']['pause_rate']):
                gap += 80.0 + self.rng() * 140.0
            timeline.append(('key', ch, 'down', t))
            timeline.append(('key', ch, 'up', t + hold))
            t += hold + gap
        if timeline:
            yield from self._run_timeline(timeline)

    def _default_key(self, key: str) -> Flow:
        parts = [p for p in key.split('+') if p]
        if len(parts) <= 1:
            hold = max(25.0, float(self.settings['mouse']['hold_ms']) * (0.7 + 0.6 * self.rng()))
            yield self.host.key_down(key)
            yield self.host.sleep(hold)
            yield self.host.key_up(key)
            return
        t = 0.0
        timeline: List[Tuple[Any, ...]] = []
        for mod in parts[:-1]:
            timeline.append(('key', mod, 'down', t))
            t += 22.0 + self.rng() * 20.0
        main_key = parts[-1]
        timeline.append(('key', main_key, 'down', t))
        t += 35.0 + self.rng() * 30.0
        timeline.append(('key', main_key, 'up', t))
        for mod in reversed(parts[:-1]):
            t += 18.0 + self.rng() * 20.0
            timeline.append(('key', mod, 'up', t))
        yield from self._run_timeline(timeline)

    # ---- public flow actions -------------------------------------------------

    def move(self, x: float, y: float) -> Flow:
        return self._call_part('move', self._default_move, float(x), float(y))

    def press(self, button: str = 'left', click_count: int = 1) -> Flow:
        return self._call_part('press', self._default_press, button, int(click_count))

    def point(self, box: Mapping[str, float], attempt: int = 0) -> Flow:
        return self._call_part('point', self._default_point, box, int(attempt))

    def reaches(self, locator: Any, x: float, y: float, pressing: bool = True) -> Flow:
        return self._call_part('reaches', self._default_reaches, locator, float(x), float(y), bool(pressing))

    def into_view(self, locator: Any) -> Flow:
        return self._call_part('into_view', self._default_into_view, locator)

    def wheel(self, dx: float, dy: float) -> Flow:
        return self._call_part('wheel', self._default_wheel, float(dx), float(dy))

    def type(self, text: str) -> Flow:
        return self._call_part('type', self._default_type, text)

    def key(self, key: str) -> Flow:
        return self._call_part('key', self._default_key, key)

    def click_at(
        self, x: float, y: float, button: str = 'left', click_count: int = 1
    ) -> Flow:
        yield from self.move(x, y)
        yield from self.press(button, click_count)

    def click(
        self,
        locator: Any,
        *,
        button: str = 'left',
        click_count: int = 1,
        modifiers: Sequence[str] = (),
        position: Optional[Mapping[str, float]] = None,
        force: bool = False,
        press: bool = True,
        timeout: Optional[float] = None,
    ) -> Flow:
        yield from self.into_view(locator)

        deadline: Optional[float]
        if timeout == 0:
            deadline = None
        else:
            limit = 30000.0 if timeout is None else float(timeout)
            deadline = float(self.host.now()) + limit

        attempt = 0
        last_reason = 'element did not receive pointer events'
        while True:
            plan = yield self.host.evaluate(locator, SCROLL_PLAN_JS, {'finishPosition': 0.45})
            box = (plan or {}).get('region') or (plan or {}).get('box')
            if box is None:
                last_reason = 'element is not visible'
            else:
                if position is not None and 'x' in position and 'y' in position:
                    bbox = (plan or {}).get('box') or box
                    borders = (plan or {}).get('borders') or (0.0, 0.0)
                    lx = float(bbox['x']) + float(borders[0]) + float(position['x'])
                    ly = float(bbox['y']) + float(borders[1]) + float(position['y'])
                else:
                    pt = yield from self.point(box, attempt)
                    lx, ly = float(pt[0]), float(pt[1])

                off = yield self.host.offset(locator)
                ox, oy = (0.0, 0.0) if off is None else (float(off[0]), float(off[1]))
                yield from self.move(ox + lx, oy + ly)

                if force:
                    break

                reason = yield from self.reaches(locator, lx, ly, press)
                if reason is None:
                    break
                last_reason = str(reason)

            attempt += 1
            now = float(self.host.now())
            if deadline is not None and now >= deadline:
                raise Missed(last_reason)
            step_sleep = 60.0 if deadline is None else min(60.0, max(1.0, deadline - now))
            yield self.host.sleep(step_sleep)
            if deadline is not None and float(self.host.now()) >= deadline:
                raise Missed(last_reason)

        if press:
            for mod in modifiers:
                yield self.host.key_down(mod)
            try:
                yield from self.press(button, click_count)
            finally:
                for mod in reversed(modifiers):
                    yield self.host.key_up(mod)
