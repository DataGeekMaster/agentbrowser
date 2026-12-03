import os
from pathlib import Path

import orjson


def _resolve_data_dir() -> Path:
    custom = os.getenv('AGENTBROWSER_PROFILE_DATA')
    if custom:
        return Path(custom)
    return Path(__file__).resolve().parent.parent / 'data'


DATA_DIR = _resolve_data_dir()

NETWORK_FILE = DATA_DIR / 'profile-network.json'
VALUES_JSON = DATA_DIR / 'profile-values.json'
VALUES_DATA = DATA_DIR / 'profile-values.dat'

FILE_PAIRS = (
    (NETWORK_FILE, NETWORK_FILE.with_suffix('.json.zst')),
    (VALUES_JSON, VALUES_JSON.with_suffix('.json.zst')),
    (VALUES_DATA, VALUES_DATA.with_suffix('.dat.zst')),
)


def _zstd_decompress(data: bytes) -> bytes:
    """Decompress zstd payloads across Python versions."""
    try:
        from compression import zstd  # Python 3.14+ stdlib

        return zstd.decompress(data)
    except ImportError:
        pass
    try:
        from backports import zstd

        return zstd.decompress(data)
    except ImportError:
        pass
    import zstandard

    return zstandard.ZstdDecompressor().decompress(data)


def extract_json(path: Path) -> dict:
    """Read JSON from an uncompressed file or its adjacent `.json.zst` archive."""
    if path.exists():
        with open(path, 'rb') as f:
            return orjson.loads(f.read())

    zst_path = path.with_suffix('.json.zst')
    if zst_path.exists():
        with open(zst_path, 'rb') as f:
            return orjson.loads(_zstd_decompress(f.read()))

    raise FileNotFoundError(f'Missing required profile data file: {path}')


def __is_module__() -> bool:
    return bool(os.getenv('AGENTBROWSER_SAMPLER_NO_INIT'))


def assert_data_present() -> None:
    """Verify bundled or user-supplied profile model files exist locally."""
    if __is_module__():
        return
    missing = [
        f'{plain.name} (or {compressed.name})'
        for plain, compressed in FILE_PAIRS
        if not plain.exists() and not compressed.exists()
    ]
    if missing:
        raise FileNotFoundError(
            f'Missing bundled profile model files in {DATA_DIR}: {", ".join(missing)}'
        )


assert_data_present()
