import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import workloads

class WorkloadTests(unittest.TestCase):
    def test_caller_cannot_restart_arbitrary_services(self):
        for target in ('sshd.service', '../x.service', 'proton-vpn.service', 'a.service\nExecStart=/bin/sh'):
            with self.subTest(target=target), patch.object(workloads, 'approved', return_value={'proton-vpn.service'}), self.assertRaises(ValueError):
                workloads.apply({'target': target, 'enable': True}, lambda _: self.fail('Command ran'), lambda _: self.fail('Gateway ran'), None)

    def test_running_service_discovery(self):
        rows = [{'unit': 'example.service', 'description': 'Example'},
                {'unit': 'proton-vpn.service', 'description': 'Proton VPN'},
                {'unit': 'docker.service', 'description': 'Docker'}]
        with tempfile.TemporaryDirectory() as name, patch.object(workloads, 'ROOT_STATE', Path(name)), \
             patch.object(workloads, 'approved', return_value={'example.service'}), patch.object(workloads, 'routed', return_value=[]):
            result = workloads.discover(lambda args: json.dumps(rows) if args[0] == 'systemctl' else '')
        result = {row['id']: row for row in result}
        self.assertTrue(result['example.service']['supported'])
        self.assertNotIn('proton-vpn.service', result)
        self.assertNotIn('docker.service', result)

    def test_waydroid_is_available_without_admin_policy_when_interface_is_up(self):
        rows = [{'unit': 'waydroid-container.service', 'description': 'Waydroid Container'}]
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            interface = root / 'waydroid0'
            interface.touch()
            with patch.object(workloads, 'ROOT_STATE', root), patch.object(workloads, 'WAYDROID_INTERFACE', interface), \
                 patch.object(workloads, 'approved', return_value=set()), patch.object(workloads, 'routed', return_value=[]):
                run = lambda args: json.dumps(rows)
                found = workloads.discover(run)
                self.assertEqual([(item['id'], item['routed']) for item in found], [('waydroid-container.service', False)])
                commands = []
                workloads.apply({'target': 'waydroid-container.service', 'enable': True}, run, commands.append, root)
                self.assertEqual(commands, ['route-waydroid'])

    def test_waydroid_is_hidden_when_stopped_and_can_remove_saved_route(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with patch.object(workloads, 'ROOT_STATE', root), patch.object(workloads, 'WAYDROID_INTERFACE', root / 'missing'), \
                 patch.object(workloads, 'approved', return_value=set()), patch.object(workloads, 'routed', return_value=[]):
                self.assertEqual(workloads.discover(lambda args: '[]'), [])
                (root / 'route-waydroid').touch()
                found = workloads.discover(lambda args: '[]')
                self.assertTrue(found[0]['routed'])
                commands = []
                workloads.apply({'target': 'waydroid-container.service', 'enable': False}, lambda args: self.fail('service touched'), commands.append, root)
                self.assertEqual(commands, ['unroute-waydroid'])

class RouteRecoveryTests(unittest.TestCase):
    def test_obsolete_route_visible_and_removable_without_starting_stopped_service(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            dropin=root/'example.service.d/90-micromodem-route.conf'
            dropin.parent.mkdir()
            dropin.write_text('[Service]\nNetworkNamespacePath=/run/netns/mm-services\n')
            calls=[]
            def run(args):
                calls.append(args)
                return '[]' if 'list-units' in args else ''
            with patch.object(workloads,'DROPINS',root), patch.object(workloads,'ROOT_STATE',root), patch.object(workloads,'approved',return_value=set()):
                found=workloads.discover(run)
                self.assertEqual(found[0]['id'],'example.service')
                self.assertFalse(found[0]['running'])
                workloads.apply({'target':'example.service','enable':False},run,lambda _:self.fail('Gateway changed'),None)
            self.assertFalse(dropin.exists())
            self.assertFalse(any('restart' in args for args in calls))

    def test_failed_route_removal_restores_previous_dropin(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            dropin=root/'example.service.d/90-micromodem-route.conf'
            dropin.parent.mkdir()
            original='[Service]\nNetworkNamespacePath=/run/netns/mm-services\n'
            dropin.write_text(original)
            def run(args):
                if 'list-units' in args: return json.dumps([{'unit':'example.service','description':'Example'}])
                if 'restart' in args: raise ValueError('service restart failed')
                return ''
            with patch.object(workloads,'DROPINS',root), patch.object(workloads,'ROOT_STATE',root), patch.object(workloads,'approved',return_value={'example.service'}), self.assertRaises(ValueError):
                workloads.apply({'target':'example.service','enable':False},run,lambda _:None,None)
            self.assertEqual(dropin.read_text(),original)
