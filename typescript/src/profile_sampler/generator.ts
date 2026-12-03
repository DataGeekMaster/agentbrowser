import { RestrictiveConstraints } from "./exceptions.js";
import { type TraceResult, type TraceResultDict, trace } from "./trace.js";
import {
	buildEvidence,
	findRoots,
	getNetwork,
	makeOutputDict,
	maybeFlatten,
	reassembleTargets,
	tupilize,
} from "./utils.js";

export interface GenerateOptions {
	strict?: boolean;
	flatten?: boolean;
	target?: string | readonly string[];
}

export class Generator {
	readonly strict: boolean;
	readonly flatten: boolean;
	readonly evidence = new Map<string, Set<string>>();

	constructor(
		conditions?: Record<string, any> | null,
		{
			strict = true,
			flatten = false,
		}: { strict?: boolean; flatten?: boolean } = {},
	) {
		this.strict = strict;
		this.flatten = flatten;
		if (conditions && Object.keys(conditions).length > 0) {
			buildEvidence(conditions, this.evidence);
		}
	}

	generate(
		conditions?: Record<string, any> | null,
		options: GenerateOptions = {},
	): any {
		const net = getNetwork();
		const strict = options.strict ?? this.strict;
		const flatten = options.flatten ?? this.flatten;
		const target = options.target;

		const evidence = new Map<string, Set<string>>();
		for (const [k, v] of this.evidence) evidence.set(k, new Set(v));
		if (conditions && Object.keys(conditions).length > 0) {
			buildEvidence(conditions, evidence, strict);
		}

		const targetRoots = target
			? Array.from(new Set(findRoots(tupilize(target))))
			: undefined;

		let profile: Record<string, string> | undefined;
		while (true) {
			try {
				profile = targetRoots
					? net.generateCertainNodes(evidence, targetRoots)
					: net.generateConsistentSample(evidence);
				break;
			} catch (e) {
				if (strict || !(e instanceof RestrictiveConstraints)) throw e;
				const firstKey = evidence.keys().next().value;
				if (firstKey === undefined) throw e;
				evidence.delete(firstKey);
			}
		}

		if (target) {
			let output = makeOutputDict(profile, false);
			output = reassembleTargets(tupilize(target), output);
			if (typeof target === "string") {
				output = output[target];
			}
			return maybeFlatten(flatten, output);
		}

		return makeOutputDict(profile, flatten);
	}

	generateTarget(
		target: string,
		conditions?: Record<string, any> | null,
		options: Omit<GenerateOptions, "target"> = {},
	): any {
		return this.generate(conditions, { ...options, target });
	}

	trace(
		target: string | readonly string[],
		conditions?: Record<string, any> | null,
		options: { flatten?: boolean } = {},
	): TraceResult[] | TraceResultDict {
		return trace(target, conditions, {
			...options,
			evidence: this.evidence,
		});
	}
}

let globalGenerator: Generator | null = null;

function getGenerator(): Generator {
	globalGenerator ??= new Generator();
	return globalGenerator;
}

export function generate(
	conditions?: Record<string, any> | null,
	options?: GenerateOptions,
): any {
	return getGenerator().generate(conditions, options);
}

export function generateTarget(
	target: string,
	conditions?: Record<string, any> | null,
	options?: Omit<GenerateOptions, "target">,
): any {
	return generate(conditions, { ...options, target });
}
