/**
 * Per-channel paced input timing, run by the driver, never by the browser.
 * The TypeScript twin of python/src/agentbrowser/paced_input.py.
 *
 *     import { Agentbrowser, paced, raw } from "agentbrowser";
 *
 *     await Agentbrowser({ paced_input: true });          // paced on every channel
 *     await Agentbrowser({
 *       paced_input: {
 *         mouse: paced({ move: myMove }),
 *         scroll: raw(),
 *         settings: { typing: { wpm: 70 } },
 *         seed: 1234,
 *       },
 *     });
 *
 * Each Playwright input call reaches the page as the native event it asks for,
 * when it is sent (docs/input-dispatch.md). A channel (mouse, keyboard, scroll) is one of
 *
 *     paced()     driver-side input timing and motion actions:
 *                 paths, clicks, typing, wheel turns, and pre-click checks
 *                 (scroll into view, the point, whether it lands)
 *     raw()       Playwright's own calls, unchanged
 *
 * `paced(parts)` replaces any of the engine's parts on its channel with a function
 * of yours; the rest use defaults (_paced_input_playwright.ts). `paced_input` may be
 * null / false (every channel raw), true (every channel paced), or an object
 * per channel plus an optional `seed` and `settings`; an omitted channel is
 * paced. Nothing about it reaches the browser's config.
 */

import {
	type BoundingBox,
	type DeepPartial,
	type PacedSettings,
	type PartContext,
	resolveSettings,
	type Vector,
} from "./input_engine.js";
import { pyRepr, ValueError } from "./pycompat.js";

export const CHANNELS = ["mouse", "keyboard", "scroll"] as const;
export type Channel = (typeof CHANNELS)[number];

/** The engine parts each channel's paced() may replace. */
export const CHANNEL_PARTS: Record<Channel, readonly string[]> = {
	mouse: ["move", "press", "point", "reaches"],
	keyboard: ["type", "key"],
	scroll: ["intoView", "wheel"],
};

/**
 * What paced() takes: functions that replace engine parts, each called with
 * the page, the part's arguments and `{ default, rng, play }`.
 */
export interface PacedOptions {
	move?: (page: any, x: number, y: number, ctx: PartContext<void>) => unknown;
	press?: (
		page: any,
		button: "left" | "right" | "middle",
		clickCount: number,
		ctx: PartContext<void>,
	) => unknown;
	point?: (
		page: any,
		box: BoundingBox,
		attempt: number,
		ctx: PartContext<Vector>,
	) => Vector | Promise<Vector>;
	reaches?: (
		page: any,
		locator: any,
		x: number,
		y: number,
		pressing: boolean,
		ctx: PartContext<string | null>,
	) => string | null | Promise<string | null>;
	intoView?: (page: any, locator: any, ctx: PartContext<void>) => unknown;
	wheel?: (
		page: any,
		dx: number,
		dy: number,
		ctx: PartContext<void>,
	) => unknown;
	type?: (page: any, text: string, ctx: PartContext<void>) => unknown;
	key?: (page: any, key: string, ctx: PartContext<void>) => unknown;
}

export interface Engine {
	engine: "raw" | "paced";
	options: PacedOptions;
}

export type PacedInputSetting =
	| boolean
	| Record<string, unknown>
	| null
	| undefined;

/** Playwright's own dispatch, byte for byte. */
export function raw(): Engine {
	return { engine: "raw", options: {} };
}

/**
 * Paced input actions on the channel. Each key names a part to replace with
 * your function, called as `fn(page, ...args, { default, rng, play })`:
 *
 *     mouse     move(x, y)  press(button, clickCount)  point(box, attempt)
 *               reaches(locator, x, y, pressing)
 *     keyboard  type(text)  key(key)
 *     scroll    intoView(locator)  wheel(dx, dy)
 *
 * `default(...args)` runs the default part (with the same arguments when given
 * none), `rng()` draws from the paced_input seed's stream, and `play(steps)`
 * plays a timeline of input. Speeds and the like are `paced_input.settings`.
 */
export function paced(options: PacedOptions = {}): Engine {
	const parts = Object.values(CHANNEL_PARTS).flat();
	const unknown = Object.keys(options)
		.filter((key) => !parts.includes(key))
		.sort();
	if (unknown.length)
		throw new ValueError(
			`paced() has no part '${unknown[0]}'; the parts are ${JSON.stringify(CHANNEL_PARTS)} ` +
				"(speeds and the like are paced_input.settings)",
		);
	for (const [name, fn] of Object.entries(options))
		if (typeof fn !== "function")
			throw new ValueError(
				`paced({ ${name} }) takes the function that replaces the part, got ${pyRepr(fn)}`,
			);
	return { engine: "paced", options: { ...options } };
}

const IN_BROWSER =
	"each Playwright call is emitted directly by the driver. " +
	"Pass True, or paced() or raw() per channel (agentbrowser.paced_input)";

function asEngine(channel: Channel, value: unknown): Engine {
	const entry = value as Partial<Engine> | null;
	if (
		typeof entry !== "object" ||
		!["paced", "raw"].includes(entry?.engine as string)
	)
		throw new ValueError(
			`paced_input["${channel}"]=${pyRepr(value)} is not an engine; ${IN_BROWSER}`,
		);
	const options = entry?.options ?? {};
	if (entry?.engine === "raw") {
		if (Object.keys(options).length)
			throw new ValueError(`paced_input["${channel}"]: raw() takes no options`);
		return raw();
	}
	const engine = paced(options);
	const allowed = CHANNEL_PARTS[channel];
	const misplaced = Object.keys(options)
		.filter((key) => !allowed.includes(key))
		.sort();
	if (misplaced.length)
		throw new ValueError(
			`paced_input["${channel}"]: paced({ ${misplaced[0]} }) is not a ${channel} part; ` +
				`the ${channel} parts are ${allowed.join(", ")}`,
		);
	return engine;
}

/** A checked `paced_input` setting. */
export interface PacedInput {
	engines: Record<Channel, Engine>;
	seed?: number;
	settings: DeepPartial<PacedSettings>;
}

/**
 * The engine per channel of a `paced_input` setting, the seed if given, and
 * paced_input's settings ({} when not given).
 */
export function normalize(paced_input: unknown): PacedInput {
	const every = (engine: () => Engine) => ({
		engines: Object.fromEntries(CHANNELS.map((c) => [c, engine()])) as Record<
			Channel,
			Engine
		>,
		settings: {},
	});
	if (
		paced_input === null ||
		paced_input === undefined ||
		paced_input === false
	)
		return every(raw);
	if (paced_input === true) return every(paced);
	if (typeof paced_input !== "object" || Array.isArray(paced_input))
		throw new ValueError(`paced_input=${pyRepr(paced_input)}: ${IN_BROWSER}`);
	const setting = paced_input as Record<string, unknown>;
	const unknown = Object.keys(setting).filter(
		(key) =>
			!(CHANNELS as readonly string[]).includes(key) &&
			key !== "seed" &&
			key !== "settings",
	);
	if (unknown.length)
		throw new ValueError(
			`paced_input has no channel ${JSON.stringify(unknown)}; the channels are ${CHANNELS.join(", ")}, and "seed" and "settings"`,
		);
	const seed = (setting.seed ?? undefined) as number | undefined;
	if (
		seed !== undefined &&
		(!Number.isInteger(seed) || seed < 0 || seed >= 2 ** 32)
	)
		throw new ValueError(
			`paced_input.seed must be an integer in [0, 2**32), got ${String(seed)}`,
		);
	const settings = (setting.settings ?? {}) as DeepPartial<PacedSettings>;
	if (typeof settings !== "object" || Array.isArray(settings))
		throw new ValueError(
			`paced_input.settings must be an object of paced settings, got ${pyRepr(settings)}`,
		);
	try {
		resolveSettings(settings);
	} catch (e) {
		throw new ValueError(`paced_input.settings: ${(e as Error).message}`);
	}
	const engines = Object.fromEntries(
		CHANNELS.map((c) => [
			c,
			asEngine(c, setting[c] === undefined ? paced() : setting[c]),
		]),
	) as Record<Channel, Engine>;
	return { engines, seed, settings };
}

/** The channels of a `paced_input` setting that an engine in this process drives. */
export function drivenChannels(paced_input: unknown): Channel[] {
	const { engines } = normalize(paced_input);
	return CHANNELS.filter((c) => engines[c].engine !== "raw");
}
