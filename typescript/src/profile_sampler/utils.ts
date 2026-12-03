import {
	InvalidConstraints,
	InvalidNode,
	NodePathError,
	RestrictiveConstraints,
	SamplerError,
} from "./exceptions.js";
import { assertDataPresent, setModelDir } from "./model_data.js";
import type { BayesianNetwork } from "./network.js";
import { BayesianNetwork as NetworkClass } from "./network.js";
import { ValueStore } from "./unpacker.js";

let cachedNetwork: BayesianNetwork | null = null;
let cachedDir: string | null = null;

export function ensureModel(dataDir?: string): BayesianNetwork {
	if (dataDir) {
		setModelDir(dataDir);
	}
	const targetDir = dataDir ?? null;
	if (!cachedNetwork || (targetDir !== null && targetDir !== cachedDir)) {
		assertDataPresent(dataDir);
		const store = new ValueStore(dataDir);
		cachedNetwork = NetworkClass.fromDataDir(store, dataDir);
		cachedDir = dataDir ?? "default";
	}
	return cachedNetwork;
}

export function getNetwork(): BayesianNetwork {
	if (!cachedNetwork) {
		if (process.env.AGENTBROWSER_SAMPLER_NO_INIT) {
			throw new SamplerError(
				"AGENTBROWSER_SAMPLER_NO_INIT is enabled. Cannot access profile model.",
			);
		}
		return ensureModel();
	}
	return cachedNetwork;
}

export function isPlainObject(v: unknown): v is Record<string, any> {
	return (
		typeof v === "object" &&
		v !== null &&
		!Array.isArray(v) &&
		Object.getPrototypeOf(v) === Object.prototype
	);
}

export function atPath(
	data: any,
	keyPath: readonly string[],
	casefold = false,
): any {
	let current = data;
	for (const key of keyPath) {
		if (
			!isPlainObject(current) &&
			!(
				typeof current === "object" &&
				current !== null &&
				!Array.isArray(current)
			)
		) {
			throw new NodePathError(key);
		}
		if (casefold) {
			const target = key.toLowerCase();
			let matchedKey: string | undefined;
			for (const k of Object.keys(current)) {
				if (k.toLowerCase() === target) {
					matchedKey = k;
					break;
				}
			}
			if (matchedKey === undefined) throw new NodePathError(key);
			current = current[matchedKey];
		} else {
			if (!Object.hasOwn(current, key)) throw new NodePathError(key);
			current = current[key];
		}
	}
	return current;
}

export function lookupPossibilities(
	nodeName: string,
	casefold = true,
): Map<string, string> | null {
	const net = getNetwork();
	const node = net.getNode(nodeName);
	if (!node) return null;

	const lookupValues = node.possibleValues;
	const actualValues = net.valueStore.lookupValueList(lookupValues);
	const out = new Map<string, string>();
	for (let i = 0; i < actualValues.length; i++) {
		const actual = actualValues[i];
		out.set(casefold ? actual.toLowerCase() : actual, lookupValues[i]);
	}
	return out;
}

export function lookupRootPossibilities(
	key: string,
	nestedKeys?: string[],
	casefold = true,
	noneIfMissing = false,
): [string, Map<string, string>] | null {
	if (!key) throw new InvalidNode("Key cannot be empty.");
	let current = key;
	let possibleValues: Map<string, string> | null = null;
	while (current) {
		const idx = current.lastIndexOf(".");
		if (idx < 0) {
			if (noneIfMissing) return null;
			throw new InvalidNode(`${current} is not a valid node`);
		}
		const slicedKey = current.slice(idx + 1);
		current = current.slice(0, idx);
		if (nestedKeys) nestedKeys.push(slicedKey);
		possibleValues = lookupPossibilities(current, casefold);
		if (possibleValues !== null) break;
	}
	if (possibleValues === null) {
		if (noneIfMissing) return null;
		throw new InvalidNode(`${key} is not a valid node`);
	}
	if (nestedKeys) nestedKeys.reverse();
	return [current, possibleValues];
}

export function searchDownward(domain: string): string[] {
	const net = getNetwork();
	const prefix = domain.toLowerCase();
	const matches: string[] = [];
	for (const node of net.nodesInSamplingOrder) {
		const lower = node.name.toLowerCase();
		if (!lower.startsWith(prefix)) continue;
		if (lower.length > prefix.length && lower[prefix.length] !== ".") continue;
		matches.push(node.name);
	}
	if (matches.length === 0) {
		throw new InvalidNode(`Unknown node: "${domain}"`);
	}
	return matches;
}

export function findRoots(targets: readonly string[]): string[] {
	const net = getNetwork();
	const roots: string[] = [];
	for (const raw of targets) {
		let target = raw.toLowerCase();
		while (true) {
			const direct = net.getNode(target);
			if (direct) {
				roots.push(direct.name);
				break;
			}
			const idx = target.lastIndexOf(".");
			if (idx >= 0) {
				target = target.slice(0, idx);
				continue;
			}
			roots.push(...searchDownward(target));
			break;
		}
	}
	return roots;
}

export function reassembleTargets(
	targets: readonly string[],
	profile: Record<string, any>,
): Record<string, any> {
	const result: Record<string, any> = {};
	for (const target of targets) {
		try {
			result[target] = atPath(profile, target.split("."), true);
		} catch (e) {
			if (e instanceof NodePathError) {
				throw new InvalidNode(
					`'${target}' is not a valid key path (missing ${e.message}).`,
				);
			}
			throw e;
		}
	}
	return result;
}

export function flattenObject(
	dictionary: Record<string, any>,
	parentKey = "",
): Record<string, any> {
	const out: Record<string, any> = {};
	for (const [key, value] of Object.entries(dictionary)) {
		const newKey = parentKey ? `${parentKey}.${key}` : key;
		if (isPlainObject(value)) {
			Object.assign(out, flattenObject(value, newKey));
		} else {
			out[newKey] = value;
		}
	}
	return out;
}

export function maybeFlatten<T>(flatten: boolean, data: T): T {
	if (!isPlainObject(data)) return data;
	return (flatten ? flattenObject(data) : data) as T;
}

export function tupilize(value: string | readonly string[]): string[] {
	return Array.isArray(value) ? [...value] : [value as string];
}

function flattenConditions(
	dictionary: Record<string, any>,
	parentKey = "",
): Record<string, any> {
	const out: Record<string, any> = {};
	for (const [key, value] of Object.entries(dictionary)) {
		const newKey = parentKey ? `${parentKey}.${key}` : key;
		if (isPlainObject(value)) {
			Object.assign(out, flattenConditions(value, newKey));
		} else {
			let serialized: any;
			if (value instanceof Set || Array.isArray(value)) {
				serialized = Array.from(value, (v) => JSON.stringify(v));
			} else if (typeof value !== "function") {
				serialized = JSON.stringify(value);
			} else {
				serialized = value;
			}
			out[newKey.toLowerCase()] = serialized;
		}
	}
	return out;
}

export function buildEvidence(
	conditions: Record<string, any>,
	evidence: Map<string, Set<string>>,
	strict = true,
): void {
	const net = getNetwork();
	const flatConditions = flattenConditions(conditions);

	for (const [rawKey, value] of Object.entries(flatConditions)) {
		let key = rawKey;
		let possibleValues = lookupPossibilities(key, true);
		const nestedKeys: string[] = [];
		if (possibleValues === null) {
			const found = lookupRootPossibilities(key, nestedKeys, true, false);
			if (!found) {
				throw new InvalidConstraints(`Invalid constraint key: ${key}`);
			}
			key = found[0];
			possibleValues = found[1];
		}
		const targetNode = net.getNode(key);
		if (!targetNode) {
			throw new InvalidConstraints(`Unknown profile node: ${key}`);
		}
		key = targetNode.name;

		const allowed = new Set<string>();
		evidence.set(key, allowed);

		const values = Array.isArray(value) ? value : [value];
		for (const valueCon of values) {
			const val =
				typeof valueCon === "function"
					? valueCon
					: JSON.parse(String(valueCon).toLowerCase());

			if (nestedKeys.length > 0) {
				const lowerNested = nestedKeys.map((s) => s.toLowerCase());
				for (const [possValue, lookupIndex] of possibleValues) {
					const outputtedPossible = JSON.parse(possValue);
					let targetValue: any;
					try {
						targetValue = atPath(outputtedPossible, lowerNested, false);
					} catch (e) {
						if (e instanceof NodePathError) continue;
						throw e;
					}
					if (typeof val === "function") {
						if (val(targetValue)) allowed.add(lookupIndex);
					} else if (targetValue === val) {
						allowed.add(lookupIndex);
					}
				}
				if (allowed.size === 0) {
					if (typeof val === "function") {
						throw new InvalidConstraints(
							`The passed function (${val.name || "predicate"}) yielded no possible values for "${key}" at "${lowerNested.join(".")}"`,
						);
					}
					throw new InvalidConstraints(
						`${valueCon} is not a possible value for "${key}" at "${lowerNested.join(".")}"`,
					);
				}
				continue;
			}

			if (typeof val === "function") {
				let found = false;
				for (const [possibleVal, lookupIndex] of possibleValues) {
					if (val(JSON.parse(possibleVal))) {
						allowed.add(lookupIndex);
						found = true;
					}
				}
				if (!found) {
					throw new InvalidConstraints(
						`The passed function (${val.name || "predicate"}) yielded no possible values for "${key}"`,
					);
				}
				continue;
			}

			const lookupIndex = possibleValues.get(String(valueCon).toLowerCase());
			if (lookupIndex === undefined) {
				throw new InvalidConstraints(
					`${valueCon} is not a possible value for "${key}"`,
				);
			}
			allowed.add(lookupIndex);
		}
	}

	while (true) {
		try {
			net.validateEvidence(evidence);
			break;
		} catch (e) {
			if (!(e instanceof RestrictiveConstraints) || strict) throw e;
			const firstKey = evidence.keys().next().value;
			if (firstKey === undefined) throw e;
			evidence.delete(firstKey);
		}
	}
}

export function makeOutputDict(
	data: Record<string, string>,
	flatten: boolean,
): Record<string, any> {
	const net = getNetwork();
	const keys = Object.keys(data);
	const values = net.valueStore.lookupValueList(Object.values(data));
	if (flatten) {
		const flatSrc: Record<string, any> = {};
		for (let i = 0; i < keys.length; i++) {
			flatSrc[keys[i]] = JSON.parse(values[i]);
		}
		return flattenObject(flatSrc);
	}
	const resultDict: Record<string, any> = {};
	for (let i = 0; i < keys.length; i++) {
		const parts = keys[i].split(".");
		let d = resultDict;
		for (let j = 0; j < parts.length - 1; j++) {
			if (!isPlainObject(d[parts[j]])) {
				d[parts[j]] = {};
			}
			d = d[parts[j]];
		}
		d[parts[parts.length - 1]] = JSON.parse(values[i]);
	}
	return resultDict;
}

export function query(
	target: string,
	{ flatten = false, sort = false }: { flatten?: boolean; sort?: boolean } = {},
): any {
	const net = getNetwork();
	const dedupe = (items: any[]) => {
		const seen: any[] = [];
		for (const item of items) {
			const s = JSON.stringify(item);
			if (!seen.some((x) => JSON.stringify(x) === s)) seen.push(item);
		}
		if (sort) {
			seen.sort((a, b) =>
				String(a) < String(b) ? -1 : String(a) > String(b) ? 1 : 0,
			);
		}
		return seen;
	};

	const direct = lookupPossibilities(target, false);
	if (direct) {
		const parsed = Array.from(direct.keys(), (s) => JSON.parse(s));
		return dedupe(parsed);
	}

	const nestedKeys: string[] = [];
	const root = lookupRootPossibilities(target, nestedKeys, false, true);
	if (root) {
		const parsed = Array.from(root[1].keys(), (s) =>
			atPath(JSON.parse(s), nestedKeys, false),
		);
		return dedupe(parsed);
	}

	const nodes = searchDownward(target);
	const resp: Record<string, any> = {};
	for (const key of nodes) {
		const vals = lookupPossibilities(key, false);
		const rel = key.startsWith(`${target}.`)
			? key.slice(target.length + 1)
			: key;
		resp[rel] = vals ? Array.from(vals.keys(), (s) => JSON.parse(s)) : [];
	}
	if (flatten) {
		return flattenObject(
			Object.fromEntries(Object.entries(resp).map(([k, v]) => [k, dedupe(v)])),
		);
	}
	return net ? resp : resp;
}
