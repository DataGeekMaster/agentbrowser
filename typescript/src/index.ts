/**
 * Public API. Mirrors python/src/agentbrowser/__init__.py (Agentbrowser, NewBrowser,
 * NewContext, their Async* twins, DefaultAddons, launch_options), plus the
 * package-management and server helpers the TS port has always exported.
 */
import "./node-floor.js";

export { attach } from "./_paced_input_playwright.js";
export type { DefaultAddon } from "./addons.js";
export { DefaultAddons } from "./addons.js";
export {
	AsyncAgentbrowser,
	AsyncNewBrowser,
	AsyncNewContext,
} from "./async_api.js";
export {
	generateContextProfile,
	getRandomPreset,
	loadPresets,
	Screen,
} from "./browser_profiles.js";
export {
	findInstalledVersion,
	listInstalled,
	printTree,
} from "./multiversion.js";
export {
	type PacedInputSetting,
	type PacedOptions,
	paced,
	raw,
} from "./paced_input.js";
export { INSTALL_DIR, OS_NAME } from "./paths.js";
export { AgentbrowserFetcher, installedVerStr, RepoConfig } from "./pkgman.js";
export { type LaunchServerOptions, launchServer } from "./server.js";
export {
	Agentbrowser,
	type Headless,
	NewBrowser,
	type NewBrowserOptions,
	NewContext,
	type NewContextOptions,
} from "./sync_api.js";
export {
	type LaunchOptions,
	launchOptions,
	launchOptions as launch_options,
} from "./utils.js";
export { VirtualDisplay } from "./virtdisplay.js";
export { ConfigWarning, FallbackWarning } from "./warnings.js";
