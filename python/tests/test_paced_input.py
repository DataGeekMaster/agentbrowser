"""PacedInput launch configuration: paced(), with the parts it is passed, or raw()
per channel, run by the driver. Nothing of it reaches the browser's config."""


import pytest

from agentbrowser import utils
from agentbrowser.paced_input import CHANNELS, paced, normalize, raw


def noop(*_args, **_kwargs):
    return None


@pytest.fixture
def captured_launch_config(monkeypatch):
    captured = {}

    monkeypatch.setattr(utils, "generate_profile", lambda **_kwargs: object())
    monkeypatch.setattr(utils, "from_sampled_profile", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(utils, "get_screen_cons", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        utils, "_generate_random_font_subset", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(
        utils, "draw_voice_config", lambda *_args, **_kwargs: {"voices": []}
    )
    monkeypatch.setattr(utils, "validate_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(utils, "add_default_addons", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(utils, "fix_navigator_arch", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        utils, "follow_baseline_protection", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        utils, "clamp_window_dimensions", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(utils, "installed_verstr", lambda *_args, **_kwargs: "152.0")
    monkeypatch.setattr(utils, "launch_path", lambda *_args, **_kwargs: "/agentbrowser")
    monkeypatch.setattr(utils.ConfigWarning, "warn", lambda *_args, **_kwargs: None)

    def capture_env(config, _target_os, **_kwargs):
        captured.clear()
        captured.update(config)
        return {}

    monkeypatch.setattr(utils, "get_env_vars", capture_env)

    def launch(paced_input):
        utils.launch_options(
            paced_input=paced_input,
            block_webgl=True,
            suppress_warnings=True,
        )
        return captured.copy()

    return launch


@pytest.mark.parametrize(
    "paced_input",
    [
        None,
        False,
        True,
        {},
        {"mouse": raw()},
        {"mouse": paced(move=noop), "keyboard": paced(type=noop), "scroll": paced(wheel=noop), "seed": 9,
         "settings": {"typing": {"wpm": 70}}},
        {"keyboard": raw(), "seed": 2**32 - 1},
    ],
)
def test_no_paced_key_reaches_the_browser(captured_launch_config, paced_input) -> None:
    config = captured_launch_config(paced_input)
    assert not [key for key in config if key.startswith("paced_input")]


def test_no_pacing_is_raw_and_pacing_is_paced() -> None:
    for off in (None, False):
        assert normalize(off) == ({channel: raw() for channel in CHANNELS}, None, {})
    assert normalize(True) == ({channel: paced() for channel in CHANNELS}, None, {})
    engines, seed, settings = normalize({"scroll": paced(into_view=noop), "keyboard": {"engine": "paced", "options": {}},
                                         "seed": 5, "settings": {"typing": {"wpm": 70}}})
    assert engines["mouse"] == paced() and engines["keyboard"] == paced()
    assert engines["scroll"] == paced(into_view=noop)
    assert seed == 5 and settings == {"typing": {"wpm": 70}}


@pytest.mark.parametrize(
    "paced_input",
    [1.5, 2, {"mouse": "paced"}, {"mouse": {"engine": "auto", "options": {}}}],
)
def test_in_browser_pacing_is_refused(paced_input) -> None:
    with pytest.raises(ValueError, match="the browser does not pace input natively"):
        normalize(paced_input)


@pytest.mark.parametrize(
    "paced_input, message",
    [
        ({"touch": raw()}, "no channel"),
        ({"seed": -1}, "seed"),
        ({"seed": 2**32}, "seed"),
        ({"seed": True}, "seed"),
        ({"seed": "1"}, "seed"),
        ({"mouse": 3}, "is not an engine"),
        ({"mouse": {"engine": "paced", "options": {"speed": 1}}}, r"paced\(\) has no part 'speed'"),
        ({"mouse": {"engine": "paced", "options": {"maxTime": 1}}}, r"paced\(\) has no part 'maxTime'"),
        ({"mouse": paced(type=noop)}, r'paced_input\["mouse"\]: paced\(type=...\) is not a mouse part'),
        ({"keyboard": {"engine": "paced", "options": {"wpm": 70}}}, r"paced\(\) has no part 'wpm'.*paced_input\[\"settings\"\]"),
        ({"settings": 70}, r'paced_input\["settings"\] must be a settings mapping'),
        ({"settings": {"typing": {"speed": 70}}}, r"paced_input\[\"settings\"\]: paced: unknown settings key 'speed'"),
        ({"keyboard": {"engine": "paced", "options": {"type": "fast"}}}, "takes the function that replaces the part"),
        ({"mouse": {"engine": "custom", "fn": noop}}, "is not an engine"),
        ({"mouse": {"engine": "raw", "options": {"speed": 1}}}, "takes no options"),
    ],
)
def test_malformed_settings_are_refused(paced_input, message) -> None:
    with pytest.raises(ValueError, match=message):
        normalize(paced_input)


def test_launch_options_refuses_in_browser_pacing(captured_launch_config) -> None:
    with pytest.raises(ValueError, match="the browser does not pace input natively"):
        captured_launch_config(1.5)
