class InvalidPath(ValueError):
    """An entry path that is empty, escapes the store or touches a dotfile."""


class GpgError(RuntimeError):
    """pass/gpg/git exited with an error. Message is the first stderr line only."""


class NotFound(LookupError):
    """The entry does not exist."""


class SyncError(RuntimeError):
    """Git sync failed."""
