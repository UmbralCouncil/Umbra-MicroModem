"""Exercise the actual socket loop, including Python isolated-mode imports."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest

class SocketTests(unittest.TestCase):
    def test_real_socket_framing(self):
        with tempfile.TemporaryDirectory() as temp:
            listener = socket.socket(socket.AF_UNIX)
            self.addCleanup(listener.close)
            path = str(Path(temp) / 'control.sock')
            listener.bind(path)
            listener.listen()
            helper = str(Path(__file__).with_name('helper.py').resolve())
            launcher = ('import os,sys; fd=int(sys.argv[1]); '
                        'os.dup2(fd,3,inheritable=True); '
                        'os.environ["LISTEN_PID"]=str(os.getpid()); os.environ["LISTEN_FDS"]="1"; '
                        'os.execv(sys.executable,[sys.executable,"-I",sys.argv[2]])')
            proc = subprocess.Popen([sys.executable, '-c', launcher, str(listener.fileno()), helper],
                                    pass_fds=(listener.fileno(),), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                for payload, expected in ((b'{"action":"ping"}\n', True),
                                          (b'{"action":[]}\n', False),
                                          (b'{}\n{}\n', False),
                                          (b'x' * 17000, False)):
                    with socket.socket(socket.AF_UNIX) as client:
                        client.settimeout(5)
                        client.connect(path)
                        client.sendall(payload)
                        data = b''
                        while b'\n' not in data:
                            data += client.recv(4096)
                        self.assertEqual(json.loads(data)['ok'], expected)
            finally:
                proc.terminate()
                proc.communicate(timeout=5)

class RequestDeadlineTests(unittest.TestCase):
    def test_slow_fragments_cannot_extend_the_total_deadline(self):
        from unittest.mock import Mock, patch
        import helper
        conn = Mock()
        conn.recv.side_effect = [b'{', b'"']
        with patch.object(helper.time, 'monotonic', side_effect=[0, 2, 4, 6]), self.assertRaises(TimeoutError):
            helper.read_request(conn)
        self.assertEqual(conn.recv.call_count, 2)
