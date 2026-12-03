import * as fs from "node:fs";
import * as path from "node:path";
import * as zlib from "node:zlib";
import { ProfileModelError } from "../exceptions.js";
import { LOCAL_DATA } from "../paths.js";

let customDataDir: string | null = null;

export function resolveDataDir(): string {
	if (customDataDir) return customDataDir;
	const envDir = process.env.AGENTBROWSER_PROFILE_DATA;
	if (envDir) return envDir;
	return path.join(LOCAL_DATA, "data");
}

export function setModelDir(dir: string): void {
	customDataDir = dir;
}

export function getDataFiles(dataDir: string = resolveDataDir()) {
	const networkFile = path.join(dataDir, "profile-network.json");
	const valuesJson = path.join(dataDir, "profile-values.json");
	const valuesData = path.join(dataDir, "profile-values.dat");
	return {
		dataDir,
		networkFile,
		valuesJson,
		valuesData,
		pairs: [
			[networkFile, `${networkFile}.zst`],
			[valuesJson, `${valuesJson}.zst`],
			[valuesData, `${valuesData}.zst`],
		] as const,
	};
}

export function assertDataPresent(dataDir: string = resolveDataDir()): void {
	const { pairs } = getDataFiles(dataDir);
	const missing: string[] = [];
	for (const [plain, compressed] of pairs) {
		if (!fs.existsSync(plain) && !fs.existsSync(compressed)) {
			missing.push(`${path.basename(plain)} (or ${path.basename(compressed)})`);
		}
	}
	if (missing.length > 0) {
		throw new ProfileModelError(
			`Missing bundled profile model files in ${dataDir}: ${missing.join(", ")}`,
		);
	}
}

export function readDecompressed(plainPath: string, zstPath: string): Buffer {
	if (fs.existsSync(plainPath)) {
		return fs.readFileSync(plainPath);
	}
	if (fs.existsSync(zstPath)) {
		return zlib.zstdDecompressSync(fs.readFileSync(zstPath));
	}
	throw new ProfileModelError(
		`Missing required profile data file: ${plainPath}`,
	);
}

export function extractJson<T = any>(plainPath: string): T {
	const buf = readDecompressed(plainPath, `${plainPath}.zst`);
	return JSON.parse(buf.toString("utf-8")) as T;
}
