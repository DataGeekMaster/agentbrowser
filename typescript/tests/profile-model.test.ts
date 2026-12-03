/**
 * Verifies the bundled profile model archives ship and initialize cleanly.
 */
import * as fs from "node:fs";
import * as path from "node:path";
import { describe, expect, it } from "vitest";
import { DATA_FILES, LOCAL_DATA } from "../src/paths.js";
import { ensureModel, generate } from "../src/profile_sampler/index.js";

describe("bundled profile model", () => {
	it("ships the zstd profile model files in LOCAL_DATA", () => {
		const bundled = DATA_FILES.filter((f) => f.startsWith("data/"));
		expect(bundled).toEqual([
			"data/profile-network.json.zst",
			"data/profile-values.dat.zst",
			"data/profile-values.json.zst",
		]);
		for (const file of bundled) {
			expect(fs.existsSync(path.join(LOCAL_DATA, file))).toBe(true);
		}
	});

	it("initializes and samples a Firefox profile", () => {
		ensureModel();
		const profile = generate({ browser: "Firefox", os: "Linux" });
		expect(profile).toBeDefined();
		expect(profile.navigator?.userAgent).toContain("Firefox");
	});
});
