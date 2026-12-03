#!/usr/bin/env python3
"""CLI read-only: buka satu atau beberapa URL dengan Agentbrowser lalu cetak teksnya.

Pasang dulu:
    pip install "agentbrowser[geoip] @ git+https://github.com/DataGeekMaster/agentbrowser.git#subdirectory=python"
    agentbrowser fetch
"""

import sys
from pathlib import Path

try:
    from agentbrowser.page_reader import main
except ModuleNotFoundError:
    # Dijalankan dari clone repo tanpa pip install: pakai sumber di python/src.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python" / "src"))
    from agentbrowser.page_reader import main

from platformdirs import user_data_dir

# Profil (cookie login) di folder data pengguna, bukan folder proyek, agar tidak ikut ter-commit.
PROFILE_DIR = Path(user_data_dir("agentbrowser", appauthor=False)) / "profile"

if __name__ == "__main__":
    raise SystemExit(main(default_profile_dir=PROFILE_DIR))
