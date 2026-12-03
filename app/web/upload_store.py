"""Keeps uploaded files in memory between the preview and the confirmation (never on disk)."""

import secrets
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

UPLOAD_LIFETIME = timedelta(minutes=30)
MAX_PENDING_UPLOADS = 10


@dataclass(frozen=True)
class PendingUpload:
    """An uploaded file waiting for confirmation."""

    filename: str
    content: bytes
    uploaded_at: datetime


class PendingUploadStore:
    """Thread safe, size limited, in-memory store keyed by a random token."""

    def __init__(self) -> None:
        self._uploads: dict[str, PendingUpload] = {}
        self._lock = threading.Lock()

    def add(self, filename: str, content: bytes) -> str:
        """Store the file and return the token to retrieve it with."""
        token = secrets.token_urlsafe(16)
        with self._lock:
            self._remove_expired()
            self._uploads[token] = PendingUpload(filename, content, datetime.now(UTC))
            while len(self._uploads) > MAX_PENDING_UPLOADS:
                oldest = min(self._uploads, key=lambda key: self._uploads[key].uploaded_at)
                del self._uploads[oldest]
        return token

    def take(self, token: str) -> PendingUpload | None:
        """Remove and return the file, or None if it is unknown or expired."""
        with self._lock:
            self._remove_expired()
            return self._uploads.pop(token, None)

    def _remove_expired(self) -> None:
        """Forget uploads older than the lifetime."""
        cutoff = datetime.now(UTC) - UPLOAD_LIFETIME
        expired = [key for key, upload in self._uploads.items() if upload.uploaded_at < cutoff]
        for key in expired:
            del self._uploads[key]
