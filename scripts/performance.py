"""Per-render source metadata and timings. Never cache approvals, hashes or QC."""
from collections import Counter, OrderedDict
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
from pathlib import Path
import stat
import sys
from time import perf_counter

_active = ContextVar('studio_run', default=None)


class Run:
    def __init__(self):
        self.cache = OrderedDict()
        self.seconds = Counter()
        self.hits = self.misses = 0
        self.dialogs = 0

    def report(self, engine, elapsed):
        wait = self.seconds['dialog']
        times = ' | '.join(f'{key} {value:.3f}s' for key, value in self.seconds.items()
                           if key != 'dialog')
        print(f'સમય {engine} | કુલ (રાહ સહિત) {elapsed:.3f}s | '
              f'મંજૂરીની રાહ {wait:.3f}s ({self.dialogs} પ્રયાસ) | '
              f'બાકી સમય {max(0, elapsed - wait):.3f}s | '
              f'સોર્સ વાંચન {self.misses} | ફરી ઉપયોગ {self.hits} | {times}',
              file=sys.stderr)


def tracked(engine):
    def decorate(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            run = Run()
            token = _active.set(run)
            start = perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                _active.reset(token)
                try:
                    run.report(engine, perf_counter() - start)
                except (OSError, ValueError):
                    pass  # A closed diagnostics stream must not affect the workflow.
        return wrapper
    return decorate


def timed(stage):
    def decorate(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            run = _active.get()
            if run is None:
                return fn(*args, **kwargs)
            if stage == 'dialog':
                run.dialogs += 1
            label = stage
            if stage == 'રેન્ડર':
                cmd = args[0] if args else kwargs.get('args')
                if cmd and list(cmd[-3:]) == ['-f', 'null', '-']:
                    label = 'ડિકોડ તપાસ'
            start = perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                run.seconds[label] += perf_counter() - start
        return wrapper
    return decorate


def _identity(path):
    st = path.lstat()
    if stat.S_ISREG(st.st_mode):
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def source_probe(path, probe):
    """Only for timeline inputs. Recheck metadata before reusing or saving a result."""
    run = _active.get()
    if run is None:
        return probe(path)
    key = Path(path).absolute()
    identity = _identity(key)
    entry = run.cache.get(key)
    if identity and entry and entry[0] == identity:
        run.hits += 1
        run.cache.move_to_end(key)
        return deepcopy(entry[1])
    run.misses += 1
    info = probe(path)
    if identity and _identity(key) == identity:
        run.cache[key] = identity, deepcopy(info)
        run.cache.move_to_end(key)
        if len(run.cache) > 64:
            run.cache.popitem(last=False)
    return info


def preview_size(width, height, *, graphics=False):
    """Keep exact layout, even chroma dimensions and readable motion graphics."""
    n, d = (4, 15) if graphics else (1, 5)
    return width * n // d, height * n // d


def x264_settings(preview, final_crf):
    return ['-preset', 'ultrafast', '-crf', '27'] if preview else [
        '-preset', 'veryfast', '-crf', str(final_crf)]
