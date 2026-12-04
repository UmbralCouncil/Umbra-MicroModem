"""Atomic replacement and rollback for installer-owned program files, never secrets."""
import os
from pathlib import Path
import shutil
import tempfile


class FileTransaction:
    def __init__(self, copy_tree):
        self.copy_tree = copy_tree
        self.entries = []

    def __enter__(self):
        return self

    def _swap(self, staged, destination):
        backup = staged.with_name(staged.name + '.previous')
        previous = destination.exists() or destination.is_symlink()
        if previous:
            os.replace(destination, backup)
        self.entries.append((destination, backup if previous else None))
        os.replace(staged, destination)

    def tree(self, source, destination, transform=None):
        destination = Path(destination)
        if destination.is_symlink():
            raise ValueError('Refusing to replace a symlinked program directory')
        destination.parent.mkdir(parents=True, exist_ok=True)
        staged = Path(tempfile.mkdtemp(prefix='.' + destination.name + '.setup-', dir=destination.parent))
        try:
            self.copy_tree(source, staged)
            if transform:
                transform(staged)
            self._swap(staged, destination)
        finally:
            if staged.exists():
                shutil.rmtree(staged)

    def file(self, source, destination, mode=0o644):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix='.' + destination.name + '.setup-', dir=destination.parent)
        staged = Path(name)
        try:
            with os.fdopen(fd, 'wb') as out:
                out.write(Path(source).read_bytes())
                out.flush()
                os.fsync(out.fileno())
            staged.chmod(mode)
            self._swap(staged, destination)
        finally:
            staged.unlink(missing_ok=True)

    @staticmethod
    def _remove(path):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)

    def __exit__(self, kind, value, traceback):
        if kind:
            for destination, backup in reversed(self.entries):
                self._remove(destination)
                if backup is not None:
                    os.replace(backup, destination)
        else:
            for _, backup in self.entries:
                if backup is not None:
                    self._remove(backup)
        return False
