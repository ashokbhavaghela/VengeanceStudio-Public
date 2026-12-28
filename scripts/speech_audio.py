"""Make a temporary speech track and retain its links to the original clocks."""
import wave
from bisect import bisect_right
from pathlib import Path

from studio import check, check_thermal_ram, processing_loop, run_monitored

RATE = 16000


def story_map(inputs, plan, clocks):
    from scripts.story_prompt import shot_interval
    clips = {Path(k): v['video'] for k, v in inputs.items() if v.get('video')}
    rows = []
    cursor = 0.
    for i, shot in enumerate(plan['shots'], 1):
        name, _, _, start, end, speed = shot_interval(shot, clips, clocks)
        stop = cursor + (end - start) / speed
        check(round(stop * RATE) > round(cursor * RATE), 'Shot too short for speech')
        rows.append(dict(shot=i, file=name, audio=clips[Path(name)]['audio'],
                         source_start=start, source_end=end, speed=speed,
                         start=cursor, end=stop))
        cursor = stop
    check(any(r['audio'] for r in rows), 'No audio in reviewed shots')
    return rows


def story_wav(rows, dest):
    """Decode only the selected audio. Round cumulative boundaries, never each length."""
    with wave.open(str(dest), 'wb') as out:
        out.setparams((1, 2, RATE, 0, 'NONE', ''))
        for row in rows:
            check_thermal_ram(label='story audio')
            count = round(row['end'] * RATE) - out.tell()
            if not row['audio']:
                with processing_loop('silent shot') as tick:
                    while count:
                        tick()
                        n = min(RATE, count)
                        out.writeframesraw(bytes(2 * n))
                        count -= n
                continue
            speed = row['speed']
            check(.125 <= speed <= 8, 'Review extreme shot speed before speech analysis')
            filters = ['aresample=16000:async=1:first_pts=0']
            while speed < .5 or speed > 2:
                factor = .5 if speed < .5 else 2
                filters.append(f'atempo={factor}')
                speed /= factor
            if speed != 1:
                filters.append(f'atempo={speed}')
            part = dest.with_name('shot.wav')
            run_monitored([
                'ffmpeg', '-nostdin', '-v', 'error', '-y', '-threads', '1',
                '-protocol_whitelist', 'file', '-ss', str(row['source_start']),
                '-t', str(row['source_end'] - row['source_start']), '-i', row['file'],
                '-map', '0:a:0', '-vn', '-filter_threads', '1', '-af', ','.join(filters),
                '-ar', str(RATE), '-ac', '1', '-c:a', 'pcm_s16le', str(part)
            ], check=True)
            with wave.open(str(part), 'rb') as src, processing_loop('story audio') as tick:
                check(src.getnframes() > 0, 'Missing audio in ' + row['file'])
                while count:
                    tick()
                    n = min(count, RATE * 5)
                    out.writeframesraw(src.readframes(n).ljust(n * 2, b'\0'))
                    count -= n
            part.unlink()


def source_spans(rows, a, b):
    """Keep both sides of a join without inventing a word boundary."""
    spans = []
    for row in rows:
        left, right = max(a, row['start']), min(b, row['end'])
        if right - left < .0005:
            continue
        def original(t):
            return round(row['source_start'] + (t - row['start']) * row['speed'], 6)
        spans.append(dict(shot=row['shot'], file=row['file'], start=original(left),
                          end=original(right), audio=row['audio']))
    return spans


def pack_pauses(wav, silences, workdir):
    """Remove interiors of long quiet gaps only from the analysis copy."""
    skips = []
    with wave.open(str(wav), 'rb') as src:
        count = src.getnframes()
        cursor = 0
        for a, b in silences:
            lo = max(cursor, round((a + .3) * RATE))
            hi = min(count, round((b - .3) * RATE))
            if hi - lo >= .6 * RATE:
                skips.append((lo, hi))
                cursor = hi
        if not skips:
            return wav, count / RATE, [], silences
        packed = workdir / 'packed.wav'
        jumps, gaps = [], []
        cursor = 0
        with wave.open(str(packed), 'wb') as out, processing_loop('speech pauses') as tick:
            out.setparams(src.getparams())
            for lo, hi in skips + [(count, count)]:
                src.setpos(cursor)
                while src.tell() < lo:
                    tick()
                    chunk = src.readframes(min(lo - src.tell(), RATE * 5))
                    check(chunk, 'Incomplete speech audio')
                    out.writeframesraw(chunk)
                if hi > lo:
                    t = out.tell() / RATE
                    jumps.append((t, (hi - out.tell()) / RATE))
                    gaps.append((t - .3, t + .3))
                cursor = hi
            return packed, out.tell() / RATE, jumps, gaps


def restore_times(doc, offset, end, jumps):
    """Map packed Whisper millisecond offsets back before parsing words and silence."""
    def timestamp(ms, is_end):
        t = min(end, offset + max(0, ms) / 1000)
        # At the precise gap, the previous end belongs on the left, next start on the right.
        index = bisect_right(jumps, (t, -1 if is_end else float('inf')))
        return round(1000 * (t + (jumps[index-1][1] if index else 0)))

    for segment in doc.get('transcription', []):
        for item in [segment, *segment.get('tokens', [])]:
            times = item.get('offsets')
            if times and times.get('from') is not None and times.get('to') is not None:
                times['from'] = timestamp(times['from'], False)
                times['to'] = max(times['from'], timestamp(times['to'], True))


def fast_windows(duration, gaps, target):
    """Start with a reusable short test. Then checkpoint larger blocks near pauses."""
    windows = []
    pos = 0.
    while pos < duration:
        length = min(28., target) if not windows else target
        if duration - pos <= length + min(2., length / 4):
            stop = duration
        else:
            ideal = pos + length
            candidates = [(a + b) / 2 for a, b in gaps
                          if ideal - min(6., length / 4) <= (a + b) / 2 <= ideal + 1]
            stop = round(min(candidates, key=lambda x: abs(x - ideal), default=ideal), 3)
        windows.append((pos, stop))
        pos = stop
    return windows


def annotate(rows, items, start, end):
    for item in items:
        for part in [item, *item.get('words', [])]:
            a, b = max(start, part['start']), min(end, part['end'])
            if a >= b:
                item['uncertain'] = True
                a, b = max(start, min(end - .001, a)), min(end, max(start + .001, b))
                b = min(end, max(b, a + .001))
            part.update(start=round(a, 3), end=round(b, 3))
            if rows:
                spans = source_spans(rows, a, b)
                part['sources'] = spans
                part.pop('source_file', None)
                part.pop('source_start', None)
                part.pop('source_end', None)
                if len(spans) != 1 or not spans[0]['audio']:
                    item['uncertain'] = True
            elif 'source_start' in part:
                part.update(source_start=part['start'], source_end=part['end'])


def seconds(duration):
    from math import ceil
    for second in range(ceil(duration)):
        yield second, min(second + 1, duration)


def second_batches(duration, silences):
    """Group independent seconds for model reuse. Leave their source clock intact."""
    active = []
    i = 0
    for second, end in seconds(duration):
        while i < len(silences) and silences[i][1] <= second:
            i += 1
        if i < len(silences) and silences[i][0] <= second and silences[i][1] >= end:
            continue
        active.append((second, end))
    # A small reusable first test, then a checkpoint every 15 active seconds.
    return [active[:5], *(active[i:i + 15] for i in range(5, len(active), 15))] if active else []


def second_wavs(audio, batch, workdir):
    """Seek PCM directly. No ffmpeg startup and no video frames per second."""
    files = []
    with wave.open(str(audio), 'rb') as src:
        check((src.getframerate(), src.getsampwidth(), src.getnchannels()) == (RATE, 2, 1),
              'Expected mono 16 kHz PCM')
        for a, b in batch:
            check_thermal_ram(label='ASR second')
            src.setpos(a * RATE)
            samples = src.readframes(round((b-a) * RATE))
            check(samples, 'Incomplete speech audio')
            path = workdir / f'second_{a}.wav'
            with wave.open(str(path), 'wb') as out:
                out.setparams(src.getparams())
                # Whisper ignores <100ms. Pad only the final fractional second.
                out.writeframes(samples.ljust(RATE * 2, b'\0'))
            files.append((path, path.with_suffix('')))
    return files
