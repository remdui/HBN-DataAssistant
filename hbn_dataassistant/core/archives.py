"""Read file names and sizes from archives without extracting them."""

import tarfile
import zipfile

from .files import safe_relative


def archive_members(path, cancelled=lambda: False):
    """Yield safe regular-file paths and sizes from zip or tar headers."""
    if path.name.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                if cancelled():
                    raise InterruptedError("Archive scan cancelled")
                symlink = (member.external_attr >> 16) & 0o170000 == 0o120000
                if not member.is_dir() and not symlink:
                    safe_relative(member.filename)
                    yield member.filename, member.file_size
    else:
        with tarfile.open(path, "r|*") as archive:
            for member in archive:
                if cancelled():
                    raise InterruptedError("Archive scan cancelled")
                if member.isfile():
                    name = member.name
                    while name.startswith("./"):
                        name = name[2:]
                    safe_relative(name)
                    yield name, member.size
