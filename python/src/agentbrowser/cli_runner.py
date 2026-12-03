"""Read-only CLI runner for opening web pages with automatic session management."""

import argparse
import re
import sys
import time
from pathlib import Path
from typing import Any, List, Optional, Tuple
from urllib.parse import urlsplit

from .runtime_defaults import Agentbrowser

_LOADING_MARKERS = (
    "just a moment",
    "tunggu sebentar",
    "loading http",
    "checking your connection",
    "checking if the site connection is secure",
    "verifying you are human",
    "enable javascript and cookies to continue",
    "attention required",
    "ddos-guard",
)

_BLOCKED_MARKERS = (
    "verify you are human",
    "prove your humanity",
    "humans only",
    "blocked by network security",
    "tarik penggeser",
    "slide to complete",
    "unusual traffic",
    "sorry, you have been blocked",
    "you have been blocked",
    "automated traffic",
    "permintaan diblokir",
    "web page blocked",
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

_REDDIT_SUB_SEARCH_RE = re.compile(r"^(/r/[^/]+)/search/?", re.IGNORECASE)


def _is_login_url(url: str) -> bool:
    u = (url or "").lower()
    return any(m in u for m in _LOGIN_URL_MARKERS)


def _detect_page_state(title: str, body_sample: str, requested_url: str = "", final_url: str = "") -> str:
    combined = f"{title}\n{body_sample[:1500]}".lower()
    if any(m in combined for m in _LOADING_MARKERS):
        return "loading"
    if any(m in combined for m in _BLOCKED_MARKERS):
        return "blocked"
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
    page: Any, requested_url: str, selector: Optional[str], max_wait_s: float = 15.0
) -> Tuple[str, str, str]:
    """Wait passively for initial page transition / SPA hydration to settle."""
    title, text = _read_page_text(page, selector)
    state = _detect_page_state(title, text, requested_url=requested_url, final_url=page.url)
    saw_loading = state == "loading"
    deadline = time.monotonic() + max_wait_s

    while (state == "loading" or (not text.strip() and not title.strip())) and time.monotonic() < deadline:
        try:
            page.wait_for_timeout(2000)
        except Exception:
            time.sleep(1.5)
        title, text = _read_page_text(page, selector)
        state = _detect_page_state(title, text, requested_url=requested_url, final_url=page.url)
        if state == "ok" and (text.strip() or title.strip()):
            break

    # Give client-side frameworks (Next.js / React) a brief moment to hydrate after redirect.
    if saw_loading and state == "ok":
        try:
            page.wait_for_timeout(2500)
            title, text = _read_page_text(page, selector)
            state = _detect_page_state(title, text, requested_url=requested_url, final_url=page.url)
        except Exception:
            pass

    return title, text, state


def _warmup_url_for(url: str) -> Optional[str]:
    """Return parent page URL when a search endpoint needs a landing-page session cookie first."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.endswith("reddit.com") and "/search" in parts.path.lower():
        m = _REDDIT_SUB_SEARCH_RE.match(parts.path)
        if m:
            return f"{parts.scheme}://{parts.netloc}{m.group(1)}/"
        return f"{parts.scheme}://{parts.netloc}/"
    return None


def _open_and_extract(
    context: Any,
    url: str,
    *,
    block_media: bool,
    wait: float,
    scroll: int,
    selector: Optional[str],
    screenshot: Optional[str],
    max_chars: int,
    links: bool,
    max_links: int,
    timeout: int,
    wait_verify_s: float,
) -> Tuple[str, str, str, str, List[Tuple[str, str]]]:
    def _new_tab() -> Any:
        tab = context.new_page()
        if block_media:
            tab.route(
                "**/*",
                lambda route: route.abort()
                if route.request.resource_type == "media"
                else route.continue_(),
            )
        return tab

    page = _new_tab()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout)
        if wait > 0:
            page.wait_for_timeout(int(wait * 1000))

        title, text, state = _wait_for_ready(page, url, selector, max_wait_s=15.0)

        # If a search URL requires a landing-page session cookie in this context,
        # visit its parent page once in the same context and re-open the target URL.
        if state == "blocked":
            warm_url = _warmup_url_for(url)
            if warm_url:
                try:
                    warm_page = _new_tab()
                    try:
                        warm_page.goto(warm_url, wait_until="domcontentloaded", timeout=timeout)
                        warm_page.wait_for_timeout(4500)
                    finally:
                        warm_page.close()
                    page.close()
                    page = _new_tab()
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout)
                    if wait > 0:
                        page.wait_for_timeout(int(wait * 1000))
                    title, text, state = _wait_for_ready(page, url, selector, max_wait_s=12.0)
                except Exception:
                    pass

        # In headed mode with --wait-verify, pause so the user can complete login
        # or manual verification directly in the browser window.
        if state in ("loading", "blocked", "login_required") and wait_verify_s > 0:
            alasan = "halaman login" if state == "login_required" else "verifikasi manual"
            print(
                f"[VERIFIKASI] Halaman menampilkan {alasan} ({page.url}). "
                f"Menunggu hingga {int(wait_verify_s)} detik agar pengguna menyelesaikannya di jendela browser...",
                file=sys.stderr,
                flush=True,
            )
            deadline = time.monotonic() + wait_verify_s
            while time.monotonic() < deadline:
                page.wait_for_timeout(2000)
                title, text = _read_page_text(page, selector)
                state = _detect_page_state(title, text, requested_url=url, final_url=page.url)
                if state == "ok" and text.strip():
                    break

        for _ in range(max(0, scroll)):
            page.mouse.wheel(0, 1200)
            page.wait_for_timeout(900)

        if scroll > 0:
            title, text = _read_page_text(page, selector)
            state = _detect_page_state(title, text, requested_url=url, final_url=page.url)

        if screenshot:
            page.screenshot(path=screenshot, full_page=False)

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
    finally:
        try:
            page.close()
        except Exception:
            pass


def run_cli(default_profile_dir: Optional[Path] = None, argv: Optional[List[str]] = None) -> int:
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
        help="Batasi muat media video/audio agar lebih ringan sambil menjaga tata letak situs tetap terbaca",
    )
    parser.add_argument("--locale", default=None, help="Locale browser opsional")
    parser.add_argument(
        "--profile-dir",
        default=None,
        help="Folder profil persisten opsional untuk menyimpan sesi login manual pengguna",
    )
    parser.add_argument(
        "--wait-verify",
        type=float,
        default=0.0,
        help="Batas waktu tunggu (detik) jika pengguna menyelesaikan login/verifikasi manual di mode --headed",
    )
    parser.add_argument("--executable-path", default=None, help="Path binary browser lokal opsional")
    parser.add_argument("--max-chars", type=int, default=6000, help="Batas karakter teks yang dicetak (default: 6000)")
    parser.add_argument("--timeout", type=int, default=35000, help="Timeout navigasi dalam ms (default: 35000)")
    args = parser.parse_args(argv)

    launch_kwargs: dict[str, Any] = {
        "headless": not args.headed,
    }
    if args.locale:
        launch_kwargs["locale"] = args.locale
    if args.executable_path:
        launch_kwargs["executable_path"] = args.executable_path

    profile_base = default_profile_dir or (Path.cwd() / ".browser_profile")
    use_persistent = bool(args.profile_dir) or (args.headed and args.wait_verify > 0)
    if use_persistent:
        pdir = Path(args.profile_dir) if args.profile_dir else profile_base
        pdir.mkdir(parents=True, exist_ok=True)
        launch_kwargs["persistent_context"] = True
        launch_kwargs["user_data_dir"] = str(pdir)

    wait_verify_s = args.wait_verify if args.headed else 0.0

    with Agentbrowser(**launch_kwargs) as handle:
        context = handle if use_persistent else handle.new_context()
        try:
            for idx, url in enumerate(args.urls):
                if idx > 0:
                    print("\n" + "=" * 60)
                shot = args.screenshot if len(args.urls) == 1 else None
                try:
                    title, final_url, state, text, found_links = _open_and_extract(
                        context,
                        url,
                        block_media=args.block_images,
                        wait=args.wait,
                        scroll=args.scroll,
                        selector=args.selector,
                        screenshot=shot,
                        max_chars=args.max_chars,
                        links=args.links,
                        max_links=args.max_links,
                        timeout=args.timeout,
                        wait_verify_s=wait_verify_s,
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
            if not use_persistent:
                try:
                    context.close()
                except Exception:
                    pass

    return 0
