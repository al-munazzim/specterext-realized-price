"""Private account-scoped manual-rate storage; shared history remains separate."""
import hashlib
import os
import stat


def account_rate_db(data_folder, extension_id, user_id, create=False):
    if not isinstance(user_id, str) or not user_id or len(user_id) > 256:
        raise ValueError("invalid account identifier")
    # Opaque stable filename, never a path component supplied by the request.
    name = hashlib.sha256(user_id.encode("utf-8")).hexdigest() + ".sqlite3"
    directory = os.path.join(data_folder, "extensions", extension_id, "account-rates")
    if create:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    info = os.stat(directory, follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("private account directory required")
    db = os.path.join(directory, name)
    if create:
        fd = os.open(db, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        os.close(fd)
    info = os.stat(db, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("private account rate file required")
    return db
