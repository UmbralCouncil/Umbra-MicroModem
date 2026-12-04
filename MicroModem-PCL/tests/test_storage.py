from pathlib import Path
import tempfile
import unittest

from pcl.policy import AccessDenied, Permission
from pcl.storage import PersistentDeviceRegistry
import test_policy


class PersistentPolicyTests(test_policy.PolicyTests):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "devices.sqlite3"
        self.registry = PersistentDeviceRegistry(self.path)
        self.addCleanup(self.registry.close)
        self.device, self.token = self.registry.pair("Laptop")

    def test_restart_preserves_grants_and_hides_credentials(self):
        self.registry.configure(self.device, enabled=True,
                                permissions={Permission.CALL})
        other = PersistentDeviceRegistry(self.path)
        self.addCleanup(other.close)
        self.assertEqual(other.authorize(self.token, Permission.CALL), self.device)
        listing = other.list_devices()
        self.assertEqual(listing[0]["permissions"], ["call"])
        self.assertNotIn(self.token, str(listing))
        self.assertNotIn(self.token.encode(), self.path.read_bytes())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_revocation_is_visible_to_another_connection(self):
        other = PersistentDeviceRegistry(self.path)
        self.addCleanup(other.close)
        self.registry.configure(self.device, enabled=True,
                                permissions={Permission.CALL})
        other.authorize(self.token, Permission.CALL)
        self.registry.revoke(self.device)
        with self.assertRaises(AccessDenied):
            other.authorize(self.token, Permission.CALL)

    def test_invalid_configuration_keeps_previous_grants(self):
        self.registry.configure(self.device, enabled=True,
                                permissions={Permission.CALL})
        with self.assertRaises(ValueError):
            self.registry.configure(self.device, enabled=True,
                                    permissions={"unknown"})
        self.registry.authorize(self.token, Permission.CALL)
