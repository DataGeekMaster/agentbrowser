import heapq
import random
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple, Union

from .exceptions import RestrictiveConstraints
from .model_data import extract_json
from .structs import CaseInsensitiveDict
from .unpacker import lookup_value_list

StrContainer = Union[str, List[str], Tuple[str, ...], Set[str]]

BEAM_WIDTH = 1000


class BayesianNode:
    """Single node in the browser profile conditional probability graph."""

    __slots__ = (
        'node_definition',
        'name',
        'parent_names',
        'possible_values',
        'probabilities',
        'index',
    )

    def __init__(self, node_definition: Dict[str, Any], index: int):
        self.node_definition = node_definition
        self.name = node_definition['name']
        self.parent_names = node_definition['parentNames']
        self.possible_values = node_definition['possibleValues']
        self.probabilities = node_definition['conditionalProbabilities']
        self.index = index

    def get_probabilities_given_known_values(
        self, parent_values: Mapping[str, Any]
    ) -> Dict[Any, float]:
        """Extract the conditional probability distribution for known parent values."""
        probabilities = self.probabilities
        for parent_name in self.parent_names:
            parent_value = parent_values[parent_name]
            probabilities = probabilities.get(parent_value, {})
        return probabilities


class BayesianNetwork:
    """Probabilistic profile graph for sampling coherent browser environment settings."""

    def __init__(self, network_file: Path) -> None:
        network_definition = extract_json(network_file)
        self.nodes_in_sampling_order = [
            BayesianNode(node_def, index)
            for index, node_def in enumerate(network_definition['nodes'])
        ]
        nodes_by_name = {node.name: node for node in self.nodes_in_sampling_order}
        self.nodes_by_name = CaseInsensitiveDict(nodes_by_name)
        self.node_names = tuple(nodes_by_name.keys())
        self.ancestors_by_name: Dict[str, Set[str]] = {}
        for node in self.nodes_in_sampling_order:
            self.get_all_ancestors(node.name)

    def generate_consistent_sample(
        self, evidence: Mapping[str, Set[str]]
    ) -> Optional[Dict[str, Any]]:
        """Generate a complete sample across all nodes consistent with the evidence."""
        result: Dict[str, str] = {}
        current_evidence = {k: set(v) for k, v in evidence.items()}

        for node in self.nodes_in_sampling_order:
            node_name = node.name

            if node_name in current_evidence:
                allowed_values = current_evidence[node_name]
                search_evidence = {k: v for k, v in current_evidence.items() if k != node_name}
                distribution = self.trace(node_name, search_evidence)

                filtered_dist = {k: v for k, v in distribution.items() if k in allowed_values}
                if not filtered_dist or sum(filtered_dist.values()) <= 0:
                    uniform_prob = 1.0 / len(allowed_values)
                    filtered_dist = {val: uniform_prob for val in allowed_values}
                else:
                    total = sum(filtered_dist.values())
                    filtered_dist = {k: v / total for k, v in filtered_dist.items()}
                sampled_value = self.sample_value_from_distribution(filtered_dist)
            else:
                distribution = self.trace(node_name, current_evidence)
                sampled_value = self.sample_value_from_distribution(distribution)

            result[node_name] = sampled_value
            current_evidence[node_name] = {sampled_value}

        return result

    def generate_certain_nodes(
        self,
        evidence: Mapping[str, Set[str]],
        targets: Optional[StrContainer] = None,
    ) -> Optional[Dict[str, Any]]:
        """Generate values only for specified target nodes given evidence."""
        if targets is None:
            return self.generate_consistent_sample(evidence)

        result = {}
        for target_node in targets:
            distribution = self.trace(target_node, evidence)

            if target_node in evidence:
                allowed_values = evidence[target_node]
                filtered_dist = {k: v for k, v in distribution.items() if k in allowed_values}

                if not filtered_dist or sum(filtered_dist.values()) <= 0:
                    raise RestrictiveConstraints(
                        f'Cannot generate profile: No valid values for {target_node} with current conditions.'
                    )

                total = sum(filtered_dist.values())
                distribution = {k: v / total for k, v in filtered_dist.items()}

            if distribution:
                result[target_node] = self.sample_value_from_distribution(distribution)
            else:
                raise RestrictiveConstraints(
                    f'Cannot generate profile: Empty distribution for {target_node}.'
                )

        return result

    def validate_evidence(self, evidence: Mapping[str, Set[str]]) -> None:
        """Validate that supplied constraints are mutually satisfiable."""
        if len(evidence) <= 1:
            return

        for node_name, allowed_values in evidence.items():
            fixed_constraints: Dict[str, Union[str, Set[str]]] = {}
            for k, v in evidence.items():
                if k != node_name and len(v) == 1:
                    fixed_constraints[k] = next(iter(v))

            if fixed_constraints:
                dist = self.trace(node_name, fixed_constraints)
                if dist and all(dist.get(val, 0) <= 0 for val in allowed_values):
                    values_str = ', '.join(lookup_value_list(tuple(allowed_values)[:5]))
                    if len(allowed_values) > 5:
                        values_str += ', ...'
                    constraints_values = lookup_value_list(fixed_constraints.values())
                    constraints_str = ', '.join(
                        f'{k}={v}' for k, v in zip(fixed_constraints.keys(), constraints_values)
                    )
                    raise RestrictiveConstraints(
                        f'Cannot generate profile: {node_name}=({values_str}) '
                        f'is impossible with constraint: {constraints_str}'
                    )

    def get_all_ancestors(self, node_name: str) -> Set[str]:
        """Return the transitive ancestor set of a node."""
        if node_name in self.ancestors_by_name:
            return self.ancestors_by_name[node_name]

        node = self.nodes_by_name[node_name]
        ancestors: Set[str] = set()
        if not node:
            return ancestors

        for parent in node.parent_names:
            ancestors.add(parent)
            ancestors.update(self.get_all_ancestors(parent))

        self.ancestors_by_name[node_name] = ancestors
        return ancestors

    def trace(self, target: str, evidence: Mapping[str, Union[str, Set[str]]]) -> Dict[str, float]:
        """Estimate conditional probabilities for `target` via bounded beam search."""
        target = self.nodes_by_name[target].name
        relevant_nodes = self.get_all_ancestors(target).copy()
        relevant_nodes.add(target)

        for ev_node in evidence:
            if ev_node in self.nodes_by_name:
                relevant_nodes.add(ev_node)
                relevant_nodes.update(self.get_all_ancestors(ev_node))

        ordered_nodes = [
            node for node in self.nodes_in_sampling_order if node.name in relevant_nodes
        ]

        beam: List[Tuple[Dict[str, Any], float]] = [({}, 1.0)]
        cpt_cache: Dict[Tuple[str, Tuple[Any, ...]], Dict[Any, float]] = {}

        for node in ordered_nodes:
            new_beam = []
            node_name = node.name
            allowed_values = evidence[node_name] if node_name in evidence else None

            for assignment, prob in beam:
                try:
                    parent_values_tuple = tuple(assignment[parent] for parent in node.parent_names)
                except KeyError:
                    parent_values_tuple = ()

                cache_key = (node_name, parent_values_tuple)
                if cache_key in cpt_cache:
                    cpt = cpt_cache[cache_key]
                else:
                    parent_values = {parent: assignment[parent] for parent in node.parent_names}
                    cpt = node.get_probabilities_given_known_values(parent_values)
                    if not cpt and node.possible_values:
                        uniform_prob = 1.0 / len(node.possible_values)
                        cpt = {val: uniform_prob for val in node.possible_values}

                for value, p in cpt.items():
                    if (allowed_values is None or value in allowed_values) and p > 0:
                        new_assignment = assignment.copy()
                        new_assignment[node_name] = value
                        new_beam.append((new_assignment, prob * p))

            if new_beam:
                if len(new_beam) > BEAM_WIDTH:
                    beam = heapq.nlargest(BEAM_WIDTH, new_beam, key=lambda x: x[1])
                else:
                    beam = new_beam
            else:
                return {}

        target_dist: Dict[str, float] = {}
        total_prob = 0.0
        for assignment, prob in beam:
            if target in assignment:
                value = assignment[target]
                target_dist[value] = target_dist.get(value, 0) + prob
                total_prob += prob

        if total_prob > 0:
            return {val: p / total_prob for val, p in target_dist.items()}
        return {}

    def sample_value_from_distribution(self, distribution: Mapping[str, float]) -> str:
        """Draw a single value weighted by `distribution`."""
        anchor = random.random()
        cumulative_probability = 0.0
        for value, probability in distribution.items():
            cumulative_probability += probability
            if anchor < cumulative_probability:
                return value
        return next(iter(distribution.keys()))

    def get_distribution_for_node(
        self,
        node: BayesianNode,
        sample: Mapping[str, Any],
        evidence: Optional[Dict[str, Set[str]]] = None,
    ) -> Dict[str, float]:
        """Compute the conditional distribution for `node` under current assignments."""
        if evidence and node.name in evidence and len(evidence[node.name]) > 1:
            current_evidence = dict(sample)
            distribution = self.trace(node.name, current_evidence)
            allowed_values = evidence[node.name]
            filtered_dist = {k: v for k, v in distribution.items() if k in allowed_values}

            if not filtered_dist or sum(filtered_dist.values()) <= 0:
                raise RestrictiveConstraints(
                    f'Cannot generate profile: no valid values for {node.name} with current conditions'
                )

            total = sum(filtered_dist.values())
            return {k: v / total for k, v in filtered_dist.items()}

        parent_values = {parent: sample[parent] for parent in node.parent_names}
        cpt = node.get_probabilities_given_known_values(parent_values)
        if not cpt and node.possible_values:
            uniform_prob = 1.0 / len(node.possible_values)
            cpt = {v: uniform_prob for v in node.possible_values}

        if not cpt:
            raise RestrictiveConstraints(
                f'Cannot generate profile: no probability table for {node.name}'
            )

        return cpt
