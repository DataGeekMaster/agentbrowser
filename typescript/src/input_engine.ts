/**
 * Driver-side paced input engine for web search automation.
 *
 * TypeScript twin of python/src/agentbrowser/input_engine.py: deterministic
 * Mulberry32 PRNG, pointer trajectory planning, hit-test reach retries,
 * OS-appropriate wheel chunking, and keystroke pacing.
 */
import { randomBytes } from "node:crypto";

export interface BoundingBox {
	x: number;
	y: number;
	width: number;
	height: number;
}

export type Vector = readonly [number, number] | { x: number; y: number };

export type DeepPartial<T> = {
	[K in keyof T]?: T[K] extends object ? DeepPartial<T[K]> : T[K];
};

export interface MouseSettings {
	speedFactor?: number;
	speed_factor?: number;
	overshoot?: number;
	dwellMs?: number;
	dwell_ms?: number;
	holdMs?: number;
	hold_ms?: number;
}

export interface TypingSettings {
	wpm?: number;
	mistakeRate?: number;
	mistake_rate?: number;
	pauseRate?: number;
	pause_rate?: number;
}

export interface ScrollSettings {
	device?: "mouse" | "trackpad";
	speedFactor?: number;
	speed_factor?: number;
	stepPx?: number;
	step_px?: number;
}

export interface PacedSettings {
	variation: number;
	mouse: MouseSettings;
	typing: TypingSettings;
	scroll: ScrollSettings;
}

export interface ResolvedSettings {
	variation: number;
	mouse: {
		speedFactor: number;
		overshoot: number;
		dwellMs: number;
		holdMs: number;
	};
	typing: {
		wpm: number;
		mistakeRate: number;
		pauseRate: number;
	};
	scroll: {
		device: "mouse" | "trackpad";
		speedFactor: number;
		stepPx: number;
	};
}

export type TimelineStep =
	| readonly ["move", number, number, number]
	| readonly ["down", string, number]
	| readonly ["up", string, number]
	| readonly ["wheel", number, number, number]
	| readonly ["key", string, "down" | "up", number]
	| readonly ["text", string, number]
	| readonly ["pause", number];

export interface PartContext<T> {
	default: (...args: any[]) => Promise<T>;
	rng: () => number;
	play: (steps: Iterable<TimelineStep>) => Promise<void>;
}

export type Parts<Locator> = Record<
	string,
	(host: Host<Locator>, ...args: any[]) => unknown
>;

export interface Host<Locator> {
	move: (x: number, y: number) => Promise<unknown>;
	click: (
		button: "left" | "right" | "middle",
		clickCount: number,
		holdMs: number,
	) => Promise<unknown>;
	down: (button: "left" | "right" | "middle") => Promise<unknown>;
	up: (button: "left" | "right" | "middle") => Promise<unknown>;
	wheel: (dx: number, dy: number) => Promise<unknown>;
	keyDown: (key: string) => Promise<unknown>;
	keyUp: (key: string) => Promise<unknown>;
	insertText: (text: string) => Promise<unknown>;
	evaluate: (
		target: Locator,
		fn: string | ((...args: any[]) => unknown),
		arg?: unknown,
	) => Promise<any>;
	offset: (target: Locator) => Promise<readonly [number, number] | null>;
	viewport: () => Promise<readonly [number, number]>;
	now: () => number;
	sleep: (ms: number) => Promise<unknown>;
}

export class Missed extends Error {
	constructor(message: string) {
		super(message);
		this.name = "Missed";
	}
}

export const HIT_TEST_JS = `(e, point) => {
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
  return \`<\${tag}\${id}> intercepts pointer events\`;
}`;

export const SCROLL_PLAN_JS = `(e, opts) => {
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
}`;

/** Deterministic Mulberry32 PRNG producing floats in [0, 1). */
export function makeRng(seed?: number): () => number {
	let state =
		seed === undefined ? randomBytes(4).readUInt32BE(0) : Number(seed) >>> 0;
	return () => {
		state = (state + 0x6d2b79f5) >>> 0;
		let t = state ^ (state >>> 15);
		t = Math.imul(t, state | 1) >>> 0;
		const u = Math.imul(t ^ (t >>> 7), t | 61) >>> 0;
		t = (t + u) >>> 0;
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296.0;
	};
}

const SECTION_SCHEMA: Record<
	"mouse" | "typing" | "scroll",
	Record<string, string>
> = {
	mouse: {
		speedFactor: "speedFactor",
		speed_factor: "speedFactor",
		overshoot: "overshoot",
		dwellMs: "dwellMs",
		dwell_ms: "dwellMs",
		holdMs: "holdMs",
		hold_ms: "holdMs",
	},
	typing: {
		wpm: "wpm",
		mistakeRate: "mistakeRate",
		mistake_rate: "mistakeRate",
		pauseRate: "pauseRate",
		pause_rate: "pauseRate",
	},
	scroll: {
		device: "device",
		speedFactor: "speedFactor",
		speed_factor: "speedFactor",
		stepPx: "stepPx",
		step_px: "stepPx",
	},
};

export function resolveSettings(
	settings?: DeepPartial<PacedSettings>,
): ResolvedSettings {
	const resolved: ResolvedSettings = {
		variation: 0.2,
		mouse: { speedFactor: 1.0, overshoot: 0.25, dwellMs: 45.0, holdMs: 70.0 },
		typing: { wpm: 65.0, mistakeRate: 0.02, pauseRate: 0.04 },
		scroll: { device: "mouse", speedFactor: 1.0, stepPx: 120.0 },
	};
	if (!settings) return resolved;

	for (const [key, val] of Object.entries(settings)) {
		if (val === undefined) continue;
		if (key === "variation") {
			resolved.variation = Number(val);
		} else if (key === "mouse" || key === "typing" || key === "scroll") {
			if (typeof val !== "object" || val === null || Array.isArray(val)) {
				throw new Error(
					`paced: settings[${JSON.stringify(key)}] must be an object`,
				);
			}
			const schema = SECTION_SCHEMA[key];
			const target = resolved[key] as Record<string, any>;
			for (const [subKey, subVal] of Object.entries(val)) {
				if (subVal === undefined) continue;
				const canon = schema[subKey];
				if (!canon) {
					throw new Error(
						`paced: unknown settings key ${JSON.stringify(subKey)}`,
					);
				}
				target[canon] = canon === "device" ? subVal : Number(subVal);
			}
		} else {
			throw new Error(`paced: unknown settings key ${JSON.stringify(key)}`);
		}
	}

	if (
		resolved.scroll.device !== "mouse" &&
		resolved.scroll.device !== "trackpad"
	) {
		throw new Error(
			`paced: unknown scroll device ${JSON.stringify(resolved.scroll.device)}`,
		);
	}
	return resolved;
}

export function generateProfile(
	seed: number | undefined,
	settings: DeepPartial<PacedSettings> | undefined,
	osName = "linux",
): ResolvedSettings {
	const base = resolveSettings(settings);
	const variation = Math.max(0.0, Number(base.variation));
	const rng = makeRng(
		seed === undefined ? undefined : (Number(seed) ^ 0x9e3779b9) >>> 0,
	);
	const vary = (value: number): number =>
		variation === 0.0 ? value : value * (1.0 + (rng() * 2.0 - 1.0) * variation);
	const osScale = osName === "macos" ? 1.05 : osName === "windows" ? 1.0 : 0.98;

	return {
		variation,
		mouse: {
			speedFactor: Math.max(0.1, vary(base.mouse.speedFactor) * osScale),
			overshoot: Math.max(0.0, Math.min(1.0, base.mouse.overshoot)),
			dwellMs: Math.max(5.0, vary(base.mouse.dwellMs)),
			holdMs: Math.max(10.0, vary(base.mouse.holdMs)),
		},
		typing: {
			wpm: Math.max(5.0, vary(base.typing.wpm)),
			mistakeRate: Math.max(0.0, Math.min(0.5, base.typing.mistakeRate)),
			pauseRate: Math.max(0.0, Math.min(0.5, base.typing.pauseRate)),
		},
		scroll: {
			device: base.scroll.device,
			speedFactor: Math.max(0.1, vary(base.scroll.speedFactor)),
			stepPx: Math.max(20.0, base.scroll.stepPx),
		},
	};
}

function validateSteps(steps: Iterable<TimelineStep>): TimelineStep[] {
	const list = Array.from(steps);
	for (let idx = 0; idx < list.length; idx++) {
		const step = list[idx] as readonly unknown[];
		if (!Array.isArray(step) || step.length < 2) {
			throw new Error(`Invalid input timeline step at index ${idx}`);
		}
		const kind = step[0];
		const t = step[step.length - 1];
		if (typeof t !== "number" || !Number.isFinite(t) || t < 0) {
			throw new Error(`Invalid timestamp at step ${idx}: ${String(t)}`);
		}
		if (kind === "move" || kind === "wheel") {
			if (
				step.length !== 4 ||
				typeof step[1] !== "number" ||
				typeof step[2] !== "number"
			) {
				throw new Error(`Invalid ${kind} step at index ${idx}`);
			}
		} else if (kind === "down" || kind === "up") {
			if (step.length !== 3 || typeof step[1] !== "string") {
				throw new Error(`Invalid button step at index ${idx}`);
			}
		} else if (kind === "key") {
			if (
				step.length !== 4 ||
				typeof step[1] !== "string" ||
				(step[2] !== "down" && step[2] !== "up")
			) {
				throw new Error(`Invalid key step at index ${idx}`);
			}
		} else if (kind === "text") {
			if (step.length !== 3 || typeof step[1] !== "string") {
				throw new Error(`Invalid text step at index ${idx}`);
			}
		} else if (kind === "pause") {
			if (step.length !== 2) {
				throw new Error(`Invalid pause step at index ${idx}`);
			}
		} else {
			throw new Error(
				`Unknown timeline step kind ${JSON.stringify(kind)} at index ${idx}`,
			);
		}
	}
	list.sort((a, b) => Number(a[a.length - 1]) - Number(b[b.length - 1]));
	return list;
}

export interface ClickOptions {
	button?: "left" | "right" | "middle";
	clickCount?: number;
	modifiers?: readonly string[];
	position?: { x: number; y: number };
	force?: boolean;
	press?: boolean;
	timeout?: number;
}

export class Actions<Locator> {
	readonly host: Host<Locator>;
	readonly rng: () => number;
	readonly os: string;
	readonly settings: ResolvedSettings;
	readonly parts: Parts<Locator>;
	private _x = 0.0;
	private _y = 0.0;

	constructor(
		host: Host<Locator>,
		rng?: () => number,
		options: {
			os?: string;
			settings?: DeepPartial<PacedSettings>;
			parts?: Parts<Locator>;
		} = {},
	) {
		this.host = host;
		this.rng = rng ?? makeRng();
		this.os = options.os ?? "linux";
		this.settings = resolveSettings(options.settings);
		this.parts = { ...(options.parts ?? {}) };
	}

	moved(x: number, y: number): void {
		this._x = Number(x);
		this._y = Number(y);
	}

	private async _runTimeline(steps: readonly TimelineStep[]): Promise<void> {
		const start = Number(this.host.now());
		for (const step of steps) {
			const due = start + Number(step[step.length - 1]);
			const waitMs = due - Number(this.host.now());
			if (waitMs > 0) await this.host.sleep(waitMs);
			const kind = step[0];
			if (kind === "move") {
				this._x = Number(step[1]);
				this._y = Number(step[2]);
				await this.host.move(this._x, this._y);
			} else if (kind === "down") {
				await this.host.down(step[1] as "left" | "right" | "middle");
			} else if (kind === "up") {
				await this.host.up(step[1] as "left" | "right" | "middle");
			} else if (kind === "wheel") {
				await this.host.wheel(Number(step[1]), Number(step[2]));
			} else if (kind === "key") {
				if (step[2] === "down") await this.host.keyDown(step[1]);
				else await this.host.keyUp(step[1]);
			} else if (kind === "text") {
				await this.host.insertText(step[1]);
			}
		}
	}

	private async _callPart<T>(
		name: string,
		defaultFn: (...args: any[]) => Promise<T>,
		...args: any[]
	): Promise<T> {
		const part = this.parts[name];
		if (!part) return defaultFn(...args);
		const ctx: PartContext<T> = {
			default: (...overrideArgs: any[]) =>
				defaultFn(...(overrideArgs.length ? overrideArgs : args)),
			rng: this.rng,
			play: (steps: Iterable<TimelineStep>) =>
				this._runTimeline(validateSteps(steps)),
		};
		return (await part(this.host, ...args, ctx)) as T;
	}

	private async _defaultMove(x: number, y: number): Promise<void> {
		const sx = this._x;
		const sy = this._y;
		const tx = Number(x);
		const ty = Number(y);
		const dx = tx - sx;
		const dy = ty - sy;
		const dist = Math.hypot(dx, dy);
		if (dist < 1e-6) {
			this._x = tx;
			this._y = ty;
			return;
		}
		const speed = Math.max(0.1, Number(this.settings.mouse.speedFactor));
		const duration = Math.max(
			20.0,
			Math.min(900.0, (90.0 + dist * 0.55) / speed),
		);
		const stepsCount = Math.max(2, Math.round(duration / 10.0));
		const perpX = -dy / dist;
		const perpY = dx / dist;
		const arc = (this.rng() - 0.5) * Math.min(28.0, dist * 0.08);
		const timeline: TimelineStep[] = [];
		for (let i = 1; i <= stepsCount; i++) {
			const u = i / stepsCount;
			const eased = 3.0 * u * u - 2.0 * u * u * u;
			const bell = Math.sin(Math.PI * u) * arc;
			const px = i === stepsCount ? tx : sx + dx * eased + perpX * bell;
			const py = i === stepsCount ? ty : sy + dy * eased + perpY * bell;
			timeline.push(["move", px, py, duration * u]);
		}
		await this._runTimeline(timeline);
	}

	private async _defaultPress(
		button: "left" | "right" | "middle",
		clickCount: number,
	): Promise<void> {
		const dwell = Math.max(
			5.0,
			Number(this.settings.mouse.dwellMs) * (0.7 + 0.6 * this.rng()),
		);
		const hold = Math.max(
			12.0,
			Number(this.settings.mouse.holdMs) * (0.75 + 0.5 * this.rng()),
		);
		await this.host.sleep(dwell);
		const count = Math.max(1, Math.trunc(clickCount));
		for (let idx = 0; idx < count; idx++) {
			if (idx > 0) {
				await this.host.sleep(Math.max(30.0, hold * (0.8 + 0.4 * this.rng())));
			}
			await this.host.click(button, idx + 1, hold);
		}
	}

	private async _defaultPoint(
		box: BoundingBox,
		attempt: number,
	): Promise<readonly [number, number]> {
		const w = Math.max(1.0, Number(box.width));
		const h = Math.max(1.0, Number(box.height));
		let fx: number;
		let fy: number;
		if (attempt === 0) {
			fx = 0.35 + this.rng() * 0.3;
			fy = 0.35 + this.rng() * 0.3;
		} else {
			fx = 0.15 + this.rng() * 0.7;
			fy = 0.15 + this.rng() * 0.7;
		}
		return [Number(box.x) + w * fx, Number(box.y) + h * fy];
	}

	private async _defaultReaches(
		locator: Locator,
		x: number,
		y: number,
		_pressing: boolean,
	): Promise<string | null> {
		return (await this.host.evaluate(locator, HIT_TEST_JS, { x, y })) ?? null;
	}

	private async _defaultWheel(dx: number, dy: number): Promise<void> {
		const speed = Math.max(0.1, Number(this.settings.scroll.speedFactor));
		const stepPx = Math.max(20.0, Number(this.settings.scroll.stepPx));
		const total = Math.max(Math.abs(Number(dx)), Math.abs(Number(dy)));
		if (total < 1e-6) return;
		if (
			this.settings.scroll.device === "mouse" &&
			(this.os === "linux" || this.os === "windows") &&
			Math.abs(Number(dx)) < 1e-6
		) {
			const notches = Math.max(1, Math.round(Math.abs(Number(dy)) / 100.0));
			const sign = Number(dy) >= 0 ? 1.0 : -1.0;
			let t = 0.0;
			const timeline: TimelineStep[] = [];
			for (let i = 0; i < notches; i++) {
				timeline.push(["wheel", 0.0, sign * 100.0, t]);
				t += (28.0 + this.rng() * 24.0) / speed;
			}
			await this._runTimeline(timeline);
			return;
		}
		const n = Math.max(1, Math.min(16, Math.ceil(total / stepPx)));
		let t = 0.0;
		const timeline: TimelineStep[] = [];
		let sxRem = Number(dx);
		let syRem = Number(dy);
		for (let i = 0; i < n; i++) {
			let wx: number;
			let wy: number;
			if (i === n - 1) {
				wx = sxRem;
				wy = syRem;
			} else {
				const frac = (1.0 / (n - i)) * (0.8 + 0.4 * this.rng());
				wx = dx ? Number(dx) * frac : 0.0;
				wy = dy ? Number(dy) * frac : 0.0;
				if (Math.abs(wy) > Math.abs(syRem)) wy = syRem;
				if (Math.abs(wx) > Math.abs(sxRem)) wx = sxRem;
			}
			sxRem -= wx;
			syRem -= wy;
			if (Math.abs(wx) >= 1e-6 || Math.abs(wy) >= 1e-6) {
				timeline.push(["wheel", wx, wy, t]);
			}
			t += (28.0 + this.rng() * 24.0) / speed;
		}
		if (timeline.length) await this._runTimeline(timeline);
	}

	private async _defaultIntoView(locator: Locator): Promise<void> {
		for (let i = 0; i < 24; i++) {
			const plan = await this.host.evaluate(locator, SCROLL_PLAN_JS, {
				finishPosition: 0.45,
			});
			if (!plan || plan.inView) return;
			const deltaY = Number(plan.deltaY || 0.0);
			if (Math.abs(deltaY) < 1.0) return;
			const hoverX = plan.hoverX;
			const hoverY = plan.hoverY;
			if (
				typeof hoverX === "number" &&
				typeof hoverY === "number" &&
				Math.hypot(hoverX - this._x, hoverY - this._y) > 4.0
			) {
				await this.move(hoverX, hoverY);
			}
			const chunk = Math.max(-480.0, Math.min(480.0, deltaY));
			await this.wheel(0.0, chunk);
			await this.host.sleep(40.0 + this.rng() * 35.0);
		}
	}

	private async _defaultType(text: string): Promise<void> {
		const wpm = Math.max(5.0, Number(this.settings.typing.wpm));
		const charMs = 60000.0 / (wpm * 5.0);
		let t = 0.0;
		const timeline: TimelineStep[] = [];
		for (let idx = 0; idx < text.length; idx++) {
			const ch = text[idx];
			const hold = Math.max(
				18.0,
				Math.min(110.0, charMs * (0.35 + this.rng() * 0.25)),
			);
			let gap = charMs * (0.65 + this.rng() * 0.7);
			if (idx > 0 && this.rng() < Number(this.settings.typing.pauseRate)) {
				gap += 80.0 + this.rng() * 140.0;
			}
			timeline.push(["key", ch, "down", t]);
			timeline.push(["key", ch, "up", t + hold]);
			t += hold + gap;
		}
		if (timeline.length) await this._runTimeline(timeline);
	}

	private async _defaultKey(key: string): Promise<void> {
		const parts = key.split("+").filter(Boolean);
		if (parts.length <= 1) {
			const hold = Math.max(
				25.0,
				Number(this.settings.mouse.holdMs) * (0.7 + 0.6 * this.rng()),
			);
			await this.host.keyDown(key);
			await this.host.sleep(hold);
			await this.host.keyUp(key);
			return;
		}
		let t = 0.0;
		const timeline: TimelineStep[] = [];
		for (const mod of parts.slice(0, -1)) {
			timeline.push(["key", mod, "down", t]);
			t += 22.0 + this.rng() * 20.0;
		}
		const mainKey = parts[parts.length - 1];
		timeline.push(["key", mainKey, "down", t]);
		t += 35.0 + this.rng() * 30.0;
		timeline.push(["key", mainKey, "up", t]);
		for (const mod of parts.slice(0, -1).reverse()) {
			t += 18.0 + this.rng() * 20.0;
			timeline.push(["key", mod, "up", t]);
		}
		await this._runTimeline(timeline);
	}

	move(x: number, y: number): Promise<void> {
		return this._callPart(
			"move",
			this._defaultMove.bind(this),
			Number(x),
			Number(y),
		);
	}

	press(
		button: "left" | "right" | "middle" = "left",
		clickCount = 1,
	): Promise<void> {
		return this._callPart(
			"press",
			this._defaultPress.bind(this),
			button,
			Math.trunc(clickCount),
		);
	}

	point(box: BoundingBox, attempt = 0): Promise<Vector> {
		return this._callPart(
			"point",
			this._defaultPoint.bind(this),
			box,
			Math.trunc(attempt),
		);
	}

	reaches(
		locator: Locator,
		x: number,
		y: number,
		pressing = true,
	): Promise<string | null> {
		return this._callPart(
			"reaches",
			this._defaultReaches.bind(this),
			locator,
			Number(x),
			Number(y),
			Boolean(pressing),
		);
	}

	intoView(locator: Locator): Promise<void> {
		return this._callPart(
			"intoView",
			this._defaultIntoView.bind(this),
			locator,
		);
	}

	wheel(dx: number, dy: number): Promise<void> {
		return this._callPart(
			"wheel",
			this._defaultWheel.bind(this),
			Number(dx),
			Number(dy),
		);
	}

	type(text: string): Promise<void> {
		return this._callPart("type", this._defaultType.bind(this), text);
	}

	key(key: string): Promise<void> {
		return this._callPart("key", this._defaultKey.bind(this), key);
	}

	async clickAt(
		x: number,
		y: number,
		button: "left" | "right" | "middle" = "left",
		clickCount = 1,
	): Promise<void> {
		await this.move(x, y);
		await this.press(button, clickCount);
	}

	async click(locator: Locator, options: ClickOptions = {}): Promise<void> {
		const button = options.button ?? "left";
		const clickCount = options.clickCount ?? 1;
		const modifiers = options.modifiers ?? [];
		const position = options.position;
		const force = Boolean(options.force);
		const press = options.press ?? true;
		const timeout = options.timeout;

		await this.intoView(locator);

		const deadline =
			timeout === 0
				? null
				: Number(this.host.now()) +
					(timeout === undefined ? 30000.0 : Number(timeout));

		let attempt = 0;
		let lastReason = "element did not receive pointer events";
		while (true) {
			const plan = await this.host.evaluate(locator, SCROLL_PLAN_JS, {
				finishPosition: 0.45,
			});
			const box = plan?.region ?? plan?.box;
			if (!box) {
				lastReason = "element is not visible";
			} else {
				let lx: number;
				let ly: number;
				if (
					position &&
					typeof position.x === "number" &&
					typeof position.y === "number"
				) {
					const bbox = plan?.box ?? box;
					const borders = plan?.borders ?? [0.0, 0.0];
					lx = Number(bbox.x) + Number(borders[0]) + Number(position.x);
					ly = Number(bbox.y) + Number(borders[1]) + Number(position.y);
				} else {
					const pt = await this.point(box, attempt);
					if (Array.isArray(pt)) {
						lx = Number(pt[0]);
						ly = Number(pt[1]);
					} else {
						const vec = pt as { x: number; y: number };
						lx = Number(vec.x);
						ly = Number(vec.y);
					}
				}

				const off = await this.host.offset(locator);
				const ox = off ? Number(off[0]) : 0.0;
				const oy = off ? Number(off[1]) : 0.0;
				await this.move(ox + lx, oy + ly);

				if (force) break;

				const reason = await this.reaches(locator, lx, ly, press);
				if (reason === null) break;
				lastReason = String(reason);
			}

			attempt += 1;
			const now = Number(this.host.now());
			if (deadline !== null && now >= deadline) {
				throw new Missed(lastReason);
			}
			const stepSleep =
				deadline === null
					? 60.0
					: Math.min(60.0, Math.max(1.0, deadline - now));
			await this.host.sleep(stepSleep);
			if (deadline !== null && Number(this.host.now()) >= deadline) {
				throw new Missed(lastReason);
			}
		}

		if (press) {
			for (const mod of modifiers) await this.host.keyDown(mod);
			try {
				await this.press(button, clickCount);
			} finally {
				for (const mod of [...modifiers].reverse()) {
					await this.host.keyUp(mod);
				}
			}
		}
	}
}
