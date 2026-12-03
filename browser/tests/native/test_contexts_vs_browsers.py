"""What a context is, versus what a browser launch is.

Agentbrowser offers two ways to configure an environment profile, and conflating them is easy:

  a **browser** launch carries one environment profile for its whole process, resolved
  before launch and passed through AGENTBROWSER_CONFIG;

  a **context** carries the browser's environment profile *unless* one is applied to
  it -- `AsyncNewContext()`, or `generate_context_profile()` plus
  `new_context(**context_options)` and `add_init_script(init_script)`, which is
  what build-tester and tests/playwright/patches/helpers.py do.

Both halves are contracts worth pinning, and they pull in opposite directions:

  * a plain `new_context()` MUST inherit. Two tabs of the same session that
    disagreed would be inconsistent, not a feature.
  * a per-context profile MUST get its own values, and MUST NOT bleed into its siblings.
    That is what the per-context patches exist for, and it is the half that
    degrades silently: a value that is really process-global looks correct in
    any single-context test and only shows up when a second context opens. It
    has happened here -- commit d17c887, "fix screen size leak in contexts".

The first draft of this file asserted that two *plain* contexts get different
profiles. They do not, by design, and the test failed against a real binary
the first time it ran. Pinning the contract Agentbrowser actually offers, rather
than the one that sounded right, is the whole point.

These assert isolation and consistency, never specific values: presets are drawn
at random, so pinning a number would make the suite a liability.
"""

from __future__ import annotations

import asyncio
import json

import pytest

pytestmark = pytest.mark.asyncio

# Read-only probes. `page.evaluate` in Agentbrowser reads values; it does not run
# script in the page's world, which is the whole point of the fork.
PROBES = {
    "userAgent": "navigator.userAgent",
    "platform": "navigator.platform",
    "screenWidth": "screen.width",
    "screenHeight": "screen.height",
    "hardwareConcurrency": "navigator.hardwareConcurrency",
    "timezone": "Intl.DateTimeFormat().resolvedOptions().timeZone",
    "language": "navigator.language",
}


async def probe(page) -> dict:
    out = {}
    for name, expression in PROBES.items():
        try:
            out[name] = await page.evaluate(expression)
        except Exception as exc:  # noqa: BLE001
            out[name] = f"<error: {exc}>"
    return out


async def open_page(browser, context=None):
    """A context (inheriting, unless one is given) with one page on about:blank."""
    context = context or await browser.new_context()
    page = await context.new_page()
    await page.goto("about:blank")
    return context, page


# ---------------------------------------------------------------------------


async def test_plain_contexts_inherit_the_browser_profile(binary):
    """A context is not automatically a new profile.

    Without an explicit context profile a context belongs to the browser's profile,
    and two of them must agree.
    """
    from agentbrowser.async_api import AsyncAgentbrowser

    async with AsyncAgentbrowser(executable_path=str(binary), headless=True,
                             suppress_warnings=True) as browser:
        ctx_a, page_a = await open_page(browser)
        ctx_b, page_b = await open_page(browser)
        a, b = await probe(page_a), await probe(page_b)
        await ctx_a.close()
        await ctx_b.close()

    differing = {k: (a.get(k), b.get(k)) for k in PROBES if a.get(k) != b.get(k)}
    assert not differing, (
        "two plain contexts in one browser reported different profiles: "
        f"{differing}. A context inherits the browser's profile unless one is "
        "configured for it."
    )


async def test_configured_contexts_each_get_their_own_profile(binary):
    """The core promise of per-context configuration.

    If these come back identical, per-context storage has degraded to
    process-global -- which passes every single-context test there is.
    """
    from agentbrowser.async_api import AsyncAgentbrowser, AsyncNewContext

    # Contexts on another OS need cross-OS canvas isolation enabled.
    async with AsyncAgentbrowser(executable_path=str(binary), headless=True, canvas_isolation=True,
                             suppress_warnings=True) as browser:
        ctx_a = await AsyncNewContext(browser, os="macos")
        ctx_b = await AsyncNewContext(browser, os="linux")
        _, page_a = await open_page(browser, ctx_a)
        _, page_b = await open_page(browser, ctx_b)
        a, b = await probe(page_a), await probe(page_b)
        await ctx_a.close()
        await ctx_b.close()

    differing = [k for k in PROBES if a.get(k) != b.get(k)]
    assert differing, (
        "two configured contexts reported an identical profile on every probe.\n"
        f"  {a}\n"
        "Per-context storage has degraded to process-global (cf. commit d17c887)."
    )


async def test_a_configured_context_does_not_bleed_into_a_plain_one(binary):
    """The d17c887 shape: configuring one context must not move another.

    A per-context value implemented as a process-global would change the
    browser's profile for everyone the moment the first context set it.
    """
    from agentbrowser.async_api import AsyncAgentbrowser, AsyncNewContext

    # Contexts on another OS need cross-OS canvas isolation enabled.
    async with AsyncAgentbrowser(executable_path=str(binary), headless=True, canvas_isolation=True,
                             suppress_warnings=True) as browser:
        plain_ctx, plain_page = await open_page(browser)
        before = await probe(plain_page)

        configured = await AsyncNewContext(browser, os="macos")
        _, configured_page = await open_page(browser, configured)
        await probe(configured_page)

        after = await probe(plain_page)
        await configured.close()
        await plain_ctx.close()

    moved = {k: (before.get(k), after.get(k)) for k in PROBES if before.get(k) != after.get(k)}
    assert not moved, (
        f"opening a configured context changed an existing context's profile: {moved}. "
        "That is a per-context value implemented as a process-global."
    )


async def test_a_context_is_internally_coherent(binary):
    """A profile has to agree with itself.

    Cross-signal inconsistency -- a macOS platform with a Linux user agent -- indicates
    a misconfigured environment preset.
    """
    from agentbrowser.async_api import AsyncAgentbrowser

    async with AsyncAgentbrowser(executable_path=str(binary), headless=True, os="macos",
                             suppress_warnings=True) as browser:
        context, page = await open_page(browser)
        values = await probe(page)
        await context.close()

    ua = str(values.get("userAgent", ""))
    platform = str(values.get("platform", ""))
    assert "Firefox" in ua, f"user agent does not claim Firefox: {ua!r}"
    if platform.startswith("Mac"):
        assert "Macintosh" in ua, f"platform {platform!r} disagrees with user agent {ua!r}"
    assert int(values.get("screenWidth") or 0) > 1, values
    assert int(values.get("screenHeight") or 0) > 1, (
        f"screen height is {values.get('screenHeight')!r}. A 1x1 virtual display root "
        "must never clamp the generated screen -- see the `not virtual_display` guards "
        "in python/src/agentbrowser/utils.py."
    )


async def test_closing_one_context_does_not_disturb_another(binary):
    from agentbrowser.async_api import AsyncAgentbrowser

    async with AsyncAgentbrowser(executable_path=str(binary), headless=True,
                             suppress_warnings=True) as browser:
        ctx_a, page_a = await open_page(browser)
        ctx_b, page_b = await open_page(browser)
        before = await probe(page_b)
        await ctx_a.close()
        after = await probe(page_b)
        await ctx_b.close()

    assert before == after, (
        "closing one context changed another context's profile:\n"
        f"  before {before}\n  after  {after}"
    )


# The full environment snapshot, run by the page itself: Playwright's
# evaluate runs in Agentbrowser's isolated world, which may not read audio sample
# data, so the page writes its result into the DOM for the test to read.
FONT_CANDIDATES = [
    "Arial", "Arial Black", "Calibri", "Cambria", "Candara", "Consolas", "Constantia",
    "Corbel", "Courier New", "Ebrima", "Franklin Gothic Medium", "Gabriola", "Gadugi",
    "Georgia", "Impact", "Ink Free", "Javanese Text", "Leelawadee UI", "Lucida Console",
    "Lucida Sans Unicode", "Malgun Gothic", "Marlett", "Microsoft Himalaya",
    "Microsoft JhengHei", "Microsoft New Tai Lue", "Microsoft PhagsPa", "Microsoft Sans Serif",
    "Microsoft Tai Le", "Microsoft YaHei", "Microsoft Yi Baiti", "MingLiU-ExtB",
    "Mongolian Baiti", "MS Gothic", "MV Boli", "Myanmar Text", "Nirmala UI",
    "Palatino Linotype", "Segoe Print", "Segoe Script", "Segoe UI", "Segoe UI Emoji",
    "SimSun", "Sitka Small", "Sylfaen", "Symbol", "Tahoma", "Times New Roman",
    "Trebuchet MS", "Verdana", "Webdings", "Wingdings", "Yu Gothic", "Aptos", "Bahnschrift",
    "HoloLens MDL2 Assets", "Cascadia Code", "Cascadia Mono", "Segoe Fluent Icons",
    "American Typewriter", "Andale Mono", "Apple Chancery", "Apple Color Emoji",
    "Apple SD Gothic Neo", "Avenir", "Avenir Next", "Baskerville", "Big Caslon",
    "Chalkboard", "Chalkboard SE", "Charter", "Cochin", "Copperplate", "Didot",
    "Futura", "Geneva", "Gill Sans", "Helvetica", "Helvetica Neue", "Herculanum",
    "Hoefler Text", "Lucida Grande", "Marker Felt", "Menlo", "Monaco", "Noteworthy",
    "Optima", "Papyrus", "PingFang SC", "Rockwell", "SF Pro", "Skia", "Snell Roundhand",
    "Zapfino", "Arial Hebrew", "Hiragino Sans", "Kohinoor Devanagari", "Thonburi",
    "DejaVu Sans", "DejaVu Serif", "DejaVu Sans Mono", "Liberation Sans",
    "Liberation Serif", "Liberation Mono", "Noto Sans", "Noto Serif", "Noto Color Emoji",
    "Noto Sans CJK SC", "Ubuntu", "Ubuntu Mono", "Cantarell", "FreeSans", "FreeSerif",
    "Nimbus Sans", "Nimbus Roman", "C059", "P052", "URW Bookman", "Droid Sans Fallback",
]

PROFILE_PAGE = """<!doctype html><html><body><script>
(async () => {
 try {
  const within = (p, ms) => Promise.race([p, new Promise(r => setTimeout(() => r(null), ms))]);
  const fp = {};
  const n = navigator;
  Object.assign(fp, {
    userAgent: n.userAgent, platform: n.platform, oscpu: n.oscpu,
    hardwareConcurrency: n.hardwareConcurrency, languages: n.languages.join(","),
    maxTouchPoints: n.maxTouchPoints,
    screen: [screen.width, screen.height, screen.availWidth, screen.availHeight,
             screen.colorDepth].join("x"),
    outer: [outerWidth, outerHeight].join("x"),
    devicePixelRatio: devicePixelRatio,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  });
  const gl = document.createElement("canvas").getContext("webgl");
  if (gl) {
    const dbg = gl.getExtension("WEBGL_debug_renderer_info");
    fp.webglVendor = dbg && gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL);
    fp.webglRenderer = dbg && gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL);
    fp.webglLimits = [gl.MAX_TEXTURE_SIZE, gl.MAX_VERTEX_UNIFORM_VECTORS,
                      gl.MAX_FRAGMENT_UNIFORM_VECTORS, gl.MAX_VARYING_VECTORS,
                      gl.MAX_RENDERBUFFER_SIZE].map(p => gl.getParameter(p)).join(",");
    fp.webglExtensions = (gl.getSupportedExtensions() || []).join(",");
  }
  // Width against each generic fallback matches installed font families
  // reliably. document.fonts.check() only knows web fonts and answers
  // true for any system font name, so it cannot tell.
  const measure = document.createElement("canvas").getContext("2d");
  const text = "mmmmmmmmmmlliWW@#&0123456789";
  const width = family => { measure.font = `72px ${family}`; return measure.measureText(text).width; };
  const bases = ["monospace", "sans-serif", "serif"];
  const baseWidths = bases.map(width);
  fp.fonts = FONTS.filter(f => bases.some((base, i) => width(`"${f}", ${base}`) !== baseWidths[i])).join(",");
  let voices = speechSynthesis.getVoices();
  if (!voices.length) {
    await within(new Promise(r => speechSynthesis.addEventListener("voiceschanged", r, {once: true})), 3000);
    voices = speechSynthesis.getVoices();
  }
  fp.voices = voices.map(v => v.name).join(",");
  const devices = await within(n.mediaDevices.enumerateDevices(), 3000);
  fp.mediaDevices = devices ? ["audioinput", "videoinput", "audiooutput"]
      .map(k => devices.filter(d => d.kind === k).length).join(",") : "timeout";
  const ctx = new OfflineAudioContext(1, 5000, 44100);
  const osc = ctx.createOscillator();
  osc.type = "triangle";
  osc.frequency.value = 10000;
  const comp = ctx.createDynamicsCompressor();
  osc.connect(comp);
  comp.connect(ctx.destination);
  osc.start(0);
  const data = (await ctx.startRendering()).getChannelData(0);
  let sum = 0;
  for (let i = 4500; i < 5000; i++) sum += Math.abs(data[i]);
  fp.audio = sum;
  document.documentElement.dataset.profile = JSON.stringify(fp);
 } catch (e) {
  document.documentElement.dataset.profile = JSON.stringify({error: String(e)});
 }
})();
</script></body></html>"""


async def full_profile(page) -> dict:
    """Everything the browser profile page reports, computed in the page.

    Served from an https URL Playwright fulfils locally: mediaDevices and other
    APIs exist only in a secure context, which about:blank content is not.
    """
    html = PROFILE_PAGE.replace("FONTS", json.dumps(FONT_CANDIDATES))
    await page.route("https://profile.agentbrowser.test/",
                     lambda route: route.fulfill(content_type="text/html", body=html))
    await page.goto("https://profile.agentbrowser.test/")
    for _ in range(60):
        result = await page.evaluate("document.documentElement.dataset.profile || null")
        if result:
            profile = json.loads(result)
            assert "error" not in profile, profile["error"]
            return profile
        await asyncio.sleep(0.5)
    raise AssertionError("the profile page produced no result in 30s")


async def test_two_browsers_get_different_profiles(binary):
    """Two launches sample distinct profiles by default.

    Measured on the complete profile surface. The coarse values alone
    can legitimately match -- two Macs share a UA, a 2560x1440 screen and
    8 cores, and CI pins timezone and language -- so a check on those alone
    failed whenever two draws landed on a common preset. Fonts, voices and
    the GPU together differ across runs. The audio hash is the same on both: it is the
    host CPU's, as in stock Firefox.
    """
    from agentbrowser.async_api import AsyncAgentbrowser

    async def one() -> dict:
        async with AsyncAgentbrowser(executable_path=str(binary), headless=True,
                                 suppress_warnings=True) as browser:
            context, page = await open_page(browser)
            profile = await full_profile(page)
            await context.close()
            return profile

    a, b = await asyncio.gather(one(), one())
    differing = sorted(k for k in a if a.get(k) != b.get(k))
    assert differing, f"two separate browser launches produced an identical profile: {a}"


async def test_a_context_survives_its_sibling_browser(binary):
    """Two browsers are two processes; one closing must not affect the other."""
    from agentbrowser.async_api import AsyncAgentbrowser

    async with AsyncAgentbrowser(executable_path=str(binary), headless=True,
                             suppress_warnings=True) as keeper:
        ctx_keep, page_keep = await open_page(keeper)
        before = await probe(page_keep)

        async with AsyncAgentbrowser(executable_path=str(binary), headless=True,
                                 suppress_warnings=True) as transient:
            ctx_t, page_t = await open_page(transient)
            await probe(page_t)
            await ctx_t.close()

        after = await probe(page_keep)
        await ctx_keep.close()

    assert before == after, "closing a second browser perturbed the first one's profile"


async def test_pages_in_one_context_share_its_profile(binary):
    """A context is the isolation boundary; a page is not.

    Two pages in one context must agree on their active environment configuration.
    """
    from agentbrowser.async_api import AsyncAgentbrowser

    async with AsyncAgentbrowser(executable_path=str(binary), headless=True,
                             suppress_warnings=True) as browser:
        context = await browser.new_context()
        page_one = await context.new_page()
        await page_one.goto("about:blank")
        page_two = await context.new_page()
        await page_two.goto("about:blank")
        one, two = await probe(page_one), await probe(page_two)
        await context.close()

    assert one == two, (
        "two pages in the SAME context reported different profiles:\n"
        f"  page 1 {one}\n  page 2 {two}"
    )
