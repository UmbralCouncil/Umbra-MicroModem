import argparse
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('backend', Path(__file__).with_name('backend.py'))
backend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backend)

class InstallerTests(unittest.TestCase):
    def test_symlinked_umbra_upgrade_and_rollback(self):
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as name:
                root = Path(name)
                etc = root / 'etc/nixos'
                etc.mkdir(parents=True)
                real = root / 'var/lib/umbra/snapshot'
                real.mkdir(parents=True)
                (etc / 'umbra').symlink_to(real, target_is_directory=True)
                original = '{ nixosConfigurations.umbra-migration = x { modules = [ ./micromodem/packaging/privileged/nixos.nix ]; }; }'
                (real / 'flake.nix').write_text(original)
                source = root / 'release'
                for sub in ('packaging', 'gateway', 'desktop', 'icons'):
                    (source / sub).mkdir(parents=True)
                    (source / sub / 'payload').write_text('trusted')
                def mapped(value):
                    value = str(value)
                    return Path(str(root) + value) if value.startswith('/etc/nixos') else Path(value)
                def run(*args):
                    if fail:
                        raise RuntimeError('simulated rebuild failure')
                args = argparse.Namespace(user='example', flake='/etc/nixos/umbra#umbra-migration')
                with patch.object(backend, 'Path', side_effect=mapped), patch.object(backend, 'SOURCE', source), patch.object(backend.os, 'chown'), patch.object(backend, 'run', side_effect=run):
                    if fail:
                        with self.assertRaises(RuntimeError):
                            backend.install_nixos(args)
                        self.assertEqual((real / 'flake.nix').read_text(), original)
                        self.assertFalse((real / 'micromodem.nix').exists())
                    else:
                        backend.install_nixos(args)
                        self.assertIn('./micromodem.nix', (real / 'flake.nix').read_text())
                        fragment = (real / 'micromodem.nix').read_text()
                        self.assertIn('imports = [ ./micromodem-release-', fragment)
                        self.assertNotIn(str(real), fragment)

    def test_payload_symlinks_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            source = Path(name) / 'src'
            source.mkdir()
            (source / 'escape').symlink_to('/etc/passwd')
            with self.assertRaises(ValueError):
                backend.copy_tree(source, Path(name) / 'dst')

if __name__ == '__main__':
    unittest.main()

class LiveActivationTests(unittest.TestCase):
    def test_only_helper_changes_allowed(self):
        import types
        plan = 'the following units would be restarted: micromodem.service\n'
        with patch.object(backend, 'stream_command', return_value=types.SimpleNamespace(stdout=plan)):
            backend.verify_live_activation('test#host')

    def test_network_restarts_and_unknown_plans_refused(self):
        import types
        for plan in ('the following units would be restarted: docker.service\n',
                     'the following units would be reloaded: NetworkManager.service\n', 'unrecognized output'):
            with self.subTest(plan=plan), patch.object(backend, 'stream_command', return_value=types.SimpleNamespace(stdout=plan)), self.assertRaises(ValueError):
                backend.verify_live_activation('test#host')

class UpdatePreservationTests(unittest.TestCase):
    def test_existing_authorization_and_service_policy_survive_update(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            etc = root / 'etc/nixos'
            target = etc / 'host'
            target.mkdir(parents=True)
            (target / 'flake.nix').write_text('{ nixosConfigurations.test = x { modules = [ ./micromodem.nix ]; }; }')
            custom = '{ ... }: { imports = [ ./micromodem-release-123/packaging/privileged/nixos.nix ]; services.micromodem = { enable = true; installDesktop = true; users = [ "alice" "bob" ]; routedServices = [ "example.service" ]; }; }'
            (target / 'micromodem.nix').write_text(custom)
            source = root / 'release'
            for sub in ('packaging', 'gateway', 'desktop', 'icons'):
                (source / sub).mkdir(parents=True)
            def mapped(value):
                value = str(value)
                return Path(str(root) + value) if value.startswith('/etc/nixos') else Path(value)
            args = argparse.Namespace(user='other-user', flake='/etc/nixos/host#test')
            with patch.object(backend, 'Path', side_effect=mapped), patch.object(backend, 'SOURCE', source), patch.object(backend.os, 'chown'), patch.object(backend, 'run'):
                backend.install_nixos(args)
            updated = (target / 'micromodem.nix').read_text()
            self.assertIn('users = [ "alice" "bob" ]', updated)
            self.assertIn('routedServices = [ "example.service" ]', updated)
            self.assertNotIn('other-user', updated)
            self.assertNotIn('micromodem-release-123/', updated)

class InstallerLockTests(unittest.TestCase):
    def test_cli_and_gui_backend_cannot_update_concurrently(self):
        with tempfile.TemporaryDirectory() as name:
            lock = Path(name)/'installer.lock'
            with backend.installation_lock(lock):
                with self.assertRaisesRegex(ValueError,'already running'):
                    with backend.installation_lock(lock):
                        self.fail('Second installer acquired lock')
            with backend.installation_lock(lock):
                pass

    def test_live_upgrade_refuses_truncated_plan(self):
        import types
        result=types.SimpleNamespace(stdout='the following units would be restarted: micromodem.service',output_truncated=True)
        with patch.object(backend,'stream_command',return_value=result), self.assertRaisesRegex(ValueError,'inspection limit'):
            backend.verify_live_activation('test#host')
