class SamplerError(ValueError):
    """Error raised while loading or querying the profile model."""


class InvalidConstraints(SamplerError):
    """Raised when a profile constraint is not possible in the model."""


class RestrictiveConstraints(InvalidConstraints):
    """Raised when combined profile constraints leave no valid configurations."""


class InvalidNode(SamplerError):
    """Raised when a model node name does not exist."""


class NodePathError(InvalidNode):
    """Raised when a nested key path does not exist."""


class CannotTraceLargeConfigSpace(ValueError):
    """Raised when a node's configuration space is too large to trace directly."""
