import { RestrictiveConstraints } from "./exceptions.js";
import { buildEvidence, findRoots, getNetwork, tupilize } from "./utils.js";

export interface TraceResult {
	value: any;
	probability: number;
	text: string;
}

export type TraceResultDict = {
	[key: string]: TraceResult[] | TraceResultDict;
};

function pullTarget(
	target: string,
	evidence: Map<string, Set<string>>,
): TraceResult[] {
	const net = getNetwork();
	const possibilities = net.trace(target, evidence);
	const keys = Object.keys(possibilities);
	if (keys.length === 0) {
		throw new RestrictiveConstraints(
			`Constraints are too restrictive. No possible values for ${target}.`,
		);
	}
	const decoded = net.valueStore.lookupValueList(keys);
	const resp: TraceResult[] = keys.map((k, i) => ({
		value: JSON.parse(decoded[i]),
		probability: possibilities[k],
		text: decoded[i],
	}));
	resp.sort((a, b) => b.probability - a.probability);
	return resp;
}

export function trace(
	target: string | readonly string[],
	conditions?: Record<string, any> | null,
	{
		flatten = false,
		evidence: baseEvidence,
	}: { flatten?: boolean; evidence?: Map<string, Set<string>> } = {},
): TraceResult[] | TraceResultDict {
	const evidence = new Map<string, Set<string>>(
		baseEvidence ? Array.from(baseEvidence, ([k, v]) => [k, new Set(v)]) : [],
	);
	if (conditions && Object.keys(conditions).length > 0) {
		buildEvidence(conditions, evidence);
	}
	const targetTup = tupilize(target);
	if (targetTup.length === 0) {
		throw new Error("Please pass at least one valid target.");
	}
	const targetRoots = Array.from(new Set(findRoots(targetTup)));
	if (targetRoots.length === 1) {
		return pullTarget(targetRoots[0], evidence);
	}
	if (flatten) {
		const out: TraceResultDict = {};
		for (const root of targetRoots) {
			out[root] = pullTarget(root, evidence);
		}
		return out;
	}
	const output: TraceResultDict = {};
	for (const root of targetRoots) {
		const parts = root.split(".");
		let d = output;
		for (let i = 0; i < parts.length - 1; i++) {
			if (!d[parts[i]]) d[parts[i]] = {};
			d = d[parts[i]] as TraceResultDict;
		}
		d[parts[parts.length - 1]] = pullTarget(root, evidence);
	}
	return output;
}

export function traceWithEvidence(
	target: string | readonly string[],
	conditions?: Record<string, any> | null,
	options: { flatten?: boolean } = {},
	pinned?: Map<string, Set<string>>,
): TraceResult[] | TraceResultDict {
	return trace(target, conditions, { ...options, evidence: pinned });
}
