"""Platform abstraction for the Python launcher layer.

The C++ core exposes the same capability names from its ``capabilities``
command.  Windows-only services never import/use Win32 APIs on other systems.
"""

from .capabilities import (
    FEATURE_LABELS,
    PlatformCapabilities,
    UnsupportedPlatformError,
    capabilities_for,
    current,
    unsupported_message,
)

__all__ = [
    "FEATURE_LABELS",
    "PlatformCapabilities",
    "UnsupportedPlatformError",
    "capabilities_for",
    "current",
    "unsupported_message",
]
