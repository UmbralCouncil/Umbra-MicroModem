from pathlib import Path
import shutil
import tempfile
import unittest
from transaction import FileTransaction

class TransactionTests(unittest.TestCase):
    def test_failed_update_restores_files_and_discards_new_files(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            source=root/'new'; source.mkdir()
            (source/'app').write_text('new')
            dest=root/'installed'; dest.mkdir()
            (dest/'app').write_text('old')
            secret=root/'config.json'; secret.write_text('keep secret')
            unit=root/'unit'; unit.write_text('old unit')
            new_unit=root/'new-unit'; new_unit.write_text('new unit')
            with self.assertRaises(RuntimeError):
                with FileTransaction(lambda a,b:shutil.copytree(a,b,dirs_exist_ok=True)) as tx:
                    tx.tree(source,dest)
                    tx.file(new_unit,unit)
                    tx.file(new_unit,root/'new-file')
                    raise RuntimeError('activation failed')
            self.assertEqual((dest/'app').read_text(),'old')
            self.assertEqual(unit.read_text(),'old unit')
            self.assertEqual(secret.read_text(),'keep secret')
            self.assertFalse((root/'new-file').exists())

    def test_success_replaces_old_tree_without_stale_files(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name); source=root/'source'; source.mkdir()
            (source/'current').write_text('new')
            dest=root/'installed'; dest.mkdir(); (dest/'obsolete').write_text('old')
            with FileTransaction(lambda a,b:shutil.copytree(a,b,dirs_exist_ok=True)) as tx:
                tx.tree(source,dest)
            self.assertTrue((dest/'current').exists())
            self.assertFalse((dest/'obsolete').exists())
            self.assertFalse(list(root.glob('.*.setup-*')))

    def test_symlink_destination_is_refused(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name); source=root/'source'; source.mkdir()
            dest=root/'installed'; dest.symlink_to(source,target_is_directory=True)
            with FileTransaction(shutil.copytree) as tx, self.assertRaises(ValueError):
                tx.tree(source,dest)
