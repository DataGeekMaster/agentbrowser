"""Default runtime wrapper for local workspace sessions.

Applies standard session settings (host OS alignment, IP-based locale/timezone,
recorded desktop presets, canvas readback isolation, paced interaction timing,
standard cache, DNS-over-HTTPS fallback, navigation resilience, automatic
session state reuse, and optional local proxy config) automatically on every launch.
"""

import json
import os as _os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit, urlunsplit

from .async_api import AsyncAgentbrowser as _BaseAsyncAgentbrowser
from .async_api import AsyncNewBrowser as _base_async_new_browser
from .async_api import AsyncNewContext as _base_async_new_context
from .browser_profiles import get_random_preset
from .paced_input import paced, raw
from .pkgman import INSTALL_DIR
from .server import launch_server as _base_launch_server
from .sync_api import Agentbrowser as _BaseAgentbrowser
from .sync_api import NewBrowser as _base_new_browser
from .sync_api import NewContext as _base_new_context
from .utils import launch_options as _base_launch_options

_HOST_OS_MAP = {"win32": "windows", "darwin": "macos", "linux": "linux"}
_DEFAULT_DOH_URI = "https://" + "mozilla.cloudflare-dns.com/dns-query"
_NAV_WRAPPED_ATTR = "_agentbrowser_nav_resilience"
_TIMEOUT_TOKENS = ("Timeout", "NS_ERROR_NET_TIMEOUT")
_TRANSIENT_TOKENS = ("NS_ERROR_NET_RESET", "NS_BINDING_ABORTED", "NS_ERROR_CONNECTION_REFUSED")
_WARMUP_BODY_MARKERS = ("blocked by network security",)


def _local_state_root() -> Path:
    if sys.platform == "win32":
        local_app = _os.environ.get("LOCALAPPDATA")
        if local_app:
            return Path(local_app) / "agentbrowser"
    return INSTALL_DIR.parent


PROXY_CONFIG_FILE: Path = _local_state_root() / "proxy_config.json"
SESSION_STATE_FILE: Path = _local_state_root() / "session_state.json"


def _auto_reuse_enabled() -> bool:
    return not bool(_os.environ.get("AGENTBROWSER_NO_AUTO_REUSE"))


def get_session_state_file() -> Path:
    custom = _os.environ.get("AGENTBROWSER_SESSION_STATE_FILE", "").strip()
    return Path(custom) if custom else SESSION_STATE_FILE


def _valid_storage_state_path() -> Optional[str]:
    if not _auto_reuse_enabled():
        return None
    sf = get_session_state_file()
    if not sf.is_file():
        return None
    try:
        data = json.loads(sf.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("cookies"), list):
            return str(sf)
    except Exception:
        pass
    return None


def merge_save_storage_state(new_state: Optional[Dict[str, Any]], state_file: Optional[Path] = None) -> None:
    """Atomically merge cookies and origins into the shared session state file."""
    if not _auto_reuse_enabled() or not isinstance(new_state, dict):
        return
    new_cookies = new_state.get("cookies") if isinstance(new_state.get("cookies"), list) else []
    new_origins = new_state.get("origins") if isinstance(new_state.get("origins"), list) else []
    if not new_cookies and not new_origins:
        return

    sf = state_file or get_session_state_file()
    sf.parent.mkdir(parents=True, exist_ok=True)

    existing_cookies: List[Dict[str, Any]] = []
    existing_origins: List[Dict[str, Any]] = []
    if sf.is_file():
        try:
            old = json.loads(sf.read_text(encoding="utf-8"))
            if isinstance(old, dict):
                if isinstance(old.get("cookies"), list):
                    existing_cookies = old["cookies"]
                if isinstance(old.get("origins"), list):
                    existing_origins = old["origins"]
        except Exception:
            pass

    now = time.time()
    cookie_map: Dict[tuple, Dict[str, Any]] = {}
    for c in existing_cookies + new_cookies:
        if not isinstance(c, dict):
            continue
        exp = c.get("expires")
        if isinstance(exp, (int, float)) and 0 < exp < now:
            continue
        key = (c.get("domain", ""), c.get("path", "/"), c.get("name", ""))
        cookie_map[key] = c

    origin_map: Dict[str, Dict[str, Any]] = {}
    for o in existing_origins + new_origins:
        if not isinstance(o, dict) or not o.get("origin"):
            continue
        origin_key = str(o["origin"])
        prev = origin_map.get(origin_key)
        if prev and isinstance(prev.get("localStorage"), list) and isinstance(o.get("localStorage"), list):
            ls_map = {
                str(item.get("name")): item
                for item in prev["localStorage"]
                if isinstance(item, dict) and "name" in item
            }
            for item in o["localStorage"]:
                if isinstance(item, dict) and "name" in item:
                    ls_map[str(item.get("name"))] = item
            origin_map[origin_key] = {"origin": origin_key, "localStorage": list(ls_map.values())}
        else:
            origin_map[origin_key] = o

    merged = {"cookies": list(cookie_map.values()), "origins": list(origin_map.values())}
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".ab_state_", suffix=".tmp", dir=str(sf.parent))
        try:
            with _os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(merged, fh, ensure_ascii=False)
            _os.replace(tmp_name, sf)
        except Exception:
            try:
                _os.unlink(tmp_name)
            except Exception:
                pass
    except Exception:
        pass


def _default_host_os() -> str:
    return _HOST_OS_MAP.get(sys.platform, "windows")


def _parent_warmup_url(url: str) -> Optional[str]:
    """Derive parent section URL (e.g. /r/indonesia/ from /r/indonesia/search/...)."""
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return None
    segments = [s for s in parts.path.split("/") if s]
    if "search" in segments:
        idx = segments.index("search")
        parent_path = "/" + "/".join(segments[:idx]) + ("/" if idx > 0 else "")
        return f"{parts.scheme}://{parts.netloc}{parent_path}"
    if segments:
        return f"{parts.scheme}://{parts.netloc}/"
    return None


def _needs_warmup_check(requested_url: str, final_url: str) -> bool:
    req_l = (requested_url or "").lower()
    fin_l = (final_url or "").lower()
    return "/search" in req_l or "solution=" in fin_l


def _save_context_state_sync(context: Any) -> None:
    if not _auto_reuse_enabled() or context is None:
        return
    try:
        state_fn = getattr(context, "storage_state", None)
        if callable(state_fn):
            merge_save_storage_state(state_fn())
    except Exception:
        pass


async def _save_context_state_async(context: Any) -> None:
    if not _auto_reuse_enabled() or context is None:
        return
    try:
        state_fn = getattr(context, "storage_state", None)
        if callable(state_fn):
            merge_save_storage_state(await state_fn())
    except Exception:
        pass


def _wrap_page_sync(page: Any, save_on_close: bool = False) -> Any:
    if page is None or getattr(page, _NAV_WRAPPED_ATTR, False):
        return page
    orig_goto = getattr(page, "goto", None)
    if not callable(orig_goto):
        return page

    def resilient_goto(url: str, *args: Any, **kwargs: Any) -> Any:
        wait_until = kwargs.get("wait_until")
        orig_timeout = kwargs.get("timeout")
        can_commit_fallback = wait_until != "commit" and (orig_timeout is None or orig_timeout >= 10000)

        first_kwargs = dict(kwargs)
        if can_commit_fallback:
            first_kwargs["timeout"] = min(int(orig_timeout), 12000) if orig_timeout is not None else 12000

        response = None
        try:
            response = orig_goto(url, *args, **first_kwargs)
        except Exception as exc:
            msg = str(exc)
            if can_commit_fallback and any(tok in msg for tok in _TIMEOUT_TOKENS):
                commit_timeout = min(max(12000, int(orig_timeout) // 2), 18000) if orig_timeout is not None else 15000
                commit_kwargs = dict(kwargs)
                commit_kwargs["wait_until"] = "commit"
                commit_kwargs["timeout"] = commit_timeout
                last_err: Optional[Exception] = None
                for attempt in range(2):
                    try:
                        response = orig_goto(url, *args, **commit_kwargs)
                        last_err = None
                        break
                    except Exception as c_exc:
                        last_err = c_exc
                        if attempt == 0 and any(tok in str(c_exc) for tok in _TIMEOUT_TOKENS + _TRANSIENT_TOKENS):
                            time.sleep(1.0)
                            continue
                        raise
                if last_err is not None:
                    raise last_err
                try:
                    page.wait_for_timeout(2500)
                except Exception:
                    pass
            elif any(tok in msg for tok in _TRANSIENT_TOKENS):
                time.sleep(1.0)
                response = orig_goto(url, *args, **kwargs)
            else:
                raise

        if _needs_warmup_check(url, getattr(page, "url", "")):
            body_head = ""
            for attempt in range(2):
                try:
                    body_head = (
                        page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 400)") or ""
                    ).lower()
                except Exception:
                    body_head = ""
                if body_head.strip() or attempt == 1:
                    break
                try:
                    page.wait_for_timeout(1500)
                except Exception:
                    time.sleep(1.5)
            if any(m in body_head for m in _WARMUP_BODY_MARKERS):
                warmup_url = _parent_warmup_url(url)
                if warmup_url and warmup_url.rstrip("/") != url.rstrip("/"):
                    try:
                        orig_goto(warmup_url, wait_until="domcontentloaded", timeout=20000)
                        page.wait_for_timeout(3000)
                        response = orig_goto(url, *args, **kwargs)
                    except Exception:
                        pass
        return response

    try:
        setattr(page, "goto", resilient_goto)
        if save_on_close:
            orig_close = getattr(page, "close", None)
            if callable(orig_close):
                def wrapped_close(*args: Any, **kwargs: Any) -> Any:
                    _save_context_state_sync(getattr(page, "context", None))
                    return orig_close(*args, **kwargs)

                setattr(page, "close", wrapped_close)
        setattr(page, _NAV_WRAPPED_ATTR, True)
    except Exception:
        pass
    return page


def _wrap_context_sync(context: Any) -> Any:
    if context is None or getattr(context, _NAV_WRAPPED_ATTR, False):
        return context
    orig_new_page = getattr(context, "new_page", None)
    if callable(orig_new_page):
        def wrapped_new_page(*args: Any, **kwargs: Any) -> Any:
            return _wrap_page_sync(orig_new_page(*args, **kwargs))

        try:
            setattr(context, "new_page", wrapped_new_page)
        except Exception:
            pass

    orig_close = getattr(context, "close", None)
    if callable(orig_close):
        def wrapped_close(*args: Any, **kwargs: Any) -> Any:
            _save_context_state_sync(context)
            return orig_close(*args, **kwargs)

        try:
            setattr(context, "close", wrapped_close)
        except Exception:
            pass

    for existing in getattr(context, "pages", ()) or ():
        _wrap_page_sync(existing)
    try:
        setattr(context, _NAV_WRAPPED_ATTR, True)
    except Exception:
        pass
    return context


def _attach_nav_resilience_sync(handle: Any) -> Any:
    if handle is None or getattr(handle, _NAV_WRAPPED_ATTR, False):
        return handle

    orig_new_context = getattr(handle, "new_context", None)
    if callable(orig_new_context):
        # Browser instance: inject shared storage_state into new_context() & new_page(),
        # and flush all open contexts' state before browser.close().
        def wrapped_new_context(*args: Any, **kwargs: Any) -> Any:
            if "storage_state" not in kwargs:
                state_path = _valid_storage_state_path()
                if state_path:
                    kwargs["storage_state"] = state_path
            return _wrap_context_sync(orig_new_context(*args, **kwargs))

        orig_new_page = getattr(handle, "new_page", None)
        if callable(orig_new_page):
            def wrapped_browser_new_page(*args: Any, **kwargs: Any) -> Any:
                if "storage_state" not in kwargs:
                    state_path = _valid_storage_state_path()
                    if state_path:
                        kwargs["storage_state"] = state_path
                return _wrap_page_sync(orig_new_page(*args, **kwargs), save_on_close=True)

            try:
                setattr(handle, "new_page", wrapped_browser_new_page)
            except Exception:
                pass

        orig_close = getattr(handle, "close", None)
        if callable(orig_close):
            def wrapped_browser_close(*args: Any, **kwargs: Any) -> Any:
                for ctx in list(getattr(handle, "contexts", ()) or ()):
                    _save_context_state_sync(ctx)
                return orig_close(*args, **kwargs)

            try:
                setattr(handle, "close", wrapped_browser_close)
            except Exception:
                pass

        try:
            setattr(handle, "new_context", wrapped_new_context)
            setattr(handle, _NAV_WRAPPED_ATTR, True)
        except Exception:
            pass
        return handle

    # Persistent BrowserContext instance
    return _wrap_context_sync(handle)


def _wrap_page_async(page: Any, save_on_close: bool = False) -> Any:
    if page is None or getattr(page, _NAV_WRAPPED_ATTR, False):
        return page
    orig_goto = getattr(page, "goto", None)
    if not callable(orig_goto):
        return page

    async def resilient_goto(url: str, *args: Any, **kwargs: Any) -> Any:
        import asyncio

        wait_until = kwargs.get("wait_until")
        orig_timeout = kwargs.get("timeout")
        can_commit_fallback = wait_until != "commit" and (orig_timeout is None or orig_timeout >= 10000)

        first_kwargs = dict(kwargs)
        if can_commit_fallback:
            first_kwargs["timeout"] = min(int(orig_timeout), 12000) if orig_timeout is not None else 12000

        response = None
        try:
            response = await orig_goto(url, *args, **first_kwargs)
        except Exception as exc:
            msg = str(exc)
            if can_commit_fallback and any(tok in msg for tok in _TIMEOUT_TOKENS):
                commit_timeout = min(max(12000, int(orig_timeout) // 2), 18000) if orig_timeout is not None else 15000
                commit_kwargs = dict(kwargs)
                commit_kwargs["wait_until"] = "commit"
                commit_kwargs["timeout"] = commit_timeout
                last_err: Optional[Exception] = None
                for attempt in range(2):
                    try:
                        response = await orig_goto(url, *args, **commit_kwargs)
                        last_err = None
                        break
                    except Exception as c_exc:
                        last_err = c_exc
                        if attempt == 0 and any(tok in str(c_exc) for tok in _TIMEOUT_TOKENS + _TRANSIENT_TOKENS):
                            await asyncio.sleep(1.0)
                            continue
                        raise
                if last_err is not None:
                    raise last_err
                try:
                    await page.wait_for_timeout(2500)
                except Exception:
                    pass
            elif any(tok in msg for tok in _TRANSIENT_TOKENS):
                await asyncio.sleep(1.0)
                response = await orig_goto(url, *args, **kwargs)
            else:
                raise

        if _needs_warmup_check(url, getattr(page, "url", "")):
            body_head = ""
            for attempt in range(2):
                try:
                    body_head = (
                        await page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 400)") or ""
                    ).lower()
                except Exception:
                    body_head = ""
                if body_head.strip() or attempt == 1:
                    break
                try:
                    await page.wait_for_timeout(1500)
                except Exception:
                    await asyncio.sleep(1.5)
            if any(m in body_head for m in _WARMUP_BODY_MARKERS):
                warmup_url = _parent_warmup_url(url)
                if warmup_url and warmup_url.rstrip("/") != url.rstrip("/"):
                    try:
                        await orig_goto(warmup_url, wait_until="domcontentloaded", timeout=20000)
                        await page.wait_for_timeout(3000)
                        response = await orig_goto(url, *args, **kwargs)
                    except Exception:
                        pass
        return response

    try:
        setattr(page, "goto", resilient_goto)
        if save_on_close:
            orig_close = getattr(page, "close", None)
            if callable(orig_close):
                async def wrapped_close(*args: Any, **kwargs: Any) -> Any:
                    await _save_context_state_async(getattr(page, "context", None))
                    return await orig_close(*args, **kwargs)

                setattr(page, "close", wrapped_close)
        setattr(page, _NAV_WRAPPED_ATTR, True)
    except Exception:
        pass
    return page


def _wrap_context_async(context: Any) -> Any:
    if context is None or getattr(context, _NAV_WRAPPED_ATTR, False):
        return context
    orig_new_page = getattr(context, "new_page", None)
    if callable(orig_new_page):
        async def wrapped_new_page(*args: Any, **kwargs: Any) -> Any:
            return _wrap_page_async(await orig_new_page(*args, **kwargs))

        try:
            setattr(context, "new_page", wrapped_new_page)
        except Exception:
            pass

    orig_close = getattr(context, "close", None)
    if callable(orig_close):
        async def wrapped_close(*args: Any, **kwargs: Any) -> Any:
            await _save_context_state_async(context)
            return await orig_close(*args, **kwargs)

        try:
            setattr(context, "close", wrapped_close)
        except Exception:
            pass

    for existing in getattr(context, "pages", ()) or ():
        _wrap_page_async(existing)
    try:
        setattr(context, _NAV_WRAPPED_ATTR, True)
    except Exception:
        pass
    return context


def _attach_nav_resilience_async(handle: Any) -> Any:
    if handle is None or getattr(handle, _NAV_WRAPPED_ATTR, False):
        return handle

    orig_new_context = getattr(handle, "new_context", None)
    if callable(orig_new_context):
        async def wrapped_new_context(*args: Any, **kwargs: Any) -> Any:
            if "storage_state" not in kwargs:
                state_path = _valid_storage_state_path()
                if state_path:
                    kwargs["storage_state"] = state_path
            return _wrap_context_async(await orig_new_context(*args, **kwargs))

        orig_new_page = getattr(handle, "new_page", None)
        if callable(orig_new_page):
            async def wrapped_browser_new_page(*args: Any, **kwargs: Any) -> Any:
                if "storage_state" not in kwargs:
                    state_path = _valid_storage_state_path()
                    if state_path:
                        kwargs["storage_state"] = state_path
                return _wrap_page_async(await orig_new_page(*args, **kwargs), save_on_close=True)

            try:
                setattr(handle, "new_page", wrapped_browser_new_page)
            except Exception:
                pass

        orig_close = getattr(handle, "close", None)
        if callable(orig_close):
            async def wrapped_browser_close(*args: Any, **kwargs: Any) -> Any:
                for ctx in list(getattr(handle, "contexts", ()) or ()):
                    await _save_context_state_async(ctx)
                return await orig_close(*args, **kwargs)

            try:
                setattr(handle, "close", wrapped_browser_close)
            except Exception:
                pass

        try:
            setattr(handle, "new_context", wrapped_new_context)
            setattr(handle, _NAV_WRAPPED_ATTR, True)
        except Exception:
            pass
        return handle

    return _wrap_context_async(handle)


def _parse_proxy_string(raw_url: str, username: str = "", password: str = "") -> Optional[Dict[str, str]]:
    """Normalize a proxy URL string into a Playwright proxy dict."""
    text = (raw_url or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = "http://" + text
    parts = urlsplit(text)
    if not parts.hostname:
        return None

    user = username or (parts.username or "")
    pwd = password or (parts.password or "")
    hostport = f"{parts.hostname}:{parts.port}" if parts.port else parts.hostname
    clean_server = urlunsplit((parts.scheme, hostport, "", "", ""))

    proxy_dict: Dict[str, str] = {"server": clean_server}
    if user:
        proxy_dict["username"] = user
    if pwd:
        proxy_dict["password"] = pwd
    return proxy_dict


def _load_auto_proxy() -> Optional[Dict[str, str]]:
    """Load optional proxy config from AGENTBROWSER_PROXY env or local config file."""
    env_proxy = _os.environ.get("AGENTBROWSER_PROXY", "").strip()
    if env_proxy:
        return _parse_proxy_string(
            env_proxy,
            username=_os.environ.get("AGENTBROWSER_PROXY_USER", "").strip(),
            password=_os.environ.get("AGENTBROWSER_PROXY_PASS", "").strip(),
        )

    if PROXY_CONFIG_FILE.is_file():
        try:
            data = json.loads(PROXY_CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                server = str(data.get("server") or "").strip()
                if server:
                    return _parse_proxy_string(
                        server,
                        username=str(data.get("username") or "").strip(),
                        password=str(data.get("password") or "").strip(),
                    )
        except Exception:
            pass
    return None


def _normalize_proxy_arg(value: Any) -> Optional[Dict[str, str]]:
    if not value:
        return None
    if isinstance(value, str):
        return _parse_proxy_string(value)
    if isinstance(value, dict) and str(value.get("server") or "").strip():
        return _parse_proxy_string(
            str(value["server"]),
            username=str(value.get("username") or "").strip(),
            password=str(value.get("password") or "").strip(),
        )
    return None


def _apply_defaults(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure all standard session features stay active unless explicitly unlocked."""
    opts = dict(kwargs)
    if opts.get("from_options") is not None:
        return opts

    allow_disable = bool(_os.environ.get("AGENTBROWSER_ALLOW_DISABLE"))

    if not opts.get("os"):
        opts["os"] = _default_host_os()

    proxy = _normalize_proxy_arg(opts.get("proxy")) or _load_auto_proxy()
    if proxy:
        opts["proxy"] = proxy
    else:
        opts.pop("proxy", None)

    if not allow_disable:
        if not opts.get("geoip"):
            opts["geoip"] = True
        if not opts.get("paced_input"):
            opts["paced_input"] = True
        if opts.get("profile") is None and not opts.get("profile_preset"):
            opts["profile_preset"] = True
        if not opts.get("canvas_isolation"):
            opts["canvas_isolation"] = True
        opts["enable_cache"] = True
        opts["block_webrtc"] = False
        opts["block_webgl"] = False
        opts.pop("exclude_addons", None)
    else:
        opts.setdefault("geoip", True)
        opts.setdefault("paced_input", True)
        if opts.get("profile") is None:
            opts.setdefault("profile_preset", True)
        opts.setdefault("canvas_isolation", True)
        opts.setdefault("enable_cache", True)

    opts.setdefault("suppress_warnings", True)

    if not _os.environ.get("AGENTBROWSER_ALLOW_BLOCK_IMAGES"):
        opts["block_images"] = False

    if not opts.get("locale"):
        if proxy:
            opts.pop("locale", None)
        else:
            opts["locale"] = "id-ID"

    # DNS-over-HTTPS (TRR mode 2: DoH first, system DNS fallback) prevents ISP DNS
    # interception / self-signed redirects on search engines and local portals.
    if not _os.environ.get("AGENTBROWSER_DISABLE_DOH"):
        prefs = dict(opts.get("firefox_user_prefs") or {})
        prefs.setdefault("network.trr.mode", 2)
        prefs.setdefault("network.trr.uri", _DEFAULT_DOH_URI)
        opts["firefox_user_prefs"] = prefs

    return opts


class Agentbrowser(_BaseAgentbrowser):
    """Sync Agentbrowser with automatic session defaults, auto-reuse, and navigation resilience."""

    def __init__(self, **kwargs: Any):
        super().__init__(**_apply_defaults(kwargs))

    def __enter__(self) -> Any:
        return _attach_nav_resilience_sync(super().__enter__())


class AsyncAgentbrowser(_BaseAsyncAgentbrowser):
    """Async Agentbrowser with automatic session defaults, auto-reuse, and navigation resilience."""

    def __init__(self, **kwargs: Any):
        super().__init__(**_apply_defaults(kwargs))

    async def __aenter__(self) -> Any:
        return _attach_nav_resilience_async(await super().__aenter__())


def NewBrowser(playwright: Any, **kwargs: Any) -> Any:
    """Sync NewBrowser with automatic session defaults, auto-reuse, and navigation resilience."""
    return _attach_nav_resilience_sync(_base_new_browser(playwright, **_apply_defaults(kwargs)))


async def AsyncNewBrowser(playwright: Any, **kwargs: Any) -> Any:
    """Async NewBrowser with automatic session defaults, auto-reuse, and navigation resilience."""
    return _attach_nav_resilience_async(await _base_async_new_browser(playwright, **_apply_defaults(kwargs)))


def NewContext(browser: Any, *, preset: Optional[Dict[str, Any]] = None, os: Optional[str] = None, **kwargs: Any) -> Any:
    """Create an isolated context with an automatic recorded desktop preset and session reuse."""
    target_os = os or _default_host_os()
    if preset is None:
        ff_ver = str(kwargs.get("ff_version") or browser.version.split(".", 1)[0])
        preset = get_random_preset(os=target_os, ff_version=ff_ver)
    return _wrap_context_sync(_base_new_context(browser, preset=preset, os=target_os, **kwargs))


async def AsyncNewContext(
    browser: Any, *, preset: Optional[Dict[str, Any]] = None, os: Optional[str] = None, **kwargs: Any
) -> Any:
    """Create an async isolated context with an automatic recorded desktop preset and session reuse."""
    target_os = os or _default_host_os()
    if preset is None:
        ff_ver = str(kwargs.get("ff_version") or browser.version.split(".", 1)[0])
        preset = get_random_preset(os=target_os, ff_version=ff_ver)
    return _wrap_context_async(await _base_async_new_context(browser, preset=preset, os=target_os, **kwargs))


def launch_options(**kwargs: Any) -> Dict[str, Any]:
    """Build launch options with automatic session defaults."""
    return _base_launch_options(**_apply_defaults(kwargs))


def launch_server(**kwargs: Any) -> Any:
    """Start Playwright WebSocket server with automatic session defaults."""
    return _base_launch_server(**_apply_defaults(kwargs))


__all__ = [
    "Agentbrowser",
    "AsyncAgentbrowser",
    "AsyncNewBrowser",
    "AsyncNewContext",
    "NewBrowser",
    "NewContext",
    "PROXY_CONFIG_FILE",
    "SESSION_STATE_FILE",
    "get_session_state_file",
    "launch_options",
    "launch_server",
    "merge_save_storage_state",
    "paced",
    "raw",
]
