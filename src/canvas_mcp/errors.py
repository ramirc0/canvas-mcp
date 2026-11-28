"""Errors that name what went wrong, without ever carrying a credential."""


class CanvasError(Exception):
    """A Canvas read failed for a reason the message names.

    Examples
    --------
    >>> raise CanvasError("CANVAS_HOST is not set")
    Traceback (most recent call last):
    ...
    canvas_mcp.errors.CanvasError: CANVAS_HOST is not set
    """


class StaleSession(CanvasError):
    """Canvas rejected the credential, so the browser session has ended.

    Examples
    --------
    >>> issubclass(StaleSession, CanvasError)
    True
    """


class MissingCookie(CanvasError):
    """No Firefox profile holds a session cookie for the Canvas host.

    Examples
    --------
    >>> issubclass(MissingCookie, CanvasError)
    True
    """


class NotPermitted(CanvasError):
    """The session is valid but Canvas denies this student the resource.

    Examples
    --------
    >>> issubclass(NotPermitted, CanvasError)
    True
    """
