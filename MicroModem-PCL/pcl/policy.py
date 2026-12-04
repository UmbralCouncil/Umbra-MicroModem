"""Gateway-side authorization. Never trust client-supplied device IDs."""

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import hmac
import secrets


class Permission(str, Enum):
    CALL = "call"
    SEND_MESSAGES = "send_messages"
    RECEIVE_MESSAGES = "receive_messages"


@dataclass
class Device:
    name: str
    token_digest: bytes
    enabled: bool = False
    permissions: set[Permission] = field(default_factory=set)


class AccessDenied(Exception):
    pass


class DeviceRegistry:
    """In-memory prototype; only the local administrator may mutate this registry.

    Tokens are issued once. Pairing alone grants no access. Network transport,
    administrator authentication and durable storage are separate work items.
    """

    def __init__(self):
        self._devices: dict[str, Device] = {}

    def pair(self, name: str) -> tuple[str, str]:
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError("Device name must contain 1–100 characters")
        device_id = secrets.token_hex(16)
        token = secrets.token_urlsafe(32)
        self._devices[device_id] = Device(name.strip(), self._digest(token))
        return device_id, token

    @staticmethod
    def _digest(token: str) -> bytes:
        return hashlib.sha256(token.encode("utf-8")).digest()

    def configure(self, device_id: str, *, enabled: bool,
                  permissions: set[Permission]) -> None:
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        validated = {Permission(p) for p in permissions}
        device = self._devices[device_id]
        device.enabled = enabled
        device.permissions = validated

    def revoke(self, device_id: str) -> None:
        del self._devices[device_id]

    def authorize(self, token: str, permission: Permission) -> str:
        try:
            permission = Permission(permission)
        except ValueError:
            raise AccessDenied("Unknown permission") from None
        if not isinstance(token, str) or not 1 <= len(token) <= 256:
            raise AccessDenied("Invalid credentials")
        digest = self._digest(token)
        for device_id, device in self._devices.items():
            if hmac.compare_digest(digest, device.token_digest):
                if device.enabled and permission in device.permissions:
                    return device_id
                break
        raise AccessDenied("Device is unknown, disabled, or lacks permission")
