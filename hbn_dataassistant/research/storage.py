"""Estimate disk space on the volume that will actually receive a file."""

from pathlib import Path
import shutil


def volume_directory(path):
    """Find an existing directory on the destination's filesystem."""
    directory = Path(path).expanduser().resolve()
    while not directory.is_dir():
        directory = directory.parent
    return directory


def available_bytes(path):
    """Return free bytes reported by the destination filesystem."""
    return shutil.disk_usage(volume_directory(path)).free


def require_space(path, required):
    """Stop a known-size write before it exceeds the destination's free space."""
    if not required:
        return
    free = available_bytes(path)
    if required > free:
        raise OSError(
            f"Disk space needed: {format_bytes(required)}. "
            f"Available at {volume_directory(path)}: {format_bytes(free)}."
        )


def format_bytes(size):
    """Format byte counts accurately across small tables and large imaging files."""
    for unit, divisor in (("TiB", 1024**4), ("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024)):
        if size >= divisor:
            return f"{size / divisor:,.2f} {unit}"
    return f"{size:,} bytes"


def download_space(plan, destination, *, reusable=()):
    """Estimate transfers and additional space for the files still to be written."""
    reused = set(reusable)
    remaining = [file for file in plan.files if file.path not in reused]
    return {
        "known_source_bytes": sum(file.size or 0 for file in plan.files),
        "unknown_source_files": sum(file.size is None for file in plan.files),
        "known_download_bytes": sum(file.size or 0 for file in remaining),
        "unknown_download_files": sum(file.size is None for file in remaining),
        "reusable_files": len(reused),
        "available_bytes": available_bytes(destination),
    }
