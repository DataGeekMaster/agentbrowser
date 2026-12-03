from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Union, overload

import orjson

from .bayesian_network import StrContainer
from .exceptions import RestrictiveConstraints
from .unpacker import lookup_value_list
from .utils import (
    NETWORK,
    _assert_dict_xor_kwargs,
    _find_roots,
    _tupilize,
    build_evidence,
)


@dataclass
class TraceResult:
    value: Any
    probability: float

    def __repr__(self) -> str:
        return f'<{self.value}: {self.probability * 100:.5f}%>'


TraceResultDict = Dict[str, Union[List[TraceResult], 'TraceResultDict']]


@overload
def trace(
    target: str,
    conditions: Optional[Dict[str, Any]] = None,
    *,
    flatten: bool = False,
    **conditions_kwargs,
) -> List[TraceResult]: ...


@overload
def trace(
    target: StrContainer,
    conditions: Optional[Dict[str, Any]] = None,
    *,
    flatten: bool = False,
    **conditions_kwargs,
) -> TraceResultDict: ...


def trace(
    target: Union[str, StrContainer],
    conditions: Optional[Dict[str, Any]] = None,
    *,
    flatten: bool = False,
    __evidence__: Optional[Dict[str, Set[str]]] = None,
    **conditions_kwargs,
) -> Union[List[TraceResult], TraceResultDict]:
    """Compute the conditional probability distribution(s) of target node(s)."""
    _assert_dict_xor_kwargs(conditions, conditions_kwargs)

    evidence: Dict[str, Set[str]] = __evidence__ or {}

    if conditions_kwargs:
        conditions = conditions_kwargs
    if conditions:
        build_evidence(conditions, evidence)

    target_tup = _tupilize(target)
    target_roots = tuple(_find_roots(target_tup))

    if not target_tup:
        raise ValueError('Please pass at least one valid target.')

    if len(target_roots) == 1:
        return _pull_target(target_roots[0], evidence)

    if flatten:
        return {root: _pull_target(root, evidence) for root in target_roots}

    output: Dict[str, Any] = {}
    for root in target_roots:
        parts = root.split('.')
        d = output
        for part in parts[:-1]:
            if part not in d:
                d[part] = {}
            d = d[part]
        d[parts[-1]] = _pull_target(root, evidence)
    return output


def _pull_target(target: str, evidence: Dict[str, Set[str]]) -> List[TraceResult]:
    possibilities = NETWORK.trace(target=target, evidence=evidence)
    if not possibilities:
        raise RestrictiveConstraints(
            f'Constraints are too restrictive. No possible values for {target}.'
        )
    data = map(orjson.loads, lookup_value_list(possibilities.keys()))
    probs = possibilities.values()
    resp = [
        TraceResult(value=value, probability=probability) for value, probability in zip(data, probs)
    ]
    resp.sort(key=lambda x: x.probability, reverse=True)
    return resp
