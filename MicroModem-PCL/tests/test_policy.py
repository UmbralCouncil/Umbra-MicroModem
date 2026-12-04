import unittest

from pcl.policy import AccessDenied, DeviceRegistry, Permission


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.registry = DeviceRegistry()
        self.device, self.token = self.registry.pair("Laptop")

    def test_pairing_defaults_to_denied(self):
        for permission in Permission:
            with self.assertRaises(AccessDenied):
                self.registry.authorize(self.token, permission)

    def test_permissions_are_independent(self):
        self.registry.configure(self.device, enabled=True,
                                permissions={Permission.CALL})
        self.assertEqual(self.registry.authorize(self.token, Permission.CALL),
                         self.device)
        with self.assertRaises(AccessDenied):
            self.registry.authorize(self.token, Permission.SEND_MESSAGES)

    def test_toggle_applies_to_existing_credentials(self):
        self.registry.configure(self.device, enabled=True,
                                permissions={Permission.CALL})
        self.registry.authorize(self.token, Permission.CALL)
        self.registry.configure(self.device, enabled=False,
                                permissions={Permission.CALL})
        with self.assertRaises(AccessDenied):
            self.registry.authorize(self.token, Permission.CALL)

    def test_revocation_and_forged_credentials(self):
        self.registry.configure(self.device, enabled=True,
                                permissions=set(Permission))
        for token in (self.device, "forged", "", None):
            with self.assertRaises(AccessDenied):
                self.registry.authorize(token, Permission.CALL)
        self.registry.revoke(self.device)
        with self.assertRaises(AccessDenied):
            self.registry.authorize(self.token, Permission.CALL)

    def test_one_device_cannot_inherit_another_devices_grants(self):
        _, other_token = self.registry.pair("Other")
        self.registry.configure(self.device, enabled=True,
                                permissions=set(Permission))
        with self.assertRaises(AccessDenied):
            self.registry.authorize(other_token, Permission.CALL)

    def test_unknown_permissions_fail_closed(self):
        with self.assertRaises(AccessDenied):
            self.registry.authorize(self.token, "admin")


if __name__ == "__main__":
    unittest.main()
