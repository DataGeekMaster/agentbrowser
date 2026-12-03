import { RestrictiveConstraints } from "./exceptions.js";
import { extractJson, getDataFiles } from "./model_data.js";
import type { ValueStore } from "./unpacker.js";

const BEAM_WIDTH = 1000;

export interface RawNodeDef {
	name: string;
	parentNames: string[];
	possibleValues: string[];
	conditionalProbabilities: Record<string, any>;
}

export class BayesianNode {
	readonly name: string;
	readonly parentNames: string[];
	readonly possibleValues: string[];
	readonly probabilities: Record<string, any>;
	readonly index: number;

	constructor(nodeDefinition: RawNodeDef, index: number) {
		this.name = nodeDefinition.name;
		this.parentNames = nodeDefinition.parentNames;
		this.possibleValues = nodeDefinition.possibleValues;
		this.probabilities = nodeDefinition.conditionalProbabilities;
		this.index = index;
	}

	getProbabilitiesGivenKnownValues(
		parentValues: Record<string, string>,
	): Record<string, number> {
		let probabilities: any = this.probabilities;
		for (const parentName of this.parentNames) {
			const parentValue = parentValues[parentName];
			probabilities =
				probabilities && typeof probabilities === "object"
					? probabilities[parentValue]
					: undefined;
			if (!probabilities) return {};
		}
		return probabilities as Record<string, number>;
	}
}

export class BayesianNetwork {
	readonly nodesInSamplingOrder: BayesianNode[];
	readonly nodesByNameLower = new Map<string, BayesianNode>();
	readonly nodeNames: readonly string[];
	readonly ancestorsByName = new Map<string, Set<string>>();
	readonly valueStore: ValueStore;

	constructor(networkFile: string, valueStore: ValueStore) {
		this.valueStore = valueStore;
		const def = extractJson<{ nodes: RawNodeDef[] }>(networkFile);
		this.nodesInSamplingOrder = def.nodes.map(
			(nodeDef, index) => new BayesianNode(nodeDef, index),
		);
		const names: string[] = [];
		for (const node of this.nodesInSamplingOrder) {
			this.nodesByNameLower.set(node.name.toLowerCase(), node);
			names.push(node.name);
		}
		this.nodeNames = names;
		for (const node of this.nodesInSamplingOrder) {
			this.getAllAncestors(node.name);
		}
	}

	getNode(name: string): BayesianNode | undefined {
		return this.nodesByNameLower.get(name.toLowerCase());
	}

	hasNode(name: string): boolean {
		return this.nodesByNameLower.has(name.toLowerCase());
	}

	static fromDataDir(
		valueStore: ValueStore,
		dataDir?: string,
	): BayesianNetwork {
		const { networkFile } = getDataFiles(dataDir);
		return new BayesianNetwork(networkFile, valueStore);
	}

	generateConsistentSample(
		evidence: Map<string, Set<string>>,
	): Record<string, string> {
		const result: Record<string, string> = {};
		const currentEvidence = new Map<string, Set<string>>();
		for (const [k, v] of evidence) {
			currentEvidence.set(k, new Set(v));
		}

		for (const node of this.nodesInSamplingOrder) {
			const nodeName = node.name;
			let sampledValue: string;

			const allowedValues = currentEvidence.get(nodeName);
			if (allowedValues !== undefined) {
				const searchEvidence = new Map<string, Set<string>>();
				for (const [k, v] of currentEvidence) {
					if (k !== nodeName) searchEvidence.set(k, v);
				}
				const distribution = this.trace(nodeName, searchEvidence);
				let filtered: Record<string, number> = {};
				let total = 0;
				for (const [k, v] of Object.entries(distribution)) {
					if (allowedValues.has(k)) {
						filtered[k] = v;
						total += v;
					}
				}
				if (total <= 0) {
					const uniformProb = 1.0 / allowedValues.size;
					filtered = {};
					for (const val of allowedValues) filtered[val] = uniformProb;
				} else {
					for (const k of Object.keys(filtered)) filtered[k] /= total;
				}
				sampledValue = this.sampleValueFromDistribution(filtered);
			} else {
				const distribution = this.trace(nodeName, currentEvidence);
				sampledValue = this.sampleValueFromDistribution(distribution);
			}

			result[nodeName] = sampledValue;
			currentEvidence.set(nodeName, new Set([sampledValue]));
		}

		return result;
	}

	generateCertainNodes(
		evidence: Map<string, Set<string>>,
		targets?: Iterable<string>,
	): Record<string, string> {
		if (!targets) {
			return this.generateConsistentSample(evidence);
		}
		const result: Record<string, string> = {};
		for (const targetNode of targets) {
			let distribution = this.trace(targetNode, evidence);
			const allowedValues = evidence.get(targetNode);
			if (allowedValues !== undefined) {
				const filtered: Record<string, number> = {};
				let total = 0;
				for (const [k, v] of Object.entries(distribution)) {
					if (allowedValues.has(k)) {
						filtered[k] = v;
						total += v;
					}
				}
				if (total <= 0) {
					throw new RestrictiveConstraints(
						`Cannot generate profile: No valid values for ${targetNode} with current conditions.`,
					);
				}
				for (const k of Object.keys(filtered)) filtered[k] /= total;
				distribution = filtered;
			}
			if (Object.keys(distribution).length > 0) {
				result[targetNode] = this.sampleValueFromDistribution(distribution);
			} else {
				throw new RestrictiveConstraints(
					`Cannot generate profile: Empty distribution for ${targetNode}.`,
				);
			}
		}
		return result;
	}

	validateEvidence(evidence: Map<string, Set<string>>): void {
		if (evidence.size <= 1) return;

		for (const [nodeName, allowedValues] of evidence) {
			const fixedConstraints = new Map<string, string | Set<string>>();
			for (const [k, v] of evidence) {
				if (k !== nodeName && v.size === 1) {
					const onlyVal = v.values().next().value;
					if (onlyVal !== undefined) fixedConstraints.set(k, onlyVal);
				}
			}
			if (fixedConstraints.size > 0) {
				const dist = this.trace(nodeName, fixedConstraints);
				const hasDist = Object.keys(dist).length > 0;
				let allImpossible = true;
				for (const val of allowedValues) {
					if ((dist[val] ?? 0) > 0) {
						allImpossible = false;
						break;
					}
				}
				if (hasDist && allImpossible) {
					const vals = Array.from(allowedValues);
					const resolved = this.valueStore.lookupValueList(vals.slice(0, 5));
					let valuesStr = resolved.join(", ");
					if (vals.length > 5) valuesStr += ", ...";
					const fixedKeys = Array.from(fixedConstraints.keys());
					const fixedTokens = fixedKeys.map((k) => {
						const v = fixedConstraints.get(k);
						if (typeof v === "string") return v;
						return v?.values().next().value ?? "";
					});
					const resolvedConstraints =
						this.valueStore.lookupValueList(fixedTokens);
					const constraintsStr = fixedKeys
						.map((k, i) => `${k}=${resolvedConstraints[i]}`)
						.join(", ");
					throw new RestrictiveConstraints(
						`Cannot generate profile: ${nodeName}=(${valuesStr}) is impossible with constraint: ${constraintsStr}`,
					);
				}
			}
		}
	}

	getAllAncestors(nodeName: string): Set<string> {
		const cached = this.ancestorsByName.get(nodeName);
		if (cached) return cached;
		const node = this.getNode(nodeName);
		const ancestors = new Set<string>();
		if (!node) return ancestors;
		for (const parent of node.parentNames) {
			ancestors.add(parent);
			for (const grandParent of this.getAllAncestors(parent)) {
				ancestors.add(grandParent);
			}
		}
		this.ancestorsByName.set(nodeName, ancestors);
		return ancestors;
	}

	trace(
		target: string,
		evidence: Map<string, string | Set<string>>,
	): Record<string, number> {
		const resolvedTargetNode = this.getNode(target);
		if (!resolvedTargetNode) return {};
		const targetName = resolvedTargetNode.name;

		const relevantNodes = new Set(this.getAllAncestors(targetName));
		relevantNodes.add(targetName);

		for (const evNode of evidence.keys()) {
			if (this.hasNode(evNode)) {
				relevantNodes.add(evNode);
				for (const anc of this.getAllAncestors(evNode)) {
					relevantNodes.add(anc);
				}
			}
		}

		const orderedNodes = this.nodesInSamplingOrder.filter((node) =>
			relevantNodes.has(node.name),
		);

		type BeamItem = [Record<string, string>, number];
		let beam: BeamItem[] = [[{}, 1.0]];
		const cptCache = new Map<string, Record<string, number>>();

		for (const node of orderedNodes) {
			const newBeam: BeamItem[] = [];
			const nodeName = node.name;
			const rawAllowed = evidence.get(nodeName);
			const allowedValues =
				rawAllowed === undefined
					? null
					: typeof rawAllowed === "string"
						? new Set([rawAllowed])
						: rawAllowed;

			for (const [assignment, prob] of beam) {
				let cacheKey = nodeName;
				if (node.parentNames.length > 0) {
					let missingParent = false;
					const vals: string[] = [];
					for (const p of node.parentNames) {
						if (!(p in assignment)) {
							missingParent = true;
							break;
						}
						vals.push(assignment[p]);
					}
					if (!missingParent) {
						cacheKey += `\0${vals.join("\0")}`;
					}
				}

				let cpt = cptCache.get(cacheKey);
				if (!cpt) {
					const parentValues: Record<string, string> = {};
					for (const p of node.parentNames) {
						parentValues[p] = assignment[p];
					}
					cpt = node.getProbabilitiesGivenKnownValues(parentValues);
					if (Object.keys(cpt).length === 0 && node.possibleValues.length > 0) {
						const uniformProb = 1.0 / node.possibleValues.length;
						const uniform: Record<string, number> = {};
						for (const val of node.possibleValues) uniform[val] = uniformProb;
						cpt = uniform;
					}
					cptCache.set(cacheKey, cpt);
				}

				for (const [value, p] of Object.entries(cpt)) {
					if ((allowedValues === null || allowedValues.has(value)) && p > 0) {
						newBeam.push([{ ...assignment, [nodeName]: value }, prob * p]);
					}
				}
			}

			if (newBeam.length === 0) return {};
			if (newBeam.length > BEAM_WIDTH) {
				newBeam.sort((a, b) => b[1] - a[1]);
				beam = newBeam.slice(0, BEAM_WIDTH);
			} else {
				beam = newBeam;
			}
		}

		const targetDist: Record<string, number> = {};
		let totalProb = 0.0;
		for (const [assignment, prob] of beam) {
			if (targetName in assignment) {
				const val = assignment[targetName];
				targetDist[val] = (targetDist[val] ?? 0) + prob;
				totalProb += prob;
			}
		}

		if (totalProb > 0) {
			for (const k of Object.keys(targetDist)) {
				targetDist[k] /= totalProb;
			}
			return targetDist;
		}
		return {};
	}

	sampleValueFromDistribution(distribution: Record<string, number>): string {
		const anchor = Math.random();
		let cumulative = 0.0;
		const keys = Object.keys(distribution);
		for (const value of keys) {
			cumulative += distribution[value];
			if (anchor < cumulative) return value;
		}
		return keys[0];
	}
}
