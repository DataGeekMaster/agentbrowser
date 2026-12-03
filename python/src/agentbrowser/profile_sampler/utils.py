from collections.abc import MutableMapping
from typing import (
    Any,
    Dict,
    Iterable,
    Iterator,
    List,
    Literal,
    Mapping,
    Optional,
    Set,
    Tuple,
    Union,
    overload,
)

import orjson

from .bayesian_network import BayesianNetwork, StrContainer
from .exceptions import (
    InvalidConstraints,
    InvalidNode,
    NodePathError,
    RestrictiveConstraints,
    SamplerError,
)
from .model_data import NETWORK_FILE, __is_module__
from .structs import CaseInsensitiveDict
from .unpacker import lookup_value_list

NETWORK: BayesianNetwork
if __is_module__():
    NETWORK = None  # type: ignore
else:
    NETWORK = BayesianNetwork(NETWORK_FILE)


def _assert_network_exists() -> None:
    if NETWORK is None:
        raise SamplerError('AGENTBROWSER_SAMPLER_NO_INIT is enabled. Cannot access profile model.')


def query(
    target: str, *, flatten: bool = False, sort: bool = False
) -> Union[Dict[str, Any], List[Any]]:
    """Query possible values in the model for `target`."""
    _assert_network_exists()

    values = _lookup_possibilities(target, casefold=False)
    if values:
        output: Any = tuple(map(orjson.loads, values))
        if all(isinstance(d, dict) for d in output):
            return _maybe_flatten(flatten, _merge_dicts(output, sort=sort))
        return _dedupe(output, sort=sort)

    nested_keys: List[str] = []
    root_data = _lookup_root_possibilities(
        target, nested_keys=nested_keys, none_if_missing=True, casefold=False
    )
    if root_data is not None:
        output = tuple(map(lambda d: _at_path(d, nested_keys), map(orjson.loads, root_data[1])))
        if all(isinstance(d, dict) for d in output):
            return _maybe_flatten(flatten, _merge_dicts(output, sort=sort))
        return _dedupe(output, sort=sort)

    data = _search_downward(target)
    resp: Dict[str, List[Any]] = {
        key.removeprefix(f'{target}.'): [
            orjson.loads(d) for d in (_lookup_possibilities(key, casefold=False) or ())
        ]
        for key in data
    }
    if flatten:
        return _flatten({node: _dedupe(vals, sort=sort) for node, vals in resp.items()})
    return _unflatten(resp, sort=sort)


def _at_path(data: Mapping, path: StrContainer, *, casefold: bool = False) -> Any:
    for key in path:
        if casefold:
            data = CaseInsensitiveDict(data)
        if not isinstance(data, MutableMapping) or key not in data:
            raise NodePathError(key)
        data = data[key]
    return data


@overload
def _lookup_root_possibilities(
    key: str,
    nested_keys: Optional[List[str]] = None,
    casefold: bool = True,
    none_if_missing: Literal[False] = False,
) -> Tuple[str, Dict[str, Any]]: ...


@overload
def _lookup_root_possibilities(
    key: str,
    nested_keys: Optional[List[str]] = None,
    casefold: bool = True,
    none_if_missing: Literal[True] = True,
) -> Optional[Tuple[str, Dict[str, Any]]]: ...


def _lookup_root_possibilities(
    key: str,
    nested_keys: Optional[List[str]] = None,
    casefold: bool = True,
    none_if_missing: bool = False,
) -> Optional[Tuple[str, Dict[str, Any]]]:
    if not key:
        raise InvalidNode('Key cannot be empty.')
    possible_values = None
    while key:
        keys = key.rsplit('.', 1)
        if len(keys) != 2:
            if none_if_missing:
                return None
            raise InvalidNode(f'{key} is not a valid node')
        key, sliced_key = keys
        if nested_keys is not None:
            nested_keys.append(sliced_key)
        possible_values = _lookup_possibilities(key, casefold)
        if possible_values is not None:
            break

    if possible_values is None:
        if none_if_missing:
            return None
        raise InvalidNode(f'{key} is not a valid node')

    if nested_keys:
        nested_keys.reverse()

    return key, possible_values


def _lookup_possibilities(node_name: str, casefold: bool = True) -> Optional[Dict[str, Any]]:
    """Return `{json_text: lookup_index}` for every value recorded under `node_name`."""
    if node_name not in NETWORK.nodes_by_name:
        return None

    lookup_values = NETWORK.nodes_by_name[node_name].possible_values
    actual_values = lookup_value_list(lookup_values)

    return {
        (actual.casefold() if casefold else actual): lookup
        for actual, lookup in zip(actual_values, lookup_values)
    }


def _search_downward(domain: str) -> Iterator[str]:
    found = False
    for i, node in enumerate(NETWORK.nodes_by_name.keys()):
        if not node.startswith(domain):
            continue
        key_len = len(domain)
        if len(node) > key_len and node[key_len] != '.':
            continue
        found = True
        yield NETWORK.node_names[i]

    if not found:
        raise InvalidNode(f'Unknown node: "{domain}"')


def _find_roots(targets: Union[str, StrContainer]) -> Iterator[str]:
    for target in targets:
        target = target.casefold()
        while True:
            if target in NETWORK.nodes_by_name:
                yield target
                break

            keys = target.rsplit('.', 1)
            if len(keys) > 1:
                target = keys[0]
                continue

            yield from _search_downward(keys[0])
            break


def _reassemble_targets(targets: StrContainer, profile: Dict[str, Any]) -> Dict[str, Any]:
    result = {}
    for target in targets:
        try:
            data = _at_path(profile, target.split('.'), casefold=True)
        except NodePathError as key:
            raise InvalidNode(f"'{target}' is not a valid key path (missing {key}).")
        result[target] = data
    return result


def _dedupe(lst: Iterable[Any], sort: bool) -> List[Any]:
    groups: Dict[type, list] = {}
    for item in lst:
        t = type(item)
        bucket = groups.setdefault(t, [])
        if item not in bucket:
            bucket.append(item)

    result = []
    for t in sorted(groups.keys(), key=lambda typ: typ.__name__):
        items = groups[t]
        if not sort or t in (list, dict):
            result.extend(items)
        else:
            result.extend(sorted(items))
    return result


def _unflatten(dictionary: Mapping[str, Any], sort: bool) -> Dict[str, Any]:
    result_dict: Dict[str, Any] = {}
    for key, value in dictionary.items():
        parts = key.split('.')
        d = result_dict
        for part in parts[:-1]:
            if part not in d:
                d[part] = {}
            d = d[part]
        if isinstance(value, list):
            value = _dedupe(value, sort=sort)
        d[parts[-1]] = value
    return result_dict


def _flatten(dictionary: Mapping[str, Any], parent_key: Any = False) -> Dict[str, Any]:
    items: List[Tuple[str, Any]] = []
    for key, value in dictionary.items():
        new_key = str(parent_key) + '.' + key if parent_key else key
        if isinstance(value, dict):
            items.extend(_flatten(value, new_key).items())
        else:
            items.append((new_key, value))
    return dict(items)


def _maybe_flatten(flatten: Optional[bool], data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    if flatten:
        return _flatten(data)
    return data


def _merge_dicts(dict_list: Iterable[Dict[str, Any]], sort: bool) -> Dict[str, Any]:
    dict_list = list(dict_list)
    if not dict_list:
        return {}

    merged: Dict[str, Any] = {}
    all_keys: Set[str] = set()
    for d in dict_list:
        all_keys.update(d.keys())

    for key in all_keys:
        values = [d[key] for d in dict_list if key in d]
        if all(isinstance(v, dict) for v in values):
            merged[key] = _merge_dicts(values, sort=sort)
        elif all(isinstance(v, list) for v in values):
            merged_list = []
            for lst in values:
                merged_list.extend(lst)
            merged[key] = _dedupe(merged_list, sort=sort)
        else:
            merged[key] = _dedupe(values, sort=sort)

    return merged


def _tupilize(value) -> Union[List[str], Tuple[str, ...]]:
    return value if isinstance(value, (tuple, list)) else (value,)


def _flatten_conditions(
    dictionary: Mapping[str, Any], parent_key: str = '', casefold: bool = False
) -> Dict[str, Any]:
    items: List[Tuple[str, Any]] = []
    for key, value in dictionary.items():
        new_key = parent_key + '.' + key if parent_key else key
        if isinstance(value, MutableMapping):
            items.extend(_flatten_conditions(value, new_key, casefold=casefold).items())
        else:
            if isinstance(value, (set, tuple)):
                value = tuple(orjson.dumps(v).decode() for v in value)
            elif not callable(value):
                value = orjson.dumps(value).decode()
            if casefold:
                new_key = new_key.casefold()
            items.append((new_key, value))
    return dict(items)


def build_evidence(
    conditions: Dict[str, Any], evidence: Dict[str, Set[str]], strict: Optional[bool] = None
) -> None:
    """Convert caller condition predicates/values into indexed node evidence."""
    if strict is None:
        strict = True

    flat_conditions = _flatten_conditions(conditions, casefold=True)

    for key, value in flat_conditions.items():
        possible_values = _lookup_possibilities(key)

        nested_keys: List[str] = []
        if possible_values is None:
            key, possible_values = _lookup_root_possibilities(key, nested_keys)
        key = NETWORK.nodes_by_name[key].name

        evidence[key] = set()

        for value_con in _tupilize(value):
            if callable(value_con):
                val = value_con
            else:
                val = orjson.loads(value_con.casefold())

            if nested_keys:
                nested_keys = [s.casefold() for s in nested_keys]
                for poss_value, lookup_index in possible_values.items():
                    outputted_possible = orjson.loads(poss_value)
                    try:
                        target_value = _at_path(outputted_possible, nested_keys)
                    except NodePathError:
                        continue
                    if callable(val) and val(target_value):
                        evidence[key].add(lookup_index)
                    elif target_value == val:
                        evidence[key].add(lookup_index)

                if not evidence[key]:
                    if callable(val):
                        raise InvalidConstraints(
                            f'The passed function ({val}) yielded no possible values for "{key}" '
                            f'at "{".".join(nested_keys)}"'
                        )
                    raise InvalidConstraints(
                        f'{value_con} is not a possible value for "{key}" '
                        f'at "{".".join(nested_keys)}"'
                    )
                continue

            if callable(val):
                found = False
                for possible_val, lookup_index in possible_values.items():
                    if val(orjson.loads(possible_val)):
                        evidence[key].add(lookup_index)
                        found = True
                if not found:
                    raise InvalidConstraints(
                        f'The passed function ({val}) yielded no possible values for "{key}"'
                    )
                continue

            lookup_index = possible_values.get(value_con.casefold())
            if lookup_index is None:
                raise InvalidConstraints(f'{value_con} is not a possible value for "{key}"')
            evidence[key].add(lookup_index)

    while True:
        try:
            NETWORK.validate_evidence(evidence)
        except RestrictiveConstraints as e:
            if strict:
                raise e
            evidence.pop(next(iter(evidence.keys())))
        break


def _assert_dict_xor_kwargs(
    passed_dict: Optional[Dict[str, Any]], passed_kwargs: Optional[Dict[str, Any]]
) -> None:
    if passed_dict is None and passed_kwargs is None:
        return
    if passed_dict and passed_kwargs:
        raise ValueError(
            f'Cannot pass values as dict & as parameters: {passed_dict} and {passed_kwargs}'
        )
    if not isinstance(passed_dict or passed_kwargs, dict):
        raise ValueError(
            'Invalid argument. Constraints must be passed as kwargs or as a dictionary.'
        )


def _make_output_dict(data: Dict[str, Any], flatten: Optional[bool]) -> Dict[str, Any]:
    if flatten:
        values = lookup_value_list(data.values())
        for key, value in zip(data.keys(), values):
            data[key] = orjson.loads(value)
        return _flatten(data)

    result_dict: Dict[str, Any] = {}
    for key, value in zip(data.keys(), lookup_value_list(data.values())):
        parts = key.split('.')
        d = result_dict
        for part in parts[:-1]:
            if part not in d:
                d[part] = {}
            d = d[part]
        d[parts[-1]] = orjson.loads(value)

    return result_dict


__all__ = ('query',)
