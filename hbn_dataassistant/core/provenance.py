"""Stable serialization used in observation IDs, snapshots, and receipts."""

from datetime import datetime, timezone
import hashlib
import json


def canonical(value: object) -> str:
    """Serialize JSON deterministically while rejecting non-finite numbers."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def digest(value: object) -> str:
    """Use the canonical JSON representation as the input to SHA-256."""
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def now() -> str:
    """Return a UTC timestamp in the format used by stored provenance."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
