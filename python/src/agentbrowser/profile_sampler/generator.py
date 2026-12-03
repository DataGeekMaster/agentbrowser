from typing import Any, Dict, List, Optional, Set, Union, overload

from .bayesian_network import StrContainer
from .exceptions import RestrictiveConstraints
from .trace import TraceResult, TraceResultDict, trace
from .utils import (
    NETWORK,
    _assert_dict_xor_kwargs,
    _assert_network_exists,
    _find_roots,
    _make_output_dict,
    _maybe_flatten,
    _reassemble_targets,
    _tupilize,
    build_evidence,
)


class Generator:
    """Samples internally consistent browser environment profiles from the bundled model."""

    def __init__(
        self,
        conditions: Optional[Dict[str, Any]] = None,
        *,
        strict: bool = True,
        flatten: bool = False,
        **conditions_kwargs: Any,
    ):
        _assert_dict_xor_kwargs(conditions, conditions_kwargs)
        self.strict: bool = strict
        self.flatten: bool = flatten
        self.evidence: Dict[str, Set[str]] = {}

        if conditions_kwargs:
            conditions = conditions_kwargs
        if conditions:
            build_evidence(conditions, self.evidence)

    @overload
    def generate(
        self,
        conditions: Optional[Dict[str, Any]] = None,
        *,
        strict: Optional[bool] = None,
        flatten: Optional[bool] = None,
        target: str,
        **conditions_kwargs: Any,
    ) -> Any: ...

    @overload
    def generate(
        self,
        conditions: Optional[Dict[str, Any]] = None,
        *,
        strict: Optional[bool] = None,
        flatten: Optional[bool] = None,
        target: Optional[StrContainer] = None,
        **conditions_kwargs: Any,
    ) -> Dict[str, Any]: ...

    def generate(
        self,
        conditions: Optional[Dict[str, Any]] = None,
        *,
        strict: Optional[bool] = None,
        flatten: Optional[bool] = None,
        target: Optional[Union[str, StrContainer]] = None,
        **conditions_kwargs: Any,
    ) -> Dict[str, Any]:
        """Generate a coherent browser profile matching the supplied conditions."""
        _assert_dict_xor_kwargs(conditions, conditions_kwargs)
        _assert_network_exists()

        if conditions_kwargs:
            conditions = conditions_kwargs

        strict = _first(strict, self.strict)
        flatten = _first(flatten, self.flatten)

        evidence = self.evidence.copy()
        if conditions:
            build_evidence(conditions, evidence, strict=strict)

        if target:
            target_tup = _tupilize(target)
            target_roots = set(_find_roots(target_tup))
        else:
            target_roots = None

        while True:
            if target_roots:
                profile = NETWORK.generate_certain_nodes(evidence, target_roots)
            else:
                profile = NETWORK.generate_consistent_sample(evidence)

            if profile is not None:
                break
            if strict:
                raise RestrictiveConstraints(
                    'Cannot generate profile. Constraints are too restrictive.'
                )
            evidence.pop(next(iter(evidence.keys())))

        if target:
            output = _make_output_dict(profile, flatten=False)
            output = _reassemble_targets(_tupilize(target), output)
            if isinstance(target, str):
                output = output[target]
            return _maybe_flatten(flatten, output)

        return _make_output_dict(profile, flatten=flatten)

    def generate_target(
        self, target: str, conditions: Optional[Dict[str, Any]] = None, **kwargs: Any
    ) -> Any:
        return self.generate(target=target, conditions=conditions, **kwargs)

    @overload
    def trace(
        self,
        target: str,
        conditions: Optional[Dict[str, Any]] = None,
        *,
        flatten: bool = False,
        **conditions_kwargs: Any,
    ) -> List[TraceResult]: ...

    @overload
    def trace(
        self,
        target: StrContainer,
        conditions: Optional[Dict[str, Any]] = None,
        *,
        flatten: bool = False,
        **conditions_kwargs: Any,
    ) -> TraceResultDict: ...

    def trace(
        self,
        target: Union[str, StrContainer],
        conditions: Optional[Dict[str, Any]] = None,
        *,
        flatten: bool = False,
        **conditions_kwargs: Any,
    ) -> Union[List[TraceResult], TraceResultDict]:
        return trace(
            target=target,
            flatten=flatten,
            conditions=conditions,
            **conditions_kwargs,
            __evidence__=self.evidence.copy(),
        )


def _first(*values):
    return next((v for v in values if v is not None), None)


GLOBAL_GENERATOR: Optional[Generator] = None


def generate(*args, **kwargs) -> Dict[str, Any]:
    global GLOBAL_GENERATOR
    if GLOBAL_GENERATOR is None:
        GLOBAL_GENERATOR = Generator()
    return GLOBAL_GENERATOR.generate(*args, **kwargs)


def generate_target(target: str, conditions: Optional[Dict[str, Any]] = None, **kwargs) -> Any:
    return generate(target=target, conditions=conditions, **kwargs)


__all__ = ('Generator', 'generate', 'generate_target')
