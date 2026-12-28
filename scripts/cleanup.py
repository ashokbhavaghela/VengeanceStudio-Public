"""Job-scoped cleanup. Only files registered by the local renderers are eligible."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio import check, first, heavy_lock, probe

INDEX = Path('analysis/.cleanup.json')
JOB = r'[A-Za-z0-9_-]+'
GRAPHIC = (r'assets/generated/(?:(?:title_card_v2|callout_v2|cta_v2|lower_third_v2|'
           r'pip_mask|chapter_v1|quote_v1|metric_v1)_[a-f0-9]{12}|'
           r'counter_[a-f0-9]{12}/frame_\d{4,})\.png')


def allowed(name, job):
    """A receipt cannot authorize deletion of arbitrary paths, even if edited."""
    if not re.fullmatch(JOB, job):
        return False
    return any(re.fullmatch(pattern, name) for pattern in (
        rf'(?:out|previews|exports)/{job}-preview(?:-v\d+)?\.mp4',
        rf'temp/{job}/(?:chunk_\d{{3}}\.mkv|concat\.txt)',
        rf'out/{job}_(?:grid|proxy)(?:_\w+)?\.(?:jpg|mp4)',
        r'proxies/[A-Za-z0-9_-]+_[0-9a-f]{8}_proxy(?:_\d+_\d+)?\.mp4',
        GRAPHIC,
    ))


def identity(path):
    """Reject renamed, edited, shared, non-regular or linked files."""
    path = Path(path)
    try:
        if path.absolute() != path.resolve() or not path.resolve().is_relative_to(Path.cwd()):
            return None
        st = path.lstat()
    except (OSError, RuntimeError):
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        return None
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def load():
    check(not INDEX.parent.is_symlink() and not INDEX.is_symlink(), 'Linked cleanup index')
    if not INDEX.exists():
        return {'jobs': {}, 'last': None}
    check(identity(INDEX), 'Unsafe cleanup index')
    return json.loads(INDEX.read_text(encoding='utf-8'))


def save(data):
    INDEX.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=INDEX.parent, delete=False) as fh:
        json.dump(data, fh, separators=(',', ':'))
    os.replace(fh.name, INDEX)


def begin(job):
    """Invalidate the previous completion before any new render can fail."""
    check(re.fullmatch(JOB, job), 'Use a simple job name')
    state = load()
    entry = state['jobs'].setdefault(job, {'files': {}})
    entry.pop('final', None)
    state['last'] = job
    save(state)
    return time.time_ns()


def record(job, started, paths, final=None):
    """Called inside heavy_lock after the renderer has verified and closed outputs."""
    state = load()
    entry = state['jobs'][job]
    known = {p: stamp for other in state['jobs'].values() for p, stamp in other['files'].items()}
    for path in paths:
        path = Path(path)
        if not path.absolute().is_relative_to(Path.cwd()):
            continue
        name = str(path.absolute().relative_to(Path.cwd()))
        if not allowed(name, job):
            continue
        stamp = identity(path)
        # Older cache hits are eligible only when created by a recorded run.
        if stamp and (stamp[4] >= started or known.get(name) == stamp):
            entry['files'][name] = stamp
    if final is not None:
        dest = Path(final).absolute()
        if dest.is_relative_to(Path.cwd()) and identity(dest):
            entry['final'] = str(dest.relative_to(Path.cwd()))
            entry['verified'] = identity(dest)
            entry['job'] = identity(Path('jobs') / (job + '.json'))
    save(state)


def finish(job, started, mode, dest, extras=()):
    paths = list(extras)
    if mode == 'preview':
        paths.append(dest)
    is_final = mode == 'final1080'
    record(job, started, paths, dest if is_final else None)
    if is_final:
        offer(job)


def inputs():
    """Explicit job references take priority over every cache receipt."""
    protected = set()
    def visit(value):
        if isinstance(value, dict):
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, str) and '/' in value:
            protected.add(Path(value).resolve())
    for job in Path('jobs').glob('*.json'):
        visit(json.loads(job.read_text(encoding='utf-8')))
    return protected


def plan(state, job):
    """Read-only selection shared by the export summary and explicit CLEAN."""
    check(re.fullmatch(JOB, job), 'Invalid job name')
    entry = state['jobs'].get(job, {})
    check(entry.get('final'), 'No verified final for this job. Nothing removed.')
    final = Path(entry['final'])
    check(re.fullmatch(rf'{job}-final(?:720|1080)(?:-v\d+)?\.mp4', final.name)
          and identity(final) and identity(final) == entry['verified'],
          'Final is missing or changed. Nothing removed.')
    spec = Path('jobs') / (job + '.json')
    check(identity(spec) and identity(spec) == entry['job'], 'Job changed after export. Nothing removed.')
    info = probe(final)
    check(first(info, 'video') and first(info, 'audio') and float(info['format']['duration']) > 0,
          'Final verification failed. Nothing removed.')
    protected = inputs() | {final.resolve()}
    shared = {p for other, item in state['jobs'].items() if other != job for p in item['files']}
    candidates, release = {}, []
    for name, stamp in sorted(entry['files'].items()):
        path = Path(name)
        if not allowed(name, job) or not stamp or identity(path) != stamp or path.resolve() in protected:
            continue
        if name in shared:
            release.append(name)
        else:
            candidates[name] = stamp
    return final, candidates, release


def offer(job):
    """Report only. Never execute cleanup or accept approval inside a renderer."""
    try:
        final, candidates, _ = plan(load(), job)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f'સફાઈની યાદી ચકાસી શકાઈ નથી. કોઈ ફાઇલ કાઢી નથી. {exc}')
        return
    total = sum(stamp[2] for stamp in candidates.values())
    print(f'સુરક્ષિત ફાઇનલ — {final}')
    print(f'કાઢી શકાય તેવી કામચલાઉ ફાઇલો — {len(candidates)} ({total:,} બાઇટ)')
    for name, stamp in candidates.items():
        print(f'  {name} ({stamp[2]:,} બાઇટ)')
    if candidates:
        print(f'આ ફાઇલો કાઢવી છે? મંજૂરી માટે ચેટમાં CLEAN {job} લખો.')
    print('કોઈ ફાઇલ કાઢી નથી.')


def clean(job=None, dry_run=False):
    state = load()
    job = job or state['last']
    if not job:
        print('No tracked final. Nothing removed.')
        return []
    final, candidates, release = plan(state, job)
    entry = state['jobs'][job]
    skipped = len(entry['files']) - len(candidates)
    removed = list(candidates)
    total = sum(stamp[2] for stamp in candidates.values())
    if not dry_run:
        for name in release:
            del entry['files'][name]
        for name, stamp in candidates.items():
            path = Path(name)
            check(identity(final) == entry['verified'] and identity(path) == stamp,
                  'File changed during cleanup. Stopped.')
            path.unlink()
            del entry['files'][name]
        for folder in {Path(p).parent for p in removed}:
            if re.fullmatch(rf'temp/{job}|assets/generated/counter_[a-f0-9]{{12}}', str(folder)):
                try:
                    folder.rmdir()  # Only succeeds when empty.
                except OSError:
                    pass
        save(state)
    print(f'Job {job} | Final kept: {final}')
    print(f'{"Would remove" if dry_run else "Removed"} {len(removed)} files '
          f'({total:,} bytes). Skipped {skipped}.')
    if dry_run:
        for name in removed:
            print(name)
    return removed


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job', nargs='?', help='Job stem, defaults to latest tracked workflow')
    parser.add_argument('--dry-run', action='store_true', help='Only list files and size')
    args = parser.parse_args()
    try:
        with heavy_lock():
            clean(args.job, args.dry_run)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f'Stopped: {exc}')
