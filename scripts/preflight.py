"""Metadata-only checks before the first render dialog. No media decoding or consent."""
import os
import shutil

from scripts.performance import timed
from scripts.workflow import inputs


@timed('પૂર્વતપાસ')
def preflight(engine, job, cfg):
    problems = [tool for tool in ('ffmpeg', 'ffprobe', '/usr/bin/zenity')
                if not shutil.which(tool)]
    try:
        for path in sorted(set(inputs(engine, job, cfg))):
            if not os.access(path, os.R_OK) or path.stat().st_size == 0:
                problems.append(f'ખાલી અથવા વાંચી ન શકાય તેવી ફાઇલ {path}')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        problems.append(f'ઇનપુટ તપાસો — {exc}')
    if problems:
        raise ValueError('પૂર્વતપાસ નિષ્ફળ — ' + ' | '.join(problems))
