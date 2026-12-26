import ctypes
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import common
import restore
class SafeCopyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / 'source'
        self.dest = self.root / 'target'
        self.src.mkdir()
        self.dest.mkdir()
        (self.src / 'first').write_bytes(b'abc')
        (self.src / 'second').write_bytes(b'def')
        (self.dest / 'original').write_bytes(b'old')
    def assert_preserved(self):
        self.assertEqual((self.dest / 'original').read_bytes(), b'old')
        self.assertEqual(list(self.root.glob('target.*')), [])
    def test_tree_and_backup(self):
        messages = []
        common.sync_copy(self.src, self.dest, messages.append)
        self.assertEqual(common.manifest(self.src), common.manifest(self.dest))
        backup, = self.root.glob('target.prev-*')
        self.assertEqual((backup / 'original').read_bytes(), b'old')
        self.assertIn(str(backup), messages[-1])
        self.assertFalse(list(self.root.glob('*.incoming-*')))
    def test_single_file_same_size(self):
        target = self.dest / 'original'
        common.sync_copy(self.src / 'first', target)
        self.assertEqual(common.calculate_sha256(target),
                         'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
    def test_corrupt_stage(self):
        copytree = shutil.copytree
        def corrupt(src, dest, **kwargs):
            copytree(src, dest, **kwargs)
            (dest / 'first').write_bytes(b'XYZ')
        with patch.object(shutil, 'copytree', corrupt), self.assertRaisesRegex(OSError, 'Verification failed'):
            common.sync_copy(self.src, self.dest)
        self.assert_preserved()
    def test_mid_copy_unreadable(self):
        copytree = shutil.copytree
        def lock_after_preflight(src, dest, **kwargs):
            blocked = src / 'second'
            if os.name == 'nt':
                kernel = ctypes.WinDLL('kernel32', use_last_error=True)
                kernel.CreateFileW.restype = ctypes.c_void_p
                handle = kernel.CreateFileW(str(blocked), 0x80000000, 0, None, 3, 0, None)
                self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
            else:
                blocked.chmod(0)
            try:
                if os.name != 'nt' and os.access(blocked, os.R_OK):
                    self.skipTest('Privileged user bypasses file permissions')
                with self.assertRaises(shutil.Error) as caught:
                    copytree(src, dest, **kwargs)
                self.assertEqual((dest / 'first').read_bytes(), b'abc')
                raise caught.exception
            finally:
                if os.name == 'nt':
                    kernel.CloseHandle(ctypes.c_void_p(handle))
                else:
                    blocked.chmod(0o600)
        with patch.object(shutil, 'copytree', lock_after_preflight), self.assertRaises(shutil.Error):
            common.sync_copy(self.src, self.dest)
        self.assert_preserved()
    def test_promotion_rollback(self):
        rename = Path.rename
        def fail_promotion(path, dest):
            if '.incoming-' in path.name:
                raise PermissionError(path)
            return rename(path, dest)
        with patch.object(Path, 'rename', fail_promotion), self.assertRaises(PermissionError):
            common.sync_copy(self.src, self.dest)
        self.assert_preserved()
    def test_preview_only_and_opt_in(self):
        files = self.src / 'UserFiles'
        files.mkdir()
        for name in ('Desktop', 'Library', 'AppData', 'ordinary'):
            (files / name).mkdir()
            (files / name / 'sample').write_bytes(b'abc')
        before = common.manifest(self.root)
        plan = restore.restore_plan(self.src, self.dest, {'Files'})
        self.assertEqual([args[1] for _, _, args in plan], [self.dest / 'ordinary/sample'])
        plan = restore.restore_plan(self.src, self.dest, {'Desktop'})
        self.assertEqual(plan[0][2][1], self.dest / 'Desktop/sample')
        self.assertEqual(before, common.manifest(self.root))
