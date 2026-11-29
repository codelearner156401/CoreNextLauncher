"""Off-thread Microsoft account refresh.

The Mojang refresh is up to six HTTPS round trips with 30 s timeouts, so it can
never run on the GUI thread.  These helpers keep that work out of the window:
``refresh_off_thread`` returns a ``(kind, payload)`` tuple instead of raising,
which lets the caller decide what to log and what to show, while
``with_token_refresh`` provides the same short-circuit as its inner callable.
"""

from __future__ import annotations

from typing import Any

from ..auth import AuthError, AuthNetworkError, refresh_account

KIND_OK = "ok"
KIND_NETWORK = "network"
KIND_AUTH = "auth"
KIND_ERROR = "error"


def refresh_off_thread(account: Any) -> tuple[str, Any]:
    """Refresh *account*, returning ``(kind, payload)`` and never raising.

    ``kind`` is one of :data:`KIND_OK`, :data:`KIND_NETWORK`, :data:`KIND_AUTH`
    or :data:`KIND_ERROR`; ``payload`` is the refreshed account for ``ok`` and a
    string message otherwise.
    """
    try:
        return KIND_OK, refresh_account(account)
    except AuthNetworkError as exc:
        return KIND_NETWORK, str(exc)
    except AuthError as exc:
        return KIND_AUTH, str(exc)
    except Exception as exc:  # noqa: BLE001 - reported through the log page
        return KIND_ERROR, str(exc)
