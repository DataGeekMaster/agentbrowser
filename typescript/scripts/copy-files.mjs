// Copy DATA_FILES (src/paths.ts) from python/src/agentbrowser/ into dist/data-files/.
// Runs after tsc, so the list comes from the compiled paths.js.
import * as fs from "node:fs";
import * as path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const PYTHON_DATA = path.resolve(ROOT, "..", "python", "src", "agentbrowser");
const DATA = path.join(ROOT, "dist", "data-files");

fs.rmSync(DATA, { recursive: true, force: true });
const { DATA_FILES } = await import(
	pathToFileURL(path.join(ROOT, "dist", "paths.js")).href
);
fs.mkdirSync(DATA, { recursive: true });
for (const name of DATA_FILES) {
	const dest = path.join(DATA, name);
	fs.mkdirSync(path.dirname(dest), { recursive: true });
	fs.copyFileSync(path.join(PYTHON_DATA, name), dest);
}
console.log(
	`copied ${DATA_FILES.length} data files from python/src/agentbrowser -> dist/data-files`,
);
