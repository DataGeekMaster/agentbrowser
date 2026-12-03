import inspect
import platform
import warnings
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Optional, Type

from agentbrowser.pkgman import load_yaml

WARNINGS_DATA = load_yaml('warnings.yml')


def _warn_from_caller(message: str, category: Type[Warning]) -> None:
    """Attribute the warning to the first frame outside this package, so it
    points at the user's call rather than at agentbrowser internals."""
    current_module = Path(__file__).parent
    frame = inspect.currentframe()
    while frame:
        if not Path(frame.f_code.co_filename).is_relative_to(current_module):
            break
        frame = frame.f_back

    if frame:
        warnings.warn_explicit(
            message,
            category=category,
            filename=frame.f_code.co_filename,
            lineno=frame.f_lineno,
        )
        return

    warnings.warn(message, category=category)


class ConfigWarning(RuntimeWarning):
    """
    Raised when a passed configuration option may cause compatibility or consistency issues.
    """

    @staticmethod
    def warn(warning_key: str, suppress_warnings: Optional[bool] = None) -> None:
        """
        Warns the user if a passed parameter may cause configuration inconsistencies.
        """
        warning = WARNINGS_DATA[warning_key]
        if suppress_warnings:
            return
        if suppress_warnings is not None:
            warning += '\nIf this is intentional, pass `suppress_warnings=True`.'
        _warn_from_caller(warning, ConfigWarning)


def _browser_version() -> str:
    from agentbrowser.exceptions import AgentbrowserNotInstalled
    from agentbrowser.pkgman import installed_verstr

    try:
        return installed_verstr()
    except AgentbrowserNotInstalled:
        return 'not installed'


class FallbackWarning(RuntimeWarning):
    """
    Raised when part of an environment profile could not be sampled and a substitute was used.
    """

    @staticmethod
    def warn(what: str, instead: str, error: Exception, profile_id: Optional[str] = None) -> None:
        """
        Warns that `what` failed with `error` and the profile uses `instead`.
        """
        try:
            agentbrowser_version = version('agentbrowser')
        except PackageNotFoundError:
            agentbrowser_version = 'source checkout'
        lines = [
            f'agentbrowser: {agentbrowser_version}',
            f'browser: {_browser_version()}',
            f'os: {platform.platform()}',
            f'python: {platform.python_version()}',
            f'error: {type(error).__name__}: {error}',
        ]
        if profile_id:
            lines.append(f'profile: {profile_id}')
        report = '\n'.join(f'    {line}' for line in lines)
        _warn_from_caller(
            WARNINGS_DATA['fallback'].format(what=what, instead=instead, report=report),
            FallbackWarning,
        )
