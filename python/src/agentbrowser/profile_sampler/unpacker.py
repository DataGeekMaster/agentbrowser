import base64
from typing import List, Tuple

import numpy as np
from indexed_zstd import IndexedZstdFile

from .model_data import VALUES_DATA, VALUES_JSON, __is_module__, extract_json


def load_values_json() -> List[Tuple[str, int]]:
    values_json = extract_json(VALUES_JSON)
    return list(values_json.items())


VALUE_PAIRS: List[Tuple[str, int]] = [] if __is_module__() else load_values_json()


def base85_to_int(s: str) -> int:
    decoded_bytes = base64.b85decode(s)
    return int.from_bytes(decoded_bytes, byteorder='big')


def get_dat_file():
    """Return a seekable reader over the value table binary file."""
    if VALUES_DATA.exists():
        return open(VALUES_DATA, 'rb')
    zst_path = VALUES_DATA.with_suffix('.dat.zst')
    if zst_path.exists():
        return IndexedZstdFile(str(zst_path))
    raise FileNotFoundError(f'Missing required value data file: {VALUES_DATA}')


def lookup_value(index: str) -> str:
    offset, length = VALUE_PAIRS[base85_to_int(index)]
    with get_dat_file() as file:
        file.seek(int(offset, 16))
        return file.read(length).decode('utf-8')


def lookup_value_list(index_list) -> np.ndarray:
    """Resolve an iterable of base85 lookup indices into serialized JSON strings."""
    value_map = np.empty(len(index_list), dtype=object)
    sorted_indices = sorted(
        (base85_to_int(lookup_index), n) for n, lookup_index in enumerate(index_list)
    )
    with get_dat_file() as file:
        for index, n in sorted_indices:
            offset, length = VALUE_PAIRS[index]
            file.seek(int(offset, 16))
            value_map[n] = file.read(length).decode('utf-8')
    return value_map
