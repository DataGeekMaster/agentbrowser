"""Bundled profile model verification and local profile_sampler checks."""

import ast
from pathlib import Path

import pytest

from agentbrowser import profile_model
from agentbrowser.exceptions import ProfileModelError
from agentbrowser.profile_model import REQUIRED_DATA_FILES, ensure_profile_model, load_profile_model

PACKAGE = Path(profile_model.__file__).resolve().parent


def test_only_the_model_module_imports_profile_sampler():
    """Callers obtain the sampler via profile_model.load_profile_model()."""
    offenders = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if path.name == "profile_model.py" or "profile_sampler" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("profile_sampler"):
                offenders.append(f"{path.relative_to(PACKAGE)}:{node.lineno}")
            elif isinstance(node, ast.Import) and any(
                "profile_sampler" in alias.name for alias in node.names
            ):
                offenders.append(f"{path.relative_to(PACKAGE)}:{node.lineno}")
    assert offenders == []


def test_bundled_data_files_exist_and_verify():
    data_dir = ensure_profile_model()
    for name in REQUIRED_DATA_FILES:
        assert (data_dir / name).is_file(), name


def test_missing_data_file_raises_profile_model_error(tmp_path):
    empty = tmp_path / "empty_data"
    empty.mkdir()
    with pytest.raises(ProfileModelError, match="Missing bundled profile model files"):
        ensure_profile_model(empty)


def test_load_profile_model_generates_firefox_profile():
    sampler = load_profile_model()
    gen = sampler.Generator()
    for os_label in ("Windows", "macOS", "Linux"):
        profile = gen.generate(browser="Firefox", os=os_label)
        assert isinstance(profile, dict)
        assert "Firefox/" in (profile.get("navigator") or {}).get("userAgent", "")
        assert "screen" in profile and "window" in profile


def test_sampler_utils_lookup_possibilities():
    sampler = load_profile_model()
    opts = sampler.utils._lookup_possibilities("os")
    assert opts and any("linux" in k for k in opts)
