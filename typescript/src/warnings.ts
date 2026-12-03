/**
 * Configuration and fallback warnings, and the warning channel the launcher reports through.
 *
 * TypeScript twin of python/src/agentbrowser/_warnings.py. The messages are read
 * from the same warnings.yml the Python package ships, so both launchers say
 * the same thing.
 *
 * Python routes these through the `warnings` module; the Node equivalent is
 * `process.emitWarning`, which prints `(node:<pid>) <Category>: <message>` to
 * stderr and fires `process.on("warning")`. Python's
 * `warnings.catch_warnings(record=True)` is `recordWarnings()` here.
 */
import { AsyncLocalStorage } from "node:async_hooks";
import * as os from "node:os";
import { LIBRARY_VERSION } from "./__version__.js";
import { AgentbrowserNotInstalled } from "./exceptions.js";
import { loadDataFile } from "./paths.js";
import { installedVerStr } from "./pkgman.js";

let warningsData: Record<string, string> | undefined;

/** warnings.yml, loaded once. */
export function loadWarnings(): Record<string, string> {
	warningsData ??= loadDataFile<Record<string, string>>("warnings.yml");
	return warningsData;
}

export interface RecordedWarning {
	category: string;
	message: string;
}

const recorder = new AsyncLocalStorage<RecordedWarning[]>();

/**
 * Emit a warning. While a `recordWarnings()` block is active the warning is
 * captured instead of printed, as Python's catch_warnings(record=True) does.
 */
export function warn(message: string, category = "RuntimeWarning"): void {
	const captured = recorder.getStore();
	if (captured) {
		captured.push({ category, message });
		return;
	}
	process.emitWarning(message, { type: category });
}

/**
 * Run `fn`, capturing every warning it emits (sync or async) instead of
 * printing it. Scoped by AsyncLocalStorage, so concurrent work outside the
 * block is not captured; nested blocks capture into the innermost one.
 */
export async function recordWarnings<T>(
	fn: () => T | Promise<T>,
): Promise<{ result?: T; error?: unknown; warnings: RecordedWarning[] }> {
	const captured: RecordedWarning[] = [];
	try {
		return { result: await recorder.run(captured, fn), warnings: captured };
	} catch (error) {
		return { error, warnings: captured };
	}
}

/**
 * Emitted when a caller has a setting enabled that may cause compatibility or consistency issues.
 */
export class ConfigWarning extends Error {
	constructor(message: string) {
		super(message);
		this.name = "ConfigWarning";
	}

	/**
	 * Warns the caller if a passed parameter may cause configuration inconsistencies.
	 */
	static warn(warningKey: string, suppressWarnings?: boolean): void {
		let warning = loadWarnings()[warningKey];
		if (suppressWarnings) {
			return;
		}
		if (suppressWarnings !== undefined) {
			warning += "\nIf this is intentional, pass `suppress_warnings=True`.";
		}
		warn(warning, "ConfigWarning");
	}
}

function browserVersion(): string {
	try {
		return installedVerStr();
	} catch (error) {
		if (error instanceof AgentbrowserNotInstalled) return "not installed";
		throw error;
	}
}

/**
 * Emitted when part of a profile could not be drawn and a substitute was used.
 */
export class FallbackWarning extends Error {
	constructor(message: string) {
		super(message);
		this.name = "FallbackWarning";
	}

	/**
	 * Warns that `what` failed with `error` and the profile uses `instead`,
	 * with a block of versions and the error for the user to paste into an issue.
	 */
	static warn(
		what: string,
		instead: string,
		error: unknown,
		profileId?: string | null,
	): void {
		const lines = [
			`agentbrowser: ${LIBRARY_VERSION} (npm)`,
			`browser: ${browserVersion()}`,
			`os: ${os.type()}-${os.release()}-${os.arch()}`,
			`node: ${process.versions.node}`,
			`error: ${error instanceof Error ? `${error.name}: ${error.message}` : String(error)}`,
		];
		if (profileId) lines.push(`profile: ${profileId}`);
		const values: Record<string, string> = {
			what,
			instead,
			report: lines.map((line) => `    ${line}`).join("\n"),
		};
		warn(
			loadWarnings().fallback.replace(
				/\{(what|instead|report)\}/g,
				(_, key: string) => values[key],
			),
			"FallbackWarning",
		);
	}
}
