import { ProfileModelError } from "../exceptions.js";
import { getDataFiles, readDecompressed } from "./model_data.js";

const B85_ALPHABET =
	"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%&()*+-;<=>?@^_`{|}~";
const B85_DEC = new Int16Array(256).fill(-1);
for (let i = 0; i < B85_ALPHABET.length; i++) {
	B85_DEC[B85_ALPHABET.charCodeAt(i)] = i;
}

/**
 * Decode RFC1924 / Python `base64.b85decode` ASCII string to raw bytes.
 */
export function b85decode(s: string): Buffer {
	const padding = (5 - (s.length % 5)) % 5;
	const padded = padding ? s + "~".repeat(padding) : s;
	const out = Buffer.allocUnsafe((padded.length / 5) * 4);
	for (let i = 0, o = 0; i < padded.length; i += 5, o += 4) {
		let acc = 0;
		for (let j = 0; j < 5; j++) {
			const code = padded.charCodeAt(i + j);
			const digit = code < 256 ? B85_DEC[code] : -1;
			if (digit < 0) {
				throw new Error(`bad base85 character at position ${i + j}`);
			}
			acc = acc * 85 + digit;
		}
		if (acc > 0xffffffff) {
			throw new Error(`base85 overflow in hunk starting at byte ${i}`);
		}
		out.writeUInt32BE(acc, o);
	}
	return padding ? out.subarray(0, out.length - padding) : out;
}

export function base85ToInt(s: string): number {
	const buf = b85decode(s);
	let val = 0;
	for (let i = 0; i < buf.length; i++) {
		val = val * 256 + buf[i];
	}
	return val;
}

export type ValuePair = [string, number];

function parseOrderedJsonPairs(raw: string): ValuePair[] {
	const pairs: ValuePair[] = [];
	for (const match of raw.matchAll(/"((?:[^"\\]|\\.)*)"\s*:\s*(\d+)/g)) {
		const rawKey = match[1];
		const key = rawKey.includes("\\")
			? (JSON.parse(`"${rawKey}"`) as string)
			: rawKey;
		pairs.push([key, Number(match[2])]);
	}
	return pairs;
}

export class ValueStore {
	readonly pairs: ValuePair[];
	readonly dataBuf: Buffer;

	constructor(dataDir?: string) {
		const { valuesJson, valuesData } = getDataFiles(dataDir);
		const rawJson = readDecompressed(valuesJson, `${valuesJson}.zst`).toString(
			"utf-8",
		);
		this.pairs = parseOrderedJsonPairs(rawJson);
		this.dataBuf = readDecompressed(valuesData, `${valuesData}.zst`);
	}

	lookupValue(index: string): string {
		const idx = base85ToInt(index);
		const pair = this.pairs[idx];
		if (!pair) {
			throw new ProfileModelError(
				`Invalid profile value index '${index}' (${idx})`,
			);
		}
		const [offsetHex, length] = pair;
		const offset = Number.parseInt(offsetHex, 16);
		return this.dataBuf.subarray(offset, offset + length).toString("utf-8");
	}

	lookupValueList(indexList: Iterable<string>): string[] {
		const indices = Array.from(indexList);
		const out = new Array<string>(indices.length);
		const sorted = indices
			.map((token, pos) => ({ idx: base85ToInt(token), token, pos }))
			.sort((a, b) => a.idx - b.idx);
		for (const item of sorted) {
			const pair = this.pairs[item.idx];
			if (!pair) {
				throw new ProfileModelError(
					`Invalid profile value index '${item.token}' (${item.idx})`,
				);
			}
			const [offsetHex, length] = pair;
			const offset = Number.parseInt(offsetHex, 16);
			out[item.pos] = this.dataBuf
				.subarray(offset, offset + length)
				.toString("utf-8");
		}
		return out;
	}
}
