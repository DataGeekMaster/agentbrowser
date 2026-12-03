"""
Browser environment profile sampler for consistent web search rendering.
"""

from . import utils
from .generator import Generator, generate, generate_target
from .trace import TraceResult, trace
from .utils import NETWORK as __network__
from .utils import query

__all__ = (
    'Generator',
    'TraceResult',
    'generate',
    'generate_target',
    'query',
    'trace',
    'utils',
    '__network__',
)
