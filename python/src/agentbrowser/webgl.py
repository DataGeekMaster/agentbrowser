"""WebGL hardware profiles sampled from bundled Firefox device records.

Everything exposed by WebGL -- vendor, renderer, context attributes,
extensions, parameters and shader precisions for WebGL1 and WebGL2 -- comes
from one recorded hardware device so WebGL1 and WebGL2 capabilities stay aligned.

Each selection accepts a ``random.Random`` instance in a deterministic order
(GPU -> WebGL1 -> WebGL2).
"""

from functools import lru_cache
from random import Random
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

import orjson

from .coherence import gpu_fits_cpu, gpu_fits_machine, gpu_fits_os
from .browser_profiles import _PROFILE_OS, gpu_screen_is_plausible, is_software_renderer
from .profile_model import load_profile_model

# Draft/mobile WebGL extensions that standard desktop Firefox releases omit.
_NEVER_EXPOSED_EXTENSIONS = frozenset(
    {
        'WEBGL_multi_draw',
        'WEBGL_clip_cull_distance',
        'EXT_texture_norm16',
        'WEBGL_compressed_texture_etc1',
    }
)

# OVR_multiview2 is exposed on Windows ANGLE D3D11 WebGL2 contexts, while Linux
# exposure depends on the host GL driver.
_HOST_DEPENDENT_EXTENSIONS = frozenset({'OVR_multiview2'})

# Backend extensions enabled unconditionally on Windows D3D11 ANGLE in current Firefox.
_BACKEND_EXTENSIONS = {'win': ('EXT_depth_clamp',)}

# Firefox 158 (bug 1854003) exposes EXT_polygon_offset_clamp wherever the GL
# backend clamps polygon offsets: ANGLE's D3D11 backend from feature level 10_0,
# which WebGL2 needs, and Linux desktop GL drivers (ARB_polygon_offset_clamp,
# core in GL 4.6), whose recordings have EXT_depth_clamp. macOS release builds
# run WebGL on CGL's GL 4.1, which lacks it.
_POLYGON_OFFSET_CLAMP = 'EXT_polygon_offset_clamp'

# Firefox 159 (bug 1735401) exposes EXT_texture_norm16 on WebGL2 wherever the
# GL has 16-bit normalized textures, core in desktop GL 3.1: every WebGL2
# context on macOS (CGL's GL 4.1) and x86_64 Linux (desktop GL). On Windows,
# ANGLE derives it from 16-bit normalized format support (Caps.cpp
# DetermineTextureNorm16Support), which D3D11 feature level 10_0, the minimum
# for WebGL2, requires: stock 159.0 on a GeForce GTX 980 (ANGLE D3D11) lists it
# on WebGL2 and not WebGL1.
_TEXTURE_NORM16 = 'EXT_texture_norm16'
_TEXTURE_NORM16_OSES = ('mac', 'lin', 'win')

# Firefox 159 adds EXT_clip_control (core in GL 4.5) and
# EXT_texture_mirror_clamp_to_edge (core in GL 4.4) to WebGL1 and WebGL2. ANGLE's
# D3D11 backend sets clipControlEXT from feature level 10_0, which WebGL2 needs,
# and textureMirrorClampToEdgeEXT on every device (renderer11_utils.cpp). Linux
# desktop GL drivers, whose recordings have EXT_depth_clamp, expose both. CGL's
# GL 4.1 on macOS has neither.
_CLIP_CONTROL = 'EXT_clip_control'
_TEXTURE_MIRROR_CLAMP_TO_EDGE = 'EXT_texture_mirror_clamp_to_edge'

# Firefox 159 caps this at 64 KiB (WebGL2ContextState.cpp, kMaxUniformBlockSize);
# historical driver recordings could exceed this cap.
_MAX_UNIFORM_BLOCK_SIZE = '35376'
_MAX_UNIFORM_BLOCK_SIZE_CAP = 64 * 1024

# Baseline renderer string emitted when privacy.resistFingerprinting overrides WebGL.
_RFP_RENDERER = 'Mozilla'


def _filtered_extensions(target_os: str) -> FrozenSet[str]:
    if target_os == 'win':
        return _NEVER_EXPOSED_EXTENSIONS
    return _NEVER_EXPOSED_EXTENSIONS | _HOST_DEPENDENT_EXTENSIONS


@lru_cache(maxsize=None)
def _lookup_index(node: str) -> Dict[str, str]:
    """Lookup index for every value of `node`, keyed by its compact JSON."""
    return load_profile_model().utils._lookup_possibilities(node, casefold=False)


def _pin(node: str, value: Any) -> Tuple[str, str]:
    """Evidence fixing `node` to exactly `value` via its lookup index."""
    return node, _lookup_index(node)[orjson.dumps(value).decode()]


@lru_cache(maxsize=None)
def _trace(target: str, target_os: str, pinned: Tuple[Tuple[str, str], ...] = ()) -> Tuple[Any, ...]:
    """Distribution of `target` for Firefox on `target_os` in model order."""
    return tuple(
        load_profile_model().trace(
            target=target,
            browser='Firefox',
            os=_PROFILE_OS[target_os],
            __evidence__={node: {index} for node, index in pinned},
        )
    )


def _choose(rng: Random, results: Tuple[Any, ...]) -> Any:
    return rng.choices(results, weights=[result.probability for result in results])[0].value


def firefox_gpus(target_os: str) -> FrozenSet[Tuple[str, str]]:
    """Every recorded (vendor, renderer) pair for Firefox on this OS."""
    return frozenset(
        (result.value['vendor'], result.value['renderer'])
        for result in _trace('gpu', target_os.lower())
    )


def _backend_extensions(target_os: str, webgl: Dict[str, Any], webgl2: Any) -> Tuple[str, ...]:
    """The extensions the shipped Firefox adds on this device's backend."""
    extensions = _BACKEND_EXTENSIONS.get(target_os, ())
    desktop_gl = target_os == 'lin' and 'EXT_depth_clamp' in webgl['supportedExtensions']
    if (target_os == 'win' and webgl2) or desktop_gl:
        extensions += (_POLYGON_OFFSET_CLAMP, _CLIP_CONTROL)
    if target_os == 'win' or desktop_gl:
        extensions += (_TEXTURE_MIRROR_CLAMP_TO_EDGE,)
    return extensions


def _context_config(
    prefix: str, webgl: Dict[str, Any], target_os: str, backend: Tuple[str, ...]
) -> Dict[str, Any]:
    blocked = _filtered_extensions(target_os)
    extensions = [extension for extension in webgl['supportedExtensions'] if extension not in blocked]
    for extension in backend:
        if extension not in extensions:
            # Firefox lists them in WebGLExtensionID order: alphabetical, ignoring case.
            at = next((i for i, other in enumerate(extensions) if other.casefold() > extension.casefold()), None)
            extensions.insert(len(extensions) if at is None else at, extension)
    return {
        f'{prefix}:supportedExtensions': extensions,
        f'{prefix}:parameters': {pname: param['value'] for pname, param in webgl['params'].items()},
        f'{prefix}:shaderPrecisionFormats': {
            f"{entry['shaderType']},{entry['precisionType']}": entry['shaderPrecisionFormat']
            for entry in webgl['shaderPrecisionFormats']
        },
    }


def to_config(webgl: Dict[str, Any], webgl2: Any, target_os: str) -> Dict[str, Any]:
    """Convert sampled `webgl` and `webgl2` records into Agentbrowser config keys.

    `webgl2` is `[]` for devices without WebGL2 support.
    """
    backend = _backend_extensions(target_os, webgl, webgl2)
    config = {
        'webGl:vendor': webgl['vendor'],
        'webGl:renderer': webgl['renderer'],
        **_context_config('webGl', webgl, target_os, backend),
        'webGl2Enabled': bool(webgl2),
    }
    if webgl2:
        if target_os in _TEXTURE_NORM16_OSES:
            backend += (_TEXTURE_NORM16,)
        config.update(_context_config('webGl2', webgl2, target_os, backend))
        # Firefox 156+ shares GL limits between WebGL1 and WebGL2 contexts.
        webgl1_parameters = config['webGl:parameters']
        for key, value in config['webGl2:parameters'].items():
            if key in webgl1_parameters and not isinstance(value, str):
                webgl1_parameters[key] = value
        parameters = config['webGl2:parameters']
        if _MAX_UNIFORM_BLOCK_SIZE in parameters:
            parameters[_MAX_UNIFORM_BLOCK_SIZE] = min(parameters[_MAX_UNIFORM_BLOCK_SIZE], _MAX_UNIFORM_BLOCK_SIZE_CAP)
    return orjson.loads(orjson.dumps(config))


def recorded_devices(target_os: str, vendor: str, renderer: str) -> List[Dict[str, Any]]:
    """Every recorded WebGL device behind this GPU on `target_os`."""
    gpu_pin = _pin('gpu', {'vendor': vendor, 'renderer': renderer})
    return [
        to_config(webgl.value, webgl2.value, target_os)
        for webgl in _trace('webgl', target_os, (gpu_pin,))
        for webgl2 in _trace('webgl2', target_os, (gpu_pin, _pin('webgl', webgl.value)))
    ]


def _webgl_config(target_os: str, gpu: Dict[str, str], rng: Random) -> Dict[str, Any]:
    gpu_pin = _pin('gpu', gpu)
    webgl = _choose(rng, _trace('webgl', target_os, (gpu_pin,)))
    webgl2 = _choose(rng, _trace('webgl2', target_os, (gpu_pin, _pin('webgl', webgl))))
    return to_config(webgl, webgl2, target_os)


def webgl_for_gpu(target_os: str, vendor: str, renderer: str, seed: Optional[int] = None) -> Dict[str, Any]:
    """Return the WebGL config for this GPU on Firefox for `target_os`.

    Raises ValueError if no recorded WebGL parameters exist for the pair on that OS.
    """
    if (vendor, renderer) not in firefox_gpus(target_os):
        raise ValueError(
            f'No recorded WebGL data for vendor {vendor!r} and renderer {renderer!r} '
            f'from Firefox on {_PROFILE_OS[target_os]}. Possible pairs: '
            f'{sorted(firefox_gpus(target_os))}'
        )
    return _webgl_config(target_os, {'vendor': vendor, 'renderer': renderer}, Random(seed))


def _cpu_pair(cpu: Optional[Dict[str, str]]) -> Tuple[Optional[str], Optional[str]]:
    cpu = cpu or {}
    return cpu.get('cpu:arch'), cpu.get('cpu:manufacturer')


def sample_webgl_for_screen(
    target_os: str,
    width: Optional[int] = None,
    height: Optional[int] = None,
    seed: Optional[int] = None,
    cores: Optional[int] = None,
    cpu: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Sample a GPU and its WebGL config compatible with `target_os`, screen, and CPU."""
    def fits(result: Any, software: bool) -> bool:
        renderer = result.value['renderer']
        return (
            is_software_renderer(renderer) == software
            and renderer != _RFP_RENDERER
            and gpu_fits_os(renderer, target_os)
            and gpu_fits_machine(renderer, target_os, cores, width, height)
            and gpu_screen_is_plausible(renderer, width, height)
            and gpu_fits_cpu(renderer, target_os, *_cpu_pair(cpu))
        )

    candidates = tuple(result for result in _trace('gpu', target_os) if fits(result, False))
    if not candidates and cpu and not any(
        not is_software_renderer(r.value['renderer'])
        and gpu_fits_cpu(r.value['renderer'], target_os, *_cpu_pair(cpu))
        for r in _trace('gpu', target_os)
    ):
        candidates = tuple(result for result in _trace('gpu', target_os) if fits(result, True))
    if not candidates:
        if cpu and not any(
            gpu_fits_cpu(r.value['renderer'], target_os, *_cpu_pair(cpu)) for r in _trace('gpu', target_os)
        ):
            raise ValueError(
                f"No GPU has recorded data from Firefox on {target_os} for a "
                f"{' '.join(v for v in _cpu_pair(cpu)[::-1] if v)} CPU"
            )
        raise ValueError(f'No recorded {target_os} GPU fits a {width}x{height} screen')
    rng = Random(seed)
    return _webgl_config(target_os, _choose(rng, candidates), rng)
