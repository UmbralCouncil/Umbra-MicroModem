import argparse
import importlib.util
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('backend', Path(__file__).with_name('backend.py'))
backend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backend)

class InstallerTests(unittest.TestCase):
    def test_wrapper_install_upgrade_and_rollback(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            base = root / 'outside etc # configs'
            base.mkdir()
            original = b'{ outputs = { self }: { nixosConfigurations."work.station" = {}; }; }'
            (base / 'flake.nix').write_bytes(original)
            (base / 'flake.lock').write_bytes(b'original lock')
            linked = root / 'linked configuration'
            linked.symlink_to(base, target_is_directory=True)
            source = root / 'release'
            for sub in ('packaging', 'gateway', 'desktop', 'icons'):
                (source / sub).mkdir(parents=True)
                (source / sub / 'payload').write_text('trusted')
            wrappers = root / 'wrapper-state'
            args = argparse.Namespace(user='example', flake=f'{linked / "flake.nix"}#work.station', live=False)
            with patch.object(backend, 'NIXOS_WRAPPERS', wrappers), patch.object(backend, 'SOURCE', source), \
                 patch.object(backend, 'gateway_running', return_value=False), \
                 patch.object(backend.os, 'chown'), patch.object(backend, 'run') as run, \
                 patch.object(backend, 'nix_eval_json', side_effect=[('["work.station"]', False), ('true', False)] * 2 +
                              [('["work.station"]', False), ('true', True),
                               ('["work.station"]', False), ('false', True)]):
                backend.install_nixos(args)
                wrapper, = wrappers.iterdir()
                config = wrapper / 'flake.nix'
                previous = config.read_bytes()
                snapshot, = wrapper.glob('micromodem-release-*')
                command = run.call_args.args
                self.assertEqual(command[:2], ('nixos-rebuild', 'switch'))
                self.assertIn('path:' + str(wrapper) + '#micromodem', command)
                self.assertIn('--no-write-lock-file', command)
                self.assertIn(b'original.extendModules', previous)
                self.assertIn(b'work.station', previous)
                self.assertIn(b'outside%20etc%20%23%20configs', previous)

                run.side_effect = RuntimeError('simulated rebuild failure')
                with self.assertRaises(RuntimeError):
                    backend.install_nixos(args)
                self.assertEqual(config.read_bytes(), previous)
                self.assertEqual(list(wrapper.glob('micromodem-release-*')), [snapshot])

                run.side_effect = None
                backend.install_nixos(args)
                replacement, = wrapper.glob('micromodem-release-*')
                self.assertNotEqual(replacement, snapshot)
                self.assertIn('--impure', run.call_args.args)
                self.assertIn('--no-write-lock-file --impure', config.read_text())
                backend.configure_nixos(args, removing=True)
                self.assertIn('--impure', run.call_args.args)
                self.assertIn('lib.mkForce false', config.read_text())
                self.assertEqual(list(wrapper.glob('micromodem-release-*')), [])

            self.assertEqual((base / 'flake.nix').read_bytes(), original)
            self.assertEqual((base / 'flake.lock').read_bytes(), b'original lock')
            self.assertEqual(list(base.glob('*.backup-*')), [])
            self.assertFalse((base / 'micromodem.nix').exists())

    def test_impure_retry_is_limited_to_legacy_import(self):
        target = Path('/example/base')
        command = ['nix', 'eval', 'example']
        success = subprocess.CompletedProcess(command, 0, 'true', '')
        for path, retry in ((target / 'micromodem-release-123/packaging/privileged/nixos.nix', True),
                            (target / 'other.nix', False)):
            error = f"error: access to absolute path '{path}' is forbidden in pure evaluation mode"
            failure = subprocess.CompletedProcess(command, 1, '', error)
            with self.subTest(path=path), patch.object(backend.subprocess, 'run', side_effect=[failure, success]) as run:
                if retry:
                    self.assertEqual(backend.nix_eval_json(command, legacy_root=target), ('true', True))
                    self.assertEqual(run.call_args.args[0], [*command, '--impure'])
                else:
                    with self.assertRaises(subprocess.CalledProcessError):
                        backend.nix_eval_json(command, legacy_root=target)
                    run.assert_called_once()

    def test_host_selection_uses_evaluated_names(self):
        setup = backend.nixos_setup
        hosts = setup.host_names('["work.station", "other"]')
        self.assertEqual(setup.select_host(hosts, 'work.station'), 'work.station')
        self.assertEqual(setup.select_host(['only'], ''), 'only')
        with patch.object(socket, 'gethostname', return_value='work.station'):
            self.assertEqual(setup.select_host(hosts, ''), 'work.station')
        with patch.object(socket, 'gethostname', return_value='unknown'), self.assertRaisesRegex(ValueError, 'work.station, other'):
            setup.select_host(hosts, '')
        with self.assertRaisesRegex(ValueError, 'work.station, other'):
            setup.select_host(hosts, 'missing')

    @unittest.skipUnless(shutil.which('nix-instantiate'), 'Nix parser required')
    def test_generated_wrappers_parse(self):
        setup = backend.nixos_setup
        target = Path('/example/config # one')
        with tempfile.TemporaryDirectory() as name:
            flake = Path(name) / 'flake.nix'
            for settings in ({}, {'snapshot': 'release', 'user': 'example',
                                  'rebuild_ref': 'path:/example/wrapper#micromodem'}):
                with self.subTest(install=bool(settings)):
                    flake.write_text(setup.wrapper_text(target, 'work.station', **settings))
                    result = subprocess.run(['nix-instantiate', '--parse', str(flake)],
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_payload_symlinks_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            source = Path(name) / 'src'
            source.mkdir()
            (source / 'escape').symlink_to('/etc/passwd')
            with self.assertRaises(ValueError):
                backend.copy_tree(source, Path(name) / 'dst')

class LiveUpgradeTests(unittest.TestCase):
    def test_running_gateway_uses_live_upgrade(self):
        for live, running in ((True, [False, False]), (False, [True]), (False, [False, True])):
            with self.subTest(live=live, running=running), tempfile.TemporaryDirectory() as name:
                root = Path(name)
                target = root / 'base'
                target.mkdir()
                (target / 'flake.nix').write_text('{}')
                args = argparse.Namespace(user='example', flake=str(target), live=live)
                with patch.object(backend, 'NIXOS_WRAPPERS', root / 'wrappers'), \
                     patch.object(backend, 'copy_tree'), patch.object(backend, 'capture_legacy'), \
                     patch.object(backend, 'install_live_nixos') as live_install, \
                     patch.object(backend, 'gateway_running', side_effect=running), \
                     patch.object(backend, 'nix_eval_json', side_effect=[('["host"]', False), ('true', False)]):
                    backend.install_nixos(args)
                live_install.assert_called_once()

    def test_umbra_desktop_refresh_does_not_allow_restarting_system_bus(self):
        plan = (
            'would stop the following units: polkit.service, systemd-tmpfiles-resetup.service\n'
            'would activate the configuration...\n'
            'would reload the following units: dbus-broker.service\n'
            'would start the following units: polkit.service, systemd-tmpfiles-resetup.service\n'
        )
        backend.check_live_activation(plan)
        with self.assertRaisesRegex(ValueError, 'dbus-broker.service'):
            backend.check_live_activation(plan.replace('would reload', 'would restart'))

    def test_live_switch_uses_exact_candidate_and_rejects_network_changes(self):
        for changed_unit in ('micromodem.service', 'docker.service', 'nftables.service'):
            with self.subTest(changed_unit=changed_unit), tempfile.TemporaryDirectory() as name:
                candidate = Path(name) / 'nixos-system'
                candidate.mkdir()
                def run(*command):
                    if command[0] == 'nix':
                        out_link = Path(command[command.index('--out-link') + 1])
                        out_link.symlink_to(candidate)
                plan = SimpleNamespace(returncode=0, output_truncated=False, stdout=
                    f'would activate the configuration...\nwould restart the following units: {changed_unit}\n')
                with patch.object(backend, 'run', side_effect=run) as execute, \
                     patch.object(backend, 'stream_command', return_value=plan) as inspect:
                    if changed_unit == 'micromodem.service':
                        backend.install_live_nixos('path:/example#micromodem', ['--impure'])
                        self.assertEqual(execute.call_args.args,
                                         ('nixos-rebuild', 'switch', '--store-path', str(candidate)))
                    else:
                        with self.assertRaisesRegex(ValueError, changed_unit):
                            backend.install_live_nixos('path:/example#micromodem', ['--impure'])
                        execute.assert_called_once()  # Only the build ran.
                    self.assertIn('--impure', execute.call_args_list[0].args)
                    inspect.assert_called_once_with(['nixos-rebuild', 'dry-activate', '--store-path', str(candidate)])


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


if __name__ == '__main__':
    unittest.main()
