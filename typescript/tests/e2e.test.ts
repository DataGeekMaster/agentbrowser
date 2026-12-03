/**
 * End-to-end: launch a real Agentbrowser build through the TypeScript API and
 * check what a page actually sees.
 *
 * Opt-in -- it needs a browser binary:
 *
 *   AGENTBROWSER_E2E=1 AGENTBROWSER_EXECUTABLE=/path/to/agentbrowser-bin pnpm test tests/e2e.test.ts
 *
 * Two kinds of assertion, deliberately kept apart:
 *
 *  - PARITY, always enforced: for each fixed profile it launches headless, as a
 *    persistent context, through launchServer() and through NewContext(), runs
 *    tests/fixtures/e2e/probe.js on a local page, then launches the PYTHON
 *    agentbrowser on the same binary with the same profile
 *    (scripts/e2e/python_probe.py, run with $AGENTBROWSER_E2E_PYTHON or the repo's
 *    .venv) and requires the same AGENTBROWSER_CONFIG and the same probe result. This is
 *    the claim this package makes, and it holds on any binary.
 *
 *  - THE BROWSER HONOURS THE CONFIG: navigator/screen/window/fonts/timezone/
 *    voices/WebGL on the page equal what the launcher sent. That is the
 *    browser's half of the contract, so it is only asserted on a binary that
 *    knows every key the launcher sets (its properties.json lists them). An
 *    older binary -- the published release, on a driver-only pull request, while
 *    the launcher is ahead of it -- ignores the keys it does not know, exactly
 *    as pythonlib's "Skipping unknown patch" says. That is the
 *    "binary-config-keys" prerequisite: missing in CI, it fails unless the job
 *    lists it in AGENTBROWSER_TEST_ALLOW_MISSING.
 */
import { spawn } from "node:child_process";
import * as fs from "node:fs";
import * as http from "node:http";
import type { AddressInfo } from "node:net";
import * as os from "node:os";
import * as path from "node:path";
import { fileURLToPath } from "node:url";
import AdmZip from "adm-zip";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { speechdVoices } from "../src/browser_profiles.js";
import { PYTHON as GOLDEN_PYTHON } from "./golden-setup.js";
import { prerequisite } from "./prereq.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "..", "..");
const EXECUTABLE = process.env.AGENTBROWSER_EXECUTABLE ?? "";
const ENABLED = process.env.AGENTBROWSER_E2E === "1" && Boolean(EXECUTABLE);
const PYTHON = process.env.AGENTBROWSER_E2E_PYTHON ?? GOLDEN_PYTHON;
const PROBE = fs.readFileSync(
	path.join(HERE, "fixtures", "e2e", "probe.js"),
	"utf-8",
);
const INPUTS = JSON.parse(
	fs.readFileSync(
		path.join(HERE, "fixtures", "launch", "inputs.json"),
		"utf-8",
	),
);

/** The fixed profiles: a sampled profile and a cross-OS preset. */
const PROFILES: Record<string, Record<string, any>> = {
	sampled_linux_de: {
		profile: INPUTS.profiles.linux,
		os: "linux",
		locale: "de-DE",
		config: { timezone: "Asia/Tokyo" },
	},
	preset_windows_fr: {
		profile_preset: INPUTS.presets.windows,
		locale: "fr-FR",
		config: { timezone: "Europe/Paris" },
	},
};

/** Config keys the binary under test does not know (see the header). */
function unknownToBinary(config: Record<string, any>): string[] {
	const dir = path.dirname(EXECUTABLE);
	const candidates = [
		path.join(dir, "properties.json"),
		path.join(dir, "..", "Resources", "properties.json"), // macOS bundle
	];
	const file = candidates.find((f) => fs.existsSync(f));
	if (!file) return ["<no properties.json beside the binary>"];
	const known = new Set(
		JSON.parse(fs.readFileSync(file, "utf-8")).map((p: any) => p.property),
	);
	return Object.keys(config).filter((k) => !known.has(k));
}

/** Whether the binary knows every key in `config` (a prerequisite). */
function binaryKnows(config: Record<string, any>): boolean {
	const missing = unknownToBinary(config);
	return prerequisite(
		"binary-config-keys",
		!missing.length,
		`binary predates the launcher; it does not know: ${missing.join(", ")}`,
	);
}

/**
 * The locales the binary under test packages (res/multilocale.txt): loose in
 * an unpackaged dist/bin, inside omni.ja in a packaged build. A emulated locale
 * the binary does not package falls back to en-US -- browser/scripts/package.py adds the
 * langpacks, so a packaged release has them and CI's unpackaged dist/bin does
 * not. null when it cannot be read.
 */
function packagedLocales(): string[] | null {
	const dir = path.dirname(EXECUTABLE);
	try {
		const loose = path.join(dir, "res", "multilocale.txt");
		const text = fs.existsSync(loose)
			? fs.readFileSync(loose, "utf-8")
			: new AdmZip(path.join(dir, "omni.ja"))
					.getEntry("res/multilocale.txt")
					?.getData()
					.toString("utf-8");
		return text
			? text
					.split(",")
					.map((l) => l.trim())
					.filter(Boolean)
			: null;
	} catch {
		return null;
	}
}

let server: http.Server;
let url = "";
/** The User-Agent header of the last request the probe page served. */
let lastRequestUserAgent = "";

beforeAll(async () => {
	if (!ENABLED) return;
	server = http.createServer((req, res) => {
		lastRequestUserAgent = req.headers["user-agent"] ?? "";
		res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
		res.end(
			"<!doctype html><html><head><title>probe</title></head><body>probe</body></html>",
		);
	});
	await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
	url = `http://127.0.0.1:${(server.address() as AddressInfo).port}/`;
});

afterAll(async () => {
	if (server) await new Promise((resolve) => server.close(resolve));
});

function configOf(options: Record<string, any>): Record<string, any> {
	const env = options.env as Record<string, string>;
	return JSON.parse(
		Object.keys(env)
			.filter((k) => k.startsWith("AGENTBROWSER_CONFIG_"))
			.sort((a, b) => Number(a.split("_").pop()) - Number(b.split("_").pop()))
			.map((k) => env[k])
			.join(""),
	);
}

function kwargsFor(profileName: string): Record<string, any> {
	return {
		...structuredClone(PROFILES[profileName]),
		executable_path: EXECUTABLE,
		headless: true,
		suppress_warnings: true,
	};
}

/**
 * Give a headful page focus and wait until it has it. One bringToFront() on a
 * bare Xvfb, with no window manager, sometimes left the window unfocused, and
 * Firefox holds enumerateDevices() until the document has focus.
 */
async function focusPage(page: any): Promise<void> {
	for (let i = 0; i < 50; i++) {
		await page.bringToFront();
		if (await page.evaluate("document.hasFocus()")) return;
		await new Promise((r) => setTimeout(r, 200));
	}
	throw new Error("the headful page never got focus on Xvfb");
}

async function probePage(page: any): Promise<any> {
	await page.goto(url);
	// Python's evaluate() calls a function-source string; JS's evaluates it as
	// an expression, so call it explicitly.
	return page.evaluate(`(${PROBE})()`);
}

/**
 * Run the Python side. Asynchronously: the probe page is served from this
 * process, so blocking the event loop would hang Python's page.goto().
 */
function pythonProbe(
	mode: string,
	kwargs: Record<string, any>,
	extra: Record<string, any> = {},
): Promise<any> {
	return new Promise((resolve, reject) => {
		const child = spawn(
			PYTHON,
			[path.join(REPO, "typescript", "scripts", "e2e", "python_probe.py")],
			{
				stdio: ["pipe", "pipe", "pipe"],
			},
		);
		let stdout = "";
		let stderr = "";
		child.stdout.on("data", (d) => {
			stdout += d;
		});
		child.stderr.on("data", (d) => {
			stderr += d;
		});
		child.on("error", reject);
		child.on("close", (code) => {
			if (code !== 0) {
				reject(new Error(`python probe failed (${code}): ${stderr}`));
				return;
			}
			try {
				resolve(JSON.parse(stdout));
			} catch (err) {
				reject(
					new Error(
						`python probe printed non-JSON (${err}): ${stdout.slice(0, 500)}`,
					),
				);
			}
		});
		child.stdin.end(JSON.stringify({ mode, url, kwargs, ...extra }));
	});
}

/**
 * `promise`, or a rejection naming the step after `ms`. A hung launch otherwise
 * surfaces only as vitest's whole-test timeout, which says nothing about where.
 */
function step<T>(what: string, promise: Promise<T>, ms = 60_000): Promise<T> {
	let timer: NodeJS.Timeout | undefined;
	return Promise.race([
		promise,
		new Promise<never>((_, reject) => {
			timer = setTimeout(
				() => reject(new Error(`${what}: did not complete in ${ms / 1000} s`)),
				ms,
			);
		}),
	]).finally(() => clearTimeout(timer));
}

/**
 * The probe minus the canvas hash. A rendered canvas's PNG carries a
 * per-session chunk (baseline protection's EfficientCanvasRandomization), so
 * two launches of the same config compare by its size; a covered one by being
 * covered, since its size is random too.
 */
function stable(probe: any): any {
	const { canvasHash, ...rest } = probe;
	return { ...rest, canvasSize: String(canvasHash).split(":").at(-1) };
}

/** What the page must report for a config the launcher sent. */
function expectMatchesConfig(
	probe: any,
	config: Record<string, any>,
	headful = false,
) {
	expect(probe.navigator.userAgent).toBe(config["navigator.userAgent"]);
	expect(probe.navigator.platform).toBe(config["navigator.platform"]);
	if ("navigator.oscpu" in config)
		expect(probe.navigator.oscpu).toBe(config["navigator.oscpu"]);
	expect(probe.navigator.hardwareConcurrency).toBe(
		config["navigator.hardwareConcurrency"],
	);
	expect(probe.navigator.webdriver).toBe(false);
	// DNT / GPC follow stock Firefox unless the caller set them.
	expect(probe.navigator.doNotTrack).toBe("unspecified");
	expect(probe.navigator.globalPrivacyControl).toBe(false);
	for (const key of [
		"width",
		"height",
		"availWidth",
		"availHeight",
		"colorDepth",
	]) {
		if (`screen.${key}` in config)
			expect(probe.screen[key], `screen.${key}`).toBe(config[`screen.${key}`]);
	}
	for (const key of ["outerWidth", "outerHeight"]) {
		if (`window.${key}` in config)
			expect(probe.window[key], `window.${key}`).toBe(config[`window.${key}`]);
	}
	expect(probe.intl.timeZone).toBe(config.timezone);
	const lang = [config["locale:language"], config["locale:region"]].join("-");
	const packaged = packagedLocales();
	const hasLocale =
		packaged === null ||
		packaged.includes(lang) ||
		packaged.includes(config["locale:language"]);
	if (
		prerequisite(
			"packaged-locales",
			hasLocale,
			`the binary packages ${packaged?.join(",")}, not ${lang}`,
		)
	) {
		expect(probe.navigator.language).toBe(lang);
		expect(probe.intl.locale).toBe(lang);
	}
	// Fonts: every probed family the profile lists resolves; the others don't.
	const claimed = new Set<string>(config.fonts);
	for (const [family, present] of Object.entries(probe.fonts)) {
		if (!claimed.has(family))
			expect(present, `${family} unexpectedly present`).toBe(false);
	}
	// Voices: exactly the profile's list, never the host's. A Linux profile
	// carries its speech-dispatcher voices as a grid (`voices:speechd`).
	const claimedVoices: string[] = config["voices:speechd"]
		? speechdVoices(config["voices:speechd"]).map(([name]) => name)
		: config.voices.map((v: any) => v.name);
	expect(probe.voices.map((v: string) => v.split("|")[0]).sort()).toEqual(
		claimedVoices.sort(),
	);
	if (probe.webgl) {
		expect(probe.webgl.vendor).toBe(config["webGl:vendor"]);
		expect(probe.webgl.renderer).toBe(config["webGl:renderer"]);
	}
	// Playwright's media emulation is off, so the host answers: headless is
	// light; headful follows the desktop theme.
	if (!headful) expect(probe.media.colorScheme).toBe("light");
	// Stock Firefox's max_entries: the history starts at 1.
	expect(probe.historyLength).toBe(1);
	// The storage quota is the stock-profile disk's, not the temp dir's.
	expect(typeof probe.storageQuota).toBe("number");
	// Media devices: the profile's, never the host's. Before any grant stock
	// Firefox lists one entry per input kind the machine has and no outputs,
	// so a speaker-only profile lists nothing.
	expect(config["mediaDevices:enabled"]).toBe(true);
	const inputKinds: string[] = [];
	if (config["mediaDevices:micros"] > 0) inputKinds.push("audioinput");
	if (config["mediaDevices:webcams"] > 0) inputKinds.push("videoinput");
	expect(probe.mediaDevices).toEqual(inputKinds);
}

describe.runIf(ENABLED)(
	"e2e: the TS launcher drives a real Agentbrowser",
	() => {
		let mods: {
			sync: typeof import("../src/sync_api.js");
			server: typeof import("../src/server.js");
			utils: typeof import("../src/utils.js");
			warnings: typeof import("../src/warnings.js");
		};
		const results: Record<string, any> = {};

		beforeAll(async () => {
			mods = {
				sync: await import("../src/sync_api.js"),
				server: await import("../src/server.js"),
				utils: await import("../src/utils.js"),
				warnings: await import("../src/warnings.js"),
			};
		});

		for (const profileName of Object.keys(PROFILES)) {
			describe(profileName, () => {
				it("builds the same AGENTBROWSER_CONFIG as Python", async () => {
					const { result } = await mods.warnings.recordWarnings(() =>
						mods.utils.launchOptions(kwargsFor(profileName)),
					);
					const config = configOf(result as Record<string, any>);
					results[`${profileName}:config`] = config;
					const py = await pythonProbe("config-only", kwargsFor(profileName));
					expect(config).toEqual(py.config);
				}, 240_000);

				it("headless: the page sees the configured profile, same as Python", async () => {
					const { result: browser } = await mods.warnings.recordWarnings(() =>
						mods.sync.Agentbrowser(kwargsFor(profileName)),
					);
					let probe: any;
					try {
						const page = await (browser as any).newPage();
						probe = await probePage(page);
					} finally {
						await (browser as any).close();
					}
					results[`${profileName}:headless`] = probe;

					// A second launch of the same profile presents the same device.
					const { result: again } = await mods.warnings.recordWarnings(() =>
						mods.sync.Agentbrowser(kwargsFor(profileName)),
					);
					try {
						expect(
							stable(await probePage(await (again as any).newPage())),
						).toEqual(stable(probe));
					} finally {
						await (again as any).close();
					}

					const py = await pythonProbe("headless", kwargsFor(profileName));
					expect(stable(probe)).toEqual(stable(py.probe));
				}, 240_000);

				it("persistent context: same profile, same as Python", async () => {
					const profile = fs.mkdtempSync(
						path.join(os.tmpdir(), "agentbrowser-e2e-profile-"),
					);
					let probe: any;
					try {
						const { result: context } = await mods.warnings.recordWarnings(() =>
							mods.sync.Agentbrowser({
								...kwargsFor(profileName),
								persistent_context: true,
								user_data_dir: profile,
							}),
						);
						try {
							const page = await (context as any).newPage();
							probe = await probePage(page);
						} finally {
							await (context as any).close();
						}
					} finally {
						fs.rmSync(profile, { recursive: true, force: true });
					}
					results[`${profileName}:persistent`] = probe;

					const py = await pythonProbe("persistent", kwargsFor(profileName));
					expect(stable(probe)).toEqual(stable(py.probe));
				}, 240_000);

				it("launchServer: a connected client sees the same profile", async () => {
					const { firefox } = await import("playwright-core");
					const { result: bs } = await mods.warnings.recordWarnings(() =>
						mods.server.launchServer(kwargsFor(profileName)),
					);
					const browserServer = bs as import("playwright-core").BrowserServer;
					let probe: any;
					try {
						const browser = await firefox.connect(browserServer.wsEndpoint());
						try {
							// A remote client gets plain Playwright: no Agentbrowser defaults,
							// so ask for them explicitly (as a Python client would).
							const config = results[`${profileName}:config`];
							const overridesWindow = Object.keys(config).some((k) =>
								/^(window\.(outer|inner)|document\.body\.client)/.test(k),
							);
							const page = await browser.newPage({
								...(overridesWindow ? { viewport: null } : {}),
								...mods.utils.STOCK_MEDIA_DEFAULTS,
							});
							probe = await probePage(page);
						} finally {
							await browser.close();
						}
					} finally {
						await browserServer.close();
					}
					results[`${profileName}:server`] = probe;
					expect(stable(probe)).toEqual(
						stable(results[`${profileName}:headless`]),
					);
				}, 240_000);

				it("NewContext: a per-context profile, same as Python", async () => {
					// A different profile from the launch one, so a context that
					// inherited the browser's profile would be caught. Another
					// device's contexts need the canvas covered: an uncovered browser
					// binds its contexts to the host's OS and GPU.
					const preset =
						profileName === "sampled_linux_de"
							? INPUTS.presets.windows
							: INPUTS.presets.macos;
					const kwargs = { ...kwargsFor(profileName), canvas_isolation: true };
					const { result: browser } = await mods.warnings.recordWarnings(() =>
						mods.sync.Agentbrowser(kwargs),
					);
					let probe: any;
					let second: any;
					try {
						const context = await mods.sync.NewContext(browser as any, {
							preset,
						});
						probe = await probePage(await context.newPage());
						// The HTTP header must tell the same story as navigator: a
						// context that dropped its userAgent option sent the
						// browser's own UA here while navigator was emulated.
						expect(lastRequestUserAgent).toBe(probe.navigator.userAgent);
						// Contexts are isolated: another preset, another device.
						const other = await mods.sync.NewContext(browser as any, {
							preset: INPUTS.presets.linux,
						});
						second = await probePage(await other.newPage());
					} finally {
						await (browser as any).close();
					}
					const launch = results[`${profileName}:headless`];
					expect(probe.navigator.userAgent).not.toBe(
						launch.navigator.userAgent,
					);
					expect(second.navigator.userAgent).not.toBe(
						probe.navigator.userAgent,
					);

					// Per-context isolation noise is drawn fresh in both launchers, so
					// compare the profile properties themselves.
					const profileOf = (p: any) => ({
						navigator: p.navigator,
						screen: p.screen,
						timeZone: p.intl.timeZone,
						webgl: p.webgl,
					});
					const py = await pythonProbe("context", kwargs, { preset });
					expect(profileOf(probe)).toEqual(profileOf(py.probe));
				}, 240_000);

				it("the browser honours the config (headless, persistent, launchServer)", async (ctx) => {
					const config = results[`${profileName}:config`];
					if (!binaryKnows(config)) return ctx.skip();
					for (const mode of ["headless", "persistent", "server"]) {
						expect(results[`${profileName}:${mode}`], mode).toBeTruthy();
						expectMatchesConfig(results[`${profileName}:${mode}`], config);
					}
					// A persistent profile presents the same device as a throwaway one.
					// (beta.30 did not: its storage quota was Firefox's pinned 10 GiB
					// headless vs the disk limit in a profile dir.)
					expect(stable(results[`${profileName}:persistent`])).toEqual(
						stable(results[`${profileName}:headless`]),
					);
				});

				it.runIf(
					profileName === "sampled_linux_de" && process.platform === "linux",
				)(
					"pin_cpu_cores: the browser runs on as many cores as it reports",
					async () => {
						const selfCores = () =>
							fs
								.readFileSync("/proc/self/status", "utf-8")
								.match(/Cpus_allowed_list:\s*(.+)/)?.[1];
						const before = selfCores();
						const { result: browser } = await mods.warnings.recordWarnings(() =>
							mods.sync.Agentbrowser({
								...kwargsFor(profileName),
								pin_cpu_cores: true,
							}),
						);
						try {
							const page = await (browser as any).newPage();
							await page.goto(url);
							const reported = await page.evaluate(
								"navigator.hardwareConcurrency",
							);
							// The launching process got its cores back...
							expect(selfCores()).toBe(before);
							// ...and the browser it spawned runs on exactly `reported` cores.
							const { parseCpuList } = await import("../src/cpu_affinity.js");
							const children = fs
								.readFileSync(
									`/proc/${process.pid}/task/${process.pid}/children`,
									"utf-8",
								)
								.trim()
								.split(/\s+/)
								.filter((pid) => {
									try {
										// By file, not name: a build's agentbrowser-bin is a symlink, so
										// the process is called whatever it was launched through.
										return (
											fs.readlinkSync(`/proc/${pid}/exe`) ===
											fs.realpathSync(EXECUTABLE)
										);
									} catch {
										return false;
									}
								});
							expect(children.length).toBeGreaterThan(0);
							for (const pid of children) {
								const list =
									fs
										.readFileSync(`/proc/${pid}/status`, "utf-8")
										.match(/Cpus_allowed_list:\s*(.+)/)?.[1] ?? "";
								expect(parseCpuList(list)).toHaveLength(reported);
							}
						} finally {
							await (browser as any).close();
						}
					},
					240_000,
				);

				it.runIf(
					profileName === "sampled_linux_de" && process.platform === "linux",
				)(
					"headless: 'virtual' runs headful on a private Xvfb and tears it down",
					async () => {
						const { result: browser } = await step(
							"virtual: launch (Xvfb + headful browser)",
							mods.warnings.recordWarnings(() =>
								mods.sync.Agentbrowser({
									...kwargsFor(profileName),
									headless: "virtual",
								}),
							),
						);
						const display = (browser as any)._virtualDisplay;
						expect(display).toBeTruthy();
						let probe: any;
						try {
							const page = await step(
								"virtual: newPage",
								(browser as any).newPage(),
							);
							// Firefox defers enumerateDevices() until the document has
							// focus state. Headless simulates focus; a headful window
							// on a bare Xvfb only sometimes gets it, so the probe hung on
							// some runs. A user's window has focus: give it one.
							await step("virtual: goto", page.goto(url));
							await step("virtual: focus", focusPage(page));
							probe = await step(
								"virtual: probe the page",
								page.evaluate(`(${PROBE})()`),
							);
							// The config this launch sent: Xvfb can render on another
							// device than headless, and the profile matches the one the
							// canvas renders on.
							const { result: options } = await mods.warnings.recordWarnings(
								async () =>
									mods.utils.launchOptions({
										...kwargsFor(profileName),
										headless: false,
										virtual_display: await display.get(),
									}),
							);
							results[`${profileName}:virtualConfig`] = configOf(
								options as Record<string, any>,
							);
						} finally {
							await step("virtual: close", (browser as any).close());
						}
						// close() killed the Xvfb it spawned.
						expect(display.proc ?? null).toBeNull();
						results[`${profileName}:virtual`] = probe;

						// Parity: Python's headless="virtual" on the same binary.
						const py = await pythonProbe("virtual", kwargsFor(profileName));
						expect(stable(probe)).toEqual(stable(py.probe));
					},
					240_000,
				);

				it.runIf(
					profileName === "sampled_linux_de" && process.platform === "linux",
				)(
					"the browser honours the config headful, as it does headless",
					async (ctx) => {
						const config = results[`${profileName}:virtualConfig`];
						if (!binaryKnows(config)) return ctx.skip();
						const probe = results[`${profileName}:virtual`];
						expect(probe, "the virtual-display test ran").toBeTruthy();
						expectMatchesConfig(probe, config, true);
						// A headful window presents the same device as headless, but
						// for the GPU when the display renders on another one (Xvfb
						// renders in software): then WebGL and the canvas follow it.
						// On a runner with no media hardware, published beta.31 never
						// settled enumerateDevices() headful while headless answered.
						const headlessConfig = results[`${profileName}:config`];
						const part = (c: Record<string, any>, gpu: boolean) =>
							Object.fromEntries(
								Object.entries(c).filter(([k]) => /^webGl2?:/.test(k) === gpu),
							);
						expect(part(config, false)).toEqual(part(headlessConfig, false));
						const sameGpu =
							JSON.stringify(part(config, true)) ===
							JSON.stringify(part(headlessConfig, true));
						const deviceOf = (p: any) => {
							const { media: _media, ...rest } = stable(p);
							if (sameGpu) return rest;
							const {
								webgl: _webgl,
								canvasSize: _canvas,
								...unrendered
							} = rest;
							return unrendered;
						};
						expect(deviceOf(probe)).toEqual(
							deviceOf(results[`${profileName}:headless`]),
						);
					},
					240_000,
				);
			});
		}
	},
);
