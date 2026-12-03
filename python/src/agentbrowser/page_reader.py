"""Read-only CLI page reader for local research sessions."""

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any, List, Optional, Tuple
from urllib.parse import urlsplit

from .runtime_defaults import Agentbrowser

_LOADING_MARKERS = (
    "just a moment",
    "tunggu sebentar",
    "checking your connection",
    "checking if the site connection is secure",
    "verifying you are human",
    "enable javascript and cookies to continue",
    "attention required",
    "ddos-guard",
    "humans only",
)

_BLOCK_MARKERS = (
    "verify you are human",
    "prove your humanity",
    "tarik penggeser",
    "slide to complete",
    "unusual traffic",
    "sorry, you have been blocked",
    "you have been blocked",
    "blocked by network security",
    "automated traffic",
    "permintaan diblokir",
    "web page blocked",
    "captcha",
    "cloudflare ray id",
)

_LOGIN_URL_MARKERS = (
    "/login",
    "/signin",
    "/sign-in",
    "/accounts/login",
    "/i/flow/login",
    "/i/jf/onboarding",
    "redirect_after_login=",
    "/authwall",
)

_SESSION_WARMUP_MARKERS = (
    "blocked by network security",
)

_IG_NON_PROFILE_SEGMENTS = {
    "explore",
    "p",
    "reel",
    "reels",
    "accounts",
    "stories",
    "direct",
    "about",
    "legal",
    "developer",
    "tv",
}


class _ProfileLock:
    """Non-blocking OS file lock so concurrent runs never crash on Firefox profile lock."""

    def __init__(self, profile_dir: Path):
        self.lock_path = profile_dir / ".ab_session.lock"
        self._fh: Any = None
        self.acquired = False

    def try_acquire(self) -> bool:
        try:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(self.lock_path, "a+b")
            fh.seek(0)
            if fh.tell() == 0:
                fh.write(b"1")
                fh.flush()
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._fh = fh
            self.acquired = True
            return True
        except Exception:
            try:
                fh.close()  # type: ignore[name-defined]
            except Exception:
                pass
            self._fh = None
            self.acquired = False
            return False

    def release(self) -> None:
        if not self._fh:
            return
        try:
            self._fh.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            self._fh.close()
        except Exception:
            pass
        self._fh = None
        self.acquired = False


def _is_login_url(url: str) -> bool:
    u = (url or "").lower()
    return any(m in u for m in _LOGIN_URL_MARKERS)


def _is_instagram_profile_url(url: str) -> bool:
    parts = urlsplit(url or "")
    host = (parts.netloc or "").lower()
    if not (host == "instagram.com" or host.endswith(".instagram.com")):
        return False
    segs = [s for s in parts.path.split("/") if s]
    return len(segs) == 1 and segs[0].lower() not in _IG_NON_PROFILE_SEGMENTS


def _extract_instagram_profile_posts(page: Any, max_posts: int = 12) -> List[Tuple[str, str]]:
    """Extract recent /p/ and /reel/ post URLs and image alt descriptions from profile DOM."""
    try:
        items = page.evaluate(
            """(limit) => {
                const out = [];
                const seen = new Set();
                for (const a of document.querySelectorAll('a[href*="/p/"], a[href*="/reel/"]')) {
                    if (!a.href || seen.has(a.href)) continue;
                    seen.add(a.href);
                    const img = a.querySelector('img');
                    const alt = img ? (img.alt || '').trim().replace(/\\s+/g, ' ') : '';
                    out.push({href: a.href, alt});
                    if (out.length >= limit) break;
                }
                return out;
            }""",
            max_posts,
        )
        return [(str(it.get("alt") or ""), str(it.get("href") or "")) for it in (items or []) if it.get("href")]
    except Exception:
        return []


def _looks_unhydrated(body: str) -> bool:
    stripped = (body or "").strip()
    if not stripped:
        return True
    if len(stripped) < 220 and ("__next_s" in stripped or "__next_f" in stripped or "self.__next" in stripped):
        return True
    return False


def _detect_page_state(title: str, body_sample: str, requested_url: str = "", final_url: str = "") -> str:
    combined = f"{title}\n{body_sample[:1500]}".lower()
    if any(m in combined for m in _LOADING_MARKERS):
        return "loading"
    if any(m in combined for m in _BLOCK_MARKERS):
        return "challenge"
    if final_url and _is_login_url(final_url) and not _is_login_url(requested_url):
        return "login_required"
    return "ok"


def _read_page_text(page: Any, selector: Optional[str]) -> Tuple[str, str]:
    title = ""
    try:
        title = page.title() or ""
    except Exception:
        title = ""
    text = ""
    try:
        if selector:
            loc = page.locator(selector).first
            text = loc.inner_text(timeout=5000)
        else:
            text = page.inner_text("body", timeout=5000)
    except Exception:
        try:
            text = page.evaluate("() => (document.body && document.body.innerText) || ''") or ""
        except Exception:
            text = ""
    return title, text


def _wait_for_ready(
    page: Any, requested_url: str, selector: Optional[str], max_wait_s: float = 16.0
) -> Tuple[str, str, str]:
    """Passively wait for dynamic JS rendering / redirect completion."""
    title, text = _read_page_text(page, selector)
    state = _detect_page_state(title, text, requested_url=requested_url, final_url=page.url)
    deadline = time.monotonic() + max_wait_s

    while (state == "loading" or _looks_unhydrated(text)) and time.monotonic() < deadline:
        try:
            page.wait_for_timeout(1500)
        except Exception:
            time.sleep(1.5)
        title, text = _read_page_text(page, selector)
        state = _detect_page_state(title, text, requested_url=requested_url, final_url=page.url)
        if state == "ok" and not _looks_unhydrated(text):
            break
    return title, text, state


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


def _goto_with_retry(page: Any, url: str, timeout: int, retries: int = 1) -> None:
    last_exc: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            return
        except Exception as exc:
            last_exc = exc
            msg = str(exc)
            transient = any(
                k in msg for k in ("Timeout", "NS_ERROR_NET_TIMEOUT", "NS_ERROR_NET_RESET", "NS_BINDING_ABORTED")
            )
            if attempt < retries and transient:
                time.sleep(1.5)
                continue
            raise
    if last_exc:
        raise last_exc


def _open_and_extract(
    page: Any,
    url: str,
    *,
    wait: float,
    scroll: int,
    selector: Optional[str],
    screenshot: Optional[str],
    max_chars: int,
    links: bool,
    max_links: int,
    timeout: int,
    wait_challenge_s: float,
) -> Tuple[str, str, str, str, List[Tuple[str, str]]]:
    _goto_with_retry(page, url, timeout=timeout, retries=1)
    if wait > 0:
        page.wait_for_timeout(int(wait * 1000))

    title, text, state = _wait_for_ready(page, url, selector, max_wait_s=16.0)

    # Some search endpoints reject cold cookieless deep links until the parent section
    # establishes a normal browser session cookie. Warm up once and revisit.
    if state == "challenge" and any(m in text.lower() for m in _SESSION_WARMUP_MARKERS):
        warmup_url = _parent_warmup_url(url)
        if warmup_url and warmup_url.rstrip("/") != url.rstrip("/"):
            try:
                _goto_with_retry(page, warmup_url, timeout=timeout, retries=0)
                page.wait_for_timeout(3500)
                _goto_with_retry(page, url, timeout=timeout, retries=0)
                if wait > 0:
                    page.wait_for_timeout(int(wait * 1000))
                title, text, state = _wait_for_ready(page, url, selector, max_wait_s=12.0)
            except Exception:
                pass

    # If the page still requires manual user login or verification in --headed mode,
    # pause so the user (never AI) can complete it in the visible browser window.
    if state in ("loading", "challenge", "login_required") and wait_challenge_s > 0:
        alasan = "halaman login" if state == "login_required" else "verifikasi manual"
        print(
            f"[VERIFIKASI] Halaman menampilkan {alasan} ({page.url}). "
            f"Menunggu hingga {int(wait_challenge_s)} detik agar pengguna menyelesaikannya di jendela browser...",
            file=sys.stderr,
            flush=True,
        )
        deadline = time.monotonic() + wait_challenge_s
        while time.monotonic() < deadline:
            page.wait_for_timeout(2000)
            title, text = _read_page_text(page, selector)
            state = _detect_page_state(title, text, requested_url=url, final_url=page.url)
            if state == "ok" and not _looks_unhydrated(text):
                break

    for _ in range(max(0, scroll)):
        page.mouse.wheel(0, 1200)
        page.wait_for_timeout(900)

    if scroll > 0:
        title, text = _read_page_text(page, selector)
        state = _detect_page_state(title, text, requested_url=url, final_url=page.url)

    if screenshot:
        page.screenshot(path=screenshot, full_page=False)

    # On Instagram profile pages, innerText only shows bio; append DOM post links & alt dates
    # so callers immediately get recent post URLs without extra navigations.
    if state == "ok" and _is_instagram_profile_url(page.url):
        ig_posts = _extract_instagram_profile_posts(page, max_posts=12)
        if ig_posts:
            lines = ["", f"--- POSTINGAN PROFIL ({len(ig_posts)} tautan terbaru) ---"]
            for alt, href in ig_posts:
                desc = f"{alt[:140]} | " if alt else ""
                lines.append(f"- {desc}{href}")
            extra = "\n".join(lines)
            if len(text) + len(extra) > max_chars:
                head_budget = max(300, max_chars - len(extra) - 2)
                text = text[:head_budget].rstrip() + "\n" + extra
            else:
                text = text.rstrip() + "\n" + extra

    found_links: List[Tuple[str, str]] = []
    if links:
        try:
            items = page.eval_on_selector_all(
                "a[href]",
                "els => els.map(e => ({text: (e.innerText || '').trim().replace(/\\s+/g, ' '), href: e.href})).filter(x => x.href)",
            )
            seen = set()
            for it in items:
                href = it["href"]
                if href in seen:
                    continue
                seen.add(href)
                label = (it["text"] or "(tanpa teks)")[:80]
                found_links.append((label, href))
                if len(found_links) >= max_links:
                    break
        except Exception:
            pass

    return title, page.url, state, text[:max_chars], found_links


def main(default_profile_dir: Optional[Path] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        description="Buka satu atau beberapa URL secara read-only dengan browser riset lokal."
    )
    parser.add_argument("urls", nargs="+", help="Satu atau beberapa URL halaman yang ingin dibuka")
    parser.add_argument("--headed", action="store_true", help="Tampilkan jendela browser (default: headless)")
    parser.add_argument("--wait", type=float, default=3.0, help="Waktu tunggu setelah muat dalam detik (default: 3.0)")
    parser.add_argument("--scroll", type=int, default=0, help="Jumlah langkah scroll ke bawah untuk daftar dinamis")
    parser.add_argument("--selector", default=None, help="CSS selector opsional untuk mengambil teks bagian tertentu saja")
    parser.add_argument("--links", action="store_true", help="Cetak juga daftar tautan a[href] yang ditemukan")
    parser.add_argument("--max-links", type=int, default=50, help="Batas jumlah tautan jika --links aktif")
    parser.add_argument("--screenshot", default=None, help="Simpan screenshot halaman ke path file PNG")
    parser.add_argument(
        "--block-images",
        action="store_true",
        help="Batasi muat media video/audio agar lebih ringan sambil menjaga gambar halaman tetap terbaca",
    )
    parser.add_argument("--locale", default=None, help="Locale browser opsional")
    parser.add_argument(
        "--profile-dir",
        default=None,
        help="Folder profil persisten opsional (default: auto-reuse .browser_profile/)",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Jalankan sesi baru sementara tanpa memakai ulang profil/cookie tersimpan",
    )
    parser.add_argument(
        "--wait-verify",
        type=float,
        default=0.0,
        help="Batas waktu tunggu (detik) saat pengguna menyelesaikan login/verifikasi manual di mode --headed",
    )
    parser.add_argument("--executable-path", default=None, help="Path binary browser lokal opsional")
    parser.add_argument("--max-chars", type=int, default=6000, help="Batas karakter teks yang dicetak (default: 6000)")
    parser.add_argument("--timeout", type=int, default=35000, help="Timeout navigasi dalam ms (default: 35000)")
    args = parser.parse_args()

    launch_kwargs: dict[str, Any] = {
        "headless": not args.headed,
    }
    if args.locale:
        launch_kwargs["locale"] = args.locale
    if args.executable_path:
        launch_kwargs["executable_path"] = args.executable_path

    # Auto-reuse persistent profile by default (unless --fresh or AGENTBROWSER_NO_AUTO_REUSE).
    # If another process already holds the profile lock, fall back smoothly to a regular
    # browser context that automatically loads the shared session_state.json instead of crashing.
    auto_reuse = (not args.fresh) and (not bool(os.environ.get("AGENTBROWSER_NO_AUTO_REUSE")))
    want_persistent = bool(args.profile_dir) or (args.headed and args.wait_verify > 0) or auto_reuse

    profile_lock: Optional[_ProfileLock] = None
    use_persistent = False
    if want_persistent:
        pdir = Path(args.profile_dir) if args.profile_dir else (default_profile_dir or Path.cwd() / ".browser_profile")
        lock = _ProfileLock(pdir)
        if lock.try_acquire():
            profile_lock = lock
            use_persistent = True
            launch_kwargs["persistent_context"] = True
            launch_kwargs["user_data_dir"] = str(pdir)

    wait_challenge_s = args.wait_verify if args.headed else 0.0

    prev_no_reuse = os.environ.get("AGENTBROWSER_NO_AUTO_REUSE")
    if args.fresh:
        os.environ["AGENTBROWSER_NO_AUTO_REUSE"] = "1"

    try:
        with Agentbrowser(**launch_kwargs) as handle:
            context = handle if use_persistent else handle.new_context()
            try:
                for idx, url in enumerate(args.urls):
                    if idx > 0:
                        print("\n" + "=" * 60)
                    shot = args.screenshot if len(args.urls) == 1 else None
                    page = context.new_page()
                    try:
                        if args.block_images:
                            page.route(
                                "**/*",
                                lambda route: route.abort()
                                if route.request.resource_type == "media"
                                else route.continue_(),
                            )
                        title, final_url, state, text, found_links = _open_and_extract(
                            page,
                            url,
                            wait=args.wait,
                            scroll=args.scroll,
                            selector=args.selector,
                            screenshot=shot,
                            max_chars=args.max_chars,
                            links=args.links,
                            max_links=args.max_links,
                            timeout=args.timeout,
                            wait_challenge_s=wait_challenge_s,
                        )
                        print(f"TITLE: {title}")
                        print(f"URL: {final_url}")
                        print(f"STATUS: {state}")
                        print("---")
                        print(text)
                        if found_links:
                            print("\n--- LINKS ---")
                            for label, href in found_links:
                                print(f"- {label} | {href}")
                    except Exception as exc:
                        print(f"URL: {url}")
                        print("STATUS: error")
                        print(f"ERROR: {type(exc).__name__}: {exc}")
                    finally:
                        try:
                            page.close()
                        except Exception:
                            pass
            finally:
                if not use_persistent:
                    try:
                        context.close()
                    except Exception:
                        pass
    finally:
        if args.fresh:
            if prev_no_reuse is None:
                os.environ.pop("AGENTBROWSER_NO_AUTO_REUSE", None)
            else:
                os.environ["AGENTBROWSER_NO_AUTO_REUSE"] = prev_no_reuse
        if profile_lock is not None:
            profile_lock.release()

    return 0
