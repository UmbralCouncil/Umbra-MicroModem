import json
import os
import sys
import types
import unittest
from unittest.mock import patch
import launch

class LaunchTests(unittest.TestCase):
    def test_cli_proxy_is_sent_explicitly_across_sudo(self):
        url = 'http://user:private-password@phone:8228'
        with patch.object(sys, 'argv', ['setup', '--cli', '--user', 'example', '--proxy', url]), \
             patch.object(launch.os, 'geteuid', return_value=1000), \
             patch.dict(os.environ, {}, clear=True), \
             patch.object(launch.subprocess, 'run', return_value=types.SimpleNamespace(returncode=0)) as run:
            self.assertEqual(launch.main(), 0)
        args = run.call_args.args[0]
        self.assertEqual(args[0], 'sudo')
        self.assertIn('--proxy-stdin', args)
        self.assertNotIn(url, args)
        self.assertEqual(json.loads(run.call_args.kwargs['input'])['HTTPS_PROXY'], url)

    def test_cli_direct_mode_overrides_inherited_proxy(self):
        with patch.object(sys, 'argv', ['setup', '--cli', '--user', 'example', '--no-proxy']), \
             patch.object(launch.os, 'geteuid', return_value=1000), \
             patch.dict(os.environ, {'HTTPS_PROXY':'http://phone:8228'}, clear=True), \
             patch.object(launch.subprocess, 'run', return_value=types.SimpleNamespace(returncode=0)) as run:
            self.assertEqual(launch.main(), 0)
        self.assertEqual(json.loads(run.call_args.kwargs['input']), {})
