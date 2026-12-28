"""Temperature policy shared by monitored jobs and in-process work."""
import os
import sys
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path

POLL_SECONDS = 0.1
SLOW = 70
PAUSE = 78
RESUME = 68
SEVERE = 97
CRITICAL = 100


class ThermalStop(ValueError):
    """Stop the job. Do not treat a thermal abort as a bad cache or codec."""


class CoolingTimeout(ThermalStop):
    """Recoverable only for bounded analysis retries after a confirmed cooldown."""


def temperature(value):
    if value is None or not 0 < value < CRITICAL:
        raise ThermalStop(f'CPU {value}°C • તાપમાન ગંભીર છે અથવા સેન્સર ઉપલબ્ધ નથી. કામ અટક્યું.')
    return value


class CoolingGuard:
    """One CLI session. Keep a short history across successive clips and QC steps."""
    def __init__(self):
        self.peaks = deque()
        self.cursor = 0
        self.paced_until = 0

    def rest(self, temp):
        # Give short bursts of work a matching idle period after a spike.
        if time.monotonic() < self.paced_until:
            return 0.3 if self.peaks else 0.1
        return 0.1 if temp >= SLOW else 0

    def cool(self, initial, read, check_open, label):
        """Caller must already have stopped any running child."""
        peak = temperature(initial)
        print(f'{label} • CPU {peak:.1f}°C • કામ થોભ્યું, ઠંડકની રાહ છે.',
              file=sys.stderr, flush=True)
        stable = 0
        severe_at = time.monotonic() if peak >= SEVERE else None
        for _ in range(300):
            check_open()
            time.sleep(1)
            temp = temperature(read())
            if temp >= SEVERE and severe_at is None:
                severe_at = time.monotonic()
            peak = max(peak, temp)
            stable = stable + 1 if temp <= RESUME else 0
            if stable >= (3 if peak >= SEVERE else 2):
                check_open()
                now = time.monotonic()
                window = now if severe_at is None else severe_at
                while self.peaks and window - self.peaks[0] > 60:
                    self.peaks.popleft()
                if severe_at is not None:
                    self.peaks.append(severe_at)
                    if len(self.peaks) >= 3:
                        raise ThermalStop('એક મિનિટમાં ત્રણ વખત CPU 97°C કે વધુ. કામ સુરક્ષિત રીતે અટક્યું.')
                self.paced_until = now + 60
                print(f'{label} • CPU {temp:.1f}°C • કામ આગળ ચાલુ છે.',
                      file=sys.stderr, flush=True)
                return temp
        raise ThermalStop('પાંચ મિનિટમાં CPU પૂરતું ઠંડું થયું નથી. કામ અટક્યું.')


guard = CoolingGuard()


def physical_cpus(allowed, root):
    """Select one permitted logical CPU per physical core."""
    cores = {}
    for cpu in sorted(allowed):
        topology = root / f'cpu{cpu}' / 'topology'
        key = tuple(int((topology / field).read_text())
                    for field in ('physical_package_id', 'core_id'))
        cores.setdefault(key, cpu)
    return tuple(cores.values())


def worker_width(args):
    """Only Studio media workers are eligible. Leave UI, shells and utilities alone."""
    name = Path(args[0]).name
    if name == 'ffprobe':
        return 1
    if name == 'ffmpeg':
        counts = [int(args[i+1]) for i, arg in enumerate(args[:-1])
                  if arg == '-threads' and str(args[i+1]).isdigit()]
        return min(2, max(1, max(counts, default=1)))
    if name == 'whisper-cli' and '-t' in args:
        return min(2, max(1, int(args[args.index('-t') + 1])))
    if len(args) > 1 and name.startswith('python') and Path(args[1]).name == 'rhythm.py':
        return 1
    return 0


class CoreRotation:
    """Rotate a monitored child's threads or the current scoped worker only."""
    def __init__(self, child, width, label):
        self.child = child
        self.label = label
        self.width = width
        self.cpus = ()
        self.original = None
        self.selection = set()
        self.turn = 0
        self.start = self.next_turn = time.monotonic()
        self.report = self.start + 10
        self.peak = 0
        try:
            self.original = os.sched_getaffinity(child.pid if child is not None else 0)
            self.cpus = physical_cpus(self.original, Path('/sys/devices/system/cpu'))
            self.rotate()
        except (AttributeError, OSError, ValueError) as exc:
            self.disable(exc)

    def disable(self, exc):
        self.cpus = ()
        print(f'{self.label} • core rotation unavailable: {exc}. Thermal monitoring remains active.',
              file=sys.stderr, flush=True)

    def rotate(self, warm=False):
        now = time.monotonic()
        width = min(len(self.cpus), 1 if warm or now < guard.paced_until else self.width)
        if not width or (now < self.next_turn and len(self.selection) == width):
            return
        if self.child is not None and self.child.poll() is not None:
            return
        selected = {self.cpus[(guard.cursor+i) % len(self.cpus)] for i in range(width)}
        try:
            if self.child is None:
                os.sched_setaffinity(0, selected)
            else:
                for thread in (Path('/proc') / str(self.child.pid) / 'task').iterdir():
                    try:
                        os.sched_setaffinity(int(thread.name), selected)
                    except ProcessLookupError:
                        continue
        except OSError as exc:
            self.disable(exc)
            return
        guard.cursor += width
        self.selection = selected
        self.turn += 1
        self.next_turn = now + 1

    def observe(self, temp):
        self.peak = max(temp, self.peak)
        now = time.monotonic()
        if now >= self.report:
            print(f'{self.label} • {now-self.start:.0f}s • CPU {temp:.1f}°C • sampled peak '
                  f'{self.peak:.1f}°C • CPUs {sorted(self.selection)} • selections {self.turn}',
                  file=sys.stderr, flush=True)
            self.report = now + 10


@contextmanager
def rotating_worker(label):
    """Restore the caller's exact CPU set before any subsequent stage or dialog."""
    rotation = CoreRotation(None, 1, label)
    try:
        yield rotation
    finally:
        if rotation.turn:
            try:
                os.sched_setaffinity(0, rotation.original)
            except OSError as exc:
                raise ThermalStop(f'{label}: failed to restore CPU affinity') from exc
