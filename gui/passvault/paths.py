from .errors import InvalidPath


def validate_entry_path(path: str) -> str:
    """Return the normalised store-relative path (no leading/trailing '/', no '.gpg')."""
    if not isinstance(path, str) or "\x00" in path or "\\" in path:
        raise InvalidPath(path)
    p = path.strip("/")
    if p.endswith(".gpg"):
        p = p[: -len(".gpg")]
    if not p:
        raise InvalidPath(path)
    for seg in p.split("/"):
        if not seg or seg.startswith("."):
            raise InvalidPath(path)
    return p
