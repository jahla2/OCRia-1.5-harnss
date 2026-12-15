"""OS-held exclusive local worker lock, automatically released on process exit."""
import os
from contextlib import contextmanager

@contextmanager
def exclusive_worker(path):
    with path.open("a+b") as handle:
        handle.seek(0,os.SEEK_END)
        if handle.tell()==0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name=="nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as exc:
                raise RuntimeError("Another worker owns this storage directory") from exc
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("Another worker owns this storage directory") from exc
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(),fcntl.LOCK_UN)
