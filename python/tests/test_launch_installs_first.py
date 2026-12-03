"""
launch_options() resolves the browser it will launch before reading its version.

It used to read the version of the active install first and resolve the binary
last. With nothing installed that raised AgentbrowserNotInstalled ("run `agentbrowser
fetch`") before the download in agentbrowser_path() was ever reached, while
the TypeScript launcher downloaded. With an outdated install it generated the
identity for the old Firefox version and then launched the upgraded one.
"""

import pytest

from agentbrowser import utils
from agentbrowser.exceptions import AgentbrowserNotInstalled


@pytest.fixture
def nothing_installed(monkeypatch, tmp_path):
    """No active install; launch_path() is where the download happens."""
    binary = tmp_path / "agentbrowser-bin"
    downloads = []

    def installed_verstr():
        if not downloads:
            raise AgentbrowserNotInstalled("Official is not installed. Please run `agentbrowser fetch` to install.")
        return "157.0-beta.34"

    def launch_path(*_args, **_kwargs):
        downloads.append(True)
        return str(binary)

    seen = {}

    def from_sampled_profile(_profile, ff_version, *_args, **_kwargs):
        seen["ff_version"] = ff_version
        return {}

    monkeypatch.setattr(utils, "installed_verstr", installed_verstr)
    monkeypatch.setattr(utils, "launch_path", launch_path)
    monkeypatch.setattr(utils, "generate_profile", lambda *args, **kwargs: object())
    monkeypatch.setattr(utils, "from_sampled_profile", from_sampled_profile)
    for name in ("add_default_addons", "get_screen_cons", "fix_navigator_arch",
                 "follow_baseline_protection", "clamp_window_dimensions",
                 "set_media_devices_defaults", "validate_config"):
        monkeypatch.setattr(utils, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(utils, "_generate_random_font_subset", lambda *args, **kwargs: [])
    monkeypatch.setattr(utils, "draw_voice_config", lambda *args, **kwargs: {"voices": []})
    monkeypatch.setattr(utils, "get_env_vars", lambda *args, **kwargs: {})
    return downloads, seen, str(binary)


def test_a_first_launch_installs_instead_of_raising(nothing_installed):
    downloads, seen, binary = nothing_installed

    options = utils.launch_options(headless=True, suppress_warnings=True)

    assert downloads
    assert options["executable_path"] == binary
    assert seen["ff_version"] == "157"
