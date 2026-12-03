"""Local bundled environment profile model loader.

Replaces external network-fetched generators with the package's bundled
profile model data in ``src/agentbrowser/data/``.
"""

from pathlib import Path
from types import ModuleType
from typing import Optional

from . import profile_sampler
from .exceptions import ProfileModelError

DATA_DIR: Path = Path(__file__).resolve().parent / 'data'
REQUIRED_DATA_FILES = (
    'profile-network.json.zst',
    'profile-values.json.zst',
    'profile-values.dat.zst',
)


def profile_data_dir() -> Path:
    """Directory holding the bundled profile model archives."""
    return DATA_DIR


def ensure_profile_model(data_dir: Optional[Path] = None) -> Path:
    """Verify bundled profile model archives are present and readable."""
    target = data_dir or DATA_DIR
    missing = [name for name in REQUIRED_DATA_FILES if not (target / name).is_file()]
    if missing:
        raise ProfileModelError(
            f'Missing bundled profile model files in {target}: {", ".join(missing)}'
        )
    return target


def load_profile_model() -> ModuleType:
    """Return the internal profile_sampler module after verifying local model data."""
    ensure_profile_model()
    return profile_sampler
