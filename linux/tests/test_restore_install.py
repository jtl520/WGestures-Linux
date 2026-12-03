import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / 'tools/restore-user-install.py'
spec = importlib.util.spec_from_file_location('restore_user_install', SCRIPT)
restore = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore)


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / 'home'
        self.installation = self.home / '.local/lib/crossgestures'
        self.installation.mkdir(parents=True)
        self.runtime = self.root / 'runtime'
        self.status = self.runtime / 'wgestures'
        self.status.mkdir(parents=True)
        self.main = self.installation / 'main.py'
        self.main.write_text(
            'import fcntl,os,time\n'
            'f=open(os.environ["TEST_LOCK"],"a")\n'
            'fcntl.flock(f.fileno(),fcntl.LOCK_EX)\n'
            'print("ready",flush=True)\n'
            'while True: time.sleep(1)\n')

    def start(self):
        env = dict(os.environ, TEST_LOCK=str(self.runtime / ('wgestures-%d.lock' % os.getuid())))
        child = subprocess.Popen([sys.executable, str(self.main), '--daemon'], env=env,
                                 stdout=subprocess.PIPE, text=True)
        def cleanup():
            if child.poll() is None: child.terminate()
            child.wait(timeout=3)
            child.stdout.close()
        self.addCleanup(cleanup)
        self.assertEqual(child.stdout.readline().strip(), 'ready')
        return child

    def status_for(self, child, backend, legacy=False):
        data = {'pid': child.pid}
        if not legacy: data['processStart'] = restore.process_identity(child.pid)
        (self.status / (backend + '-status.json')).write_text(json.dumps(data))
        return data

    def test_stops_both_backends_and_supports_legacy_x11_status(self):
        for backend, legacy in (('evdev', False), ('x11', False), ('x11', True)):
            with self.subTest(backend=backend, legacy=legacy):
                child = self.start()
                self.status_for(child, backend, legacy)
                restore.stop_daemons(self.status, self.installation)
                child.wait(timeout=2)
                with restore.daemon_lock(self.runtime): pass

    def test_stale_pid_identity_does_not_terminate_process(self):
        child = self.start()
        data = self.status_for(child, 'x11')
        data['processStart'] = 'wrong-start-time'
        (self.status / 'x11-status.json').write_text(json.dumps(data))
        restore.stop_daemons(self.status, self.installation)
        self.assertIsNone(child.poll())
        with self.assertRaisesRegex(RuntimeError, 'still running'):
            with restore.daemon_lock(self.runtime): pass

    def backup(self):
        backup = self.root / 'backup'
        old = backup / str(self.installation).lstrip('/')
        old.mkdir(parents=True)
        (old / 'restored-marker').write_text('previous version')
        (backup / 'manifest.json').write_text(json.dumps([str(self.installation)]))
        return backup

    def test_restore_waits_for_x11_exit_before_replacing_installation(self):
        child = self.start()
        self.status_for(child, 'x11', legacy=True)
        with mock.patch.object(Path, 'home', return_value=self.home), \
                mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(self.runtime)}):
            restore.restore(self.backup())
        child.wait(timeout=2)
        self.assertEqual((self.installation / 'restored-marker').read_text(), 'previous version')
        self.assertFalse(self.main.exists())

    def test_missing_status_with_running_backend_aborts_before_replacing_files(self):
        self.start()
        with mock.patch.object(Path, 'home', return_value=self.home), \
                mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(self.runtime)}):
            with self.assertRaisesRegex(RuntimeError, 'still running'):
                restore.restore(self.backup())
        self.assertTrue(self.main.exists())
        self.assertFalse((self.installation / 'restored-marker').exists())
