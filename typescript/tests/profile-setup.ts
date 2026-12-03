/**
 * Shared setup for profile sampler tests: validates that the bundled profile
 * model files in LOCAL_DATA/data are present and loadable.
 */
import "../src/paths.js";
import { ensureModel } from "../src/profile_sampler/index.js";
import { prerequisite } from "./prereq.js";

function prepare(): { ok: boolean; reason?: string } {
	try {
		ensureModel();
		return { ok: true };
	} catch (e) {
		const reason = `bundled model could not be loaded: ${(e as Error).message}`;
		prerequisite("profile-model", false, reason);
		return { ok: false, reason };
	}
}

/** Resolved once per test file (vitest isolates files). */
export const MODEL = prepare();
