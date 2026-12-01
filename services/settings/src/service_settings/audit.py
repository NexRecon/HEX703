"""The audit log (#193): who did which sensitive action on the settings page, with what result.

One JSON object per line in <state>/audit.jsonl (600), only ever appended to and synced to disk;
the same line goes to the container log as AUDIT. JSON escapes line breaks and control characters,
so a form value cannot forge a line. Lines hold names, ids and search terms, never a password,
token or LeakRadar answer.
"""

import json
import logging
import os
import threading
import uuid
from datetime import UTC, datetime

FILE = "audit.jsonl"
MAX_TEXT = 300  # characters kept of any one value

log = logging.getLogger("service_settings")


class AuditError(Exception):
    """The line could not be written; the caller must not go on with a sensitive action."""


class Audit:
    def __init__(self, state_dir: str | None):
        self.path = os.path.join(state_dir, FILE) if state_dir else None  # None: container log only
        self.lock = threading.Lock()
        if not self.path:
            log.warning("SETTINGS_STATE_DIR or Setup is off: audit lines go to this log only")

    def write(self, user: dict, action: str, result: str, target: str = "", detail: str = "",
              rid: str = "") -> str:  # fmt: skip
        """Append one line; -> its id, which a later line about the same action repeats."""
        rid = rid or uuid.uuid4().hex
        row = {"at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "id": rid,
               "user_id": user.get("id"), "user": user.get("name"), "action": action,
               "target": target, "result": result, "detail": detail}  # fmt: skip
        line = json.dumps({k: v[:MAX_TEXT] if isinstance(v, str) else v for k, v in row.items()})
        if self.path:
            try:
                with self.lock:
                    self._append(line.encode("ascii") + b"\n")
            except OSError as e:
                log.error("audit log not written (%s): %s", type(e).__name__, line)
                raise AuditError(type(e).__name__) from None
        log.warning("AUDIT %s", line)
        return rid

    def _append(self, data: bytes) -> None:
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            size = os.fstat(fd).st_size
            if size and os.pread(fd, 1, size - 1) != b"\n":  # a line torn by a crash or a full disk
                data = b"\n" + data
            if os.write(fd, data) != len(data):
                raise OSError("short write")
            os.fsync(fd)
        finally:
            os.close(fd)
