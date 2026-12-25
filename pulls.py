"""Which data pulls are writing right now, and the "I'm done" call that makes the site rebuild its cached pages.

A pull that writes what the Matchup pages read runs inside `pull(name)` (its own process) or `writing(name)` (a poller in the
API process, which then calls page_cache.after_pull itself). While it runs it holds an OS lock on .cache/pulls/<name>-<pid>.lock,
so two pulls that overlap (Yahoo and Fantrax both start at :07) cost one rebuild: page_cache waits until no lock is held. The OS drops the lock of a pull that dies, so nothing can block the rebuild for good.
"""
import json
import os
import threading
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

LOCKS = Path(__file__).resolve().parent / '.cache' / 'pulls'

if os.name == 'nt':
    import msvcrt

    def _try_lock(f):
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
else:
    import fcntl

    def _try_lock(f):
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False


def _hold(path):
    """The locked file. `running()` may have it open for a moment, so try for a second; None = the pull goes on without it."""
    for _ in range(20):
        try:
            f = open(path, 'a+')
            if _try_lock(f):
                return f
            f.close()
        except OSError:
            pass
        time.sleep(0.05)
    print(f'pulls: no lock on {path.name}')
    return None


@contextmanager
def writing(name):
    """Hold this pull's lock for the block. A lock problem never stops the pull."""
    LOCKS.mkdir(parents=True, exist_ok=True)
    path = LOCKS / f'{name}-{os.getpid()}-{threading.get_ident()}.lock'
    f = _hold(path)
    try:
        yield
    finally:
        if f:
            f.close()   # closing drops the lock
        try:
            path.unlink(missing_ok=True)
        except OSError:   # `running()` has it open: it removes leftovers itself
            pass


def running():
    """Names of the pulls holding a lock. Leftover files of dead pulls are removed."""
    names = []
    for path in LOCKS.glob('*.lock') if LOCKS.exists() else ():
        try:
            with open(path, 'a+') as f:
                free = _try_lock(f)
            if free:
                path.unlink(missing_ok=True)
            else:
                names.append(path.name.rsplit('-', 2)[0])
        except OSError:   # it finished between the listing and the look
            continue
    return sorted(names)


@contextmanager
def pull(name):
    """A pull in its own process: hold the lock, then tell the site (also after a failure: it may have written some)."""
    try:
        with writing(name):
            yield
    finally:
        url = f"http://127.0.0.1:{os.getenv('FANTASY_PORT', '5001')}/api/cache/after-pull"
        req = urllib.request.Request(url, json.dumps({'source': name}).encode(), {'Content-Type': 'application/json'})
        try:
            urllib.request.urlopen(req, timeout=10).close()
        except OSError as e:   # site down: it rebuilds when it starts
            print(f'  site not told to rebuild its pages: {e}')
