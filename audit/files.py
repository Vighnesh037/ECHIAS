"""Atomic publication of new operator files."""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def publish_new(path, data):
    """Expose a complete file atomically and leave existing files untouched."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with staged:
            staged.write(data)
            staged.flush()
            os.fsync(staged.fileno())
        os.link(staged.name, path)
    finally:
        Path(staged.name).unlink(missing_ok=True)
