"""Durable gateway allowlist; this API is for the local administrator only."""

import json
import os
from pathlib import Path
import sqlite3

from pcl.policy import AccessDenied, DeviceRegistry, Permission


class PersistentDeviceRegistry:
    """SQLite-backed device settings. Store in a private gateway state directory.

    Each authorization reads current settings, so another gateway process's
    revocations are visible. Session teardown must additionally be implemented
    by the eventual transport layer.
    """

    def __init__(self, path: str | Path):
        path = Path(path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Create with restrictive permissions before SQLite opens the file.
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        self._db = sqlite3.connect(path)
        self._db.execute("PRAGMA busy_timeout = 5000")
        with self._db:
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS devices (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    token_digest BLOB NOT NULL UNIQUE,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                    permissions TEXT NOT NULL
                )
            """)

    def close(self) -> None:
        self._db.close()

    def pair(self, name: str) -> tuple[str, str]:
        # Reuse the same credential generation and name validation as the core.
        temporary = DeviceRegistry()
        device_id, token = temporary.pair(name)
        with self._db:
            self._db.execute(
                "INSERT INTO devices VALUES (?, ?, ?, 0, '[]')",
                (device_id, name.strip(), DeviceRegistry._digest(token)),
            )
        return device_id, token

    def configure(self, device_id: str, *, enabled: bool,
                  permissions: set[Permission]) -> None:
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        grants = sorted({Permission(p).value for p in permissions})
        with self._db:
            cursor = self._db.execute(
                "UPDATE devices SET enabled = ?, permissions = ? WHERE id = ?",
                (int(enabled), json.dumps(grants), device_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(device_id)

    def revoke(self, device_id: str) -> None:
        with self._db:
            cursor = self._db.execute("DELETE FROM devices WHERE id = ?", (device_id,))
            if cursor.rowcount != 1:
                raise KeyError(device_id)

    def list_devices(self) -> list[dict]:
        return [
            {"id": device_id, "name": name, "enabled": bool(enabled),
             "permissions": json.loads(permissions)}
            for device_id, name, enabled, permissions in self._db.execute(
                "SELECT id, name, enabled, permissions FROM devices ORDER BY name, id"
            )
        ]

    def authorize(self, token: str, permission: Permission) -> str:
        try:
            permission = Permission(permission)
        except ValueError:
            raise AccessDenied("Unknown permission") from None
        if not isinstance(token, str) or not 1 <= len(token) <= 256:
            raise AccessDenied("Invalid credentials")
        row = self._db.execute(
            "SELECT id, enabled, permissions FROM devices WHERE token_digest = ?",
            (DeviceRegistry._digest(token),),
        ).fetchone()
        if row:
            device_id, enabled, permissions = row
            if enabled and permission.value in json.loads(permissions):
                return device_id
        raise AccessDenied("Device is unknown, disabled, or lacks permission")
