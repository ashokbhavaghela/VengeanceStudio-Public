"""Local review material for the active agent. No recognition, upload or review claims."""
import math
from pathlib import Path
import re
import tempfile
import wave

from scripts import style
from scripts.analyze_av import analyze_av
from scripts.speech_audio import RATE
from studio import check, check_thermal_ram, file_fingerprint, json_sha256, run_monitored

TILES = 16
VERSION = 1


def windows(duration):
    """One-second source clock, first five seconds, then fifteen. Keep quiet time."""
    check(math.isfinite(duration) and duration > 0, 'Invalid audio duration')
    start = 0
    while start < duration:
        end = min(duration, start + (15 if start else 5))
        yield dict(start=start, end=end, play_from=max(0, start-1), play_to=min(duration, end+1))
        start = end


def audio_parts(path, folder, duration):
    # A single decode, including the original offset. Do not trim at quiet pauses.
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        pcm = Path(scratch)/'source.wav'
        run_monitored(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n', '-threads', '1',
                       '-filter_threads', '1', '-protocol_whitelist', 'file', '-i', str(path),
                       '-map', '0:a:0', '-vn', '-af', 'aresample=16000:async=1:first_pts=0',
                       '-ac', '1', '-ar', str(RATE), '-c:a', 'pcm_s16le', str(pcm)], check=True)
        with wave.open(str(pcm), 'rb') as src:
            total = src.getnframes()
            check(total and (src.getframerate(), src.getsampwidth(), src.getnchannels()) ==
                  (RATE, 2, 1), 'Invalid listening track')
            # A stream can end before its video. Record the real end, never pad missing speech.
            rows = []
            for i, row in enumerate(windows(duration)):
                a, b = round(row['play_from']*RATE), round(row['play_to']*RATE)
                check(a < total and round(row['start']*RATE) < total, 'Audio ends before review window')
                src.setpos(a)
                data = src.readframes(b-a)
                check(len(data) == 2*(min(b,total)-a), 'Incomplete listening track')
                name = f'listen_{i:05}.wav'
                with wave.open(str(folder/name), 'wb') as out:
                    out.setparams((1, 2, RATE, 0, 'NONE', ''))
                    out.writeframes(data)
                rows.append(dict(row, file=name, play_to=min(row['play_to'], total/RATE)))
            return rows, total/RATE


def grid_output(folder, vertical):
    # Capture timestamps before tile changes the frame rate. Only generated safe paths here.
    check(re.fullmatch(r'[a-zA-Z0-9_./-]+', str(folder)), 'Unsafe review folder')
    w, h = (180, 320) if vertical else (320, 180)
    vf = ('settb=AVTB,setpts=PTS-STARTPTS,metadata=mode=add:key=review:value=1,'
          f'metadata=mode=print:key=review:file={folder}/clock.txt,'
          f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,'
          f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,'
          "drawtext=text='%{n}':x=2:y=2:fontsize=13:fontcolor=white:box=1:boxcolor=black@0.65,"
          'tile=4x4')
    return vf, ['-fps_mode', 'passthrough', '-threads', '1', '-q:v', '4',
                '-start_number', '0', str(folder/'frames_%05d.jpg')]


def read_clock(folder):
    times = []
    with (folder/'clock.txt').open() as stream:
        for line in stream:
            if line.startswith('frame:'):
                match = re.match(r'frame:\s*(\d+)\s+pts:\s*(-?\d+)', line)
                check(match and int(match[1]) == len(times), 'Incomplete frame sequence')
                t = int(match[2])/1_000_000
                check(t > times[-1] if times else t == 0, 'Invalid frame time')
                times.append(t)
    check(times, 'No frames decoded')
    return times


def inventory(folder, frames, parts):
    names = [f'frames_{i:05}.jpg' for i in range(math.ceil(frames/TILES))]
    names.extend(f'listen_{i:05}.wav' for i in range(len(parts)))
    check(len(list(folder.glob('frames_*.jpg'))) == math.ceil(frames/TILES), 'Grid count mismatch')
    items = []
    for name in names:
        fp = file_fingerprint(folder/name, force_full=True)
        check(0 < fp['size'] < 6_000_000, 'Invalid review file size')
        items.append([name, fp['size'], fp['digest']])
    return json_sha256(items)


def review_folder(fp, reference):
    cache = style.folder(Path('analysis'), 'prompt_' + fp['digest'][:24])
    return style.folder(cache, f'agent_v{VERSION}_' + json_sha256([fp, bool(reference)])[:16])


def validate(folder, fp, times, duration):
    from scripts.story_prompt import load
    check(not folder.is_symlink(), 'Linked review folder')
    doc = load(folder, 'index.json')
    check(doc['source'] == fp and doc['version'] == VERSION and doc['frames'] == len(times)
          and doc['clock'] == json_sha256(times) and doc['duration'] == duration
          and doc['digest'] == inventory(folder, len(times), doc['audio']),
          'Review material changed')
    if doc['audio']:
        expected = []
        for i, row in enumerate(windows(duration)):
            expected.append(dict(row, file=f'listen_{i:05}.wav',
                                 play_to=min(row['play_to'],doc['decoded_seconds'])))
        check(doc['audio'] == expected, 'Audio window mismatch')
    return doc


def prepare_source(path, fp, video=None, reference=None):
    """Cache one source at a time. On a cold scan share the video decode with scdet."""
    from scripts.local_review import frame_times
    key = 'prompt_' + fp['digest'][:24]
    cache = style.folder(Path('analysis'), key)
    cache.mkdir(exist_ok=True)
    folder = review_folder(fp, reference)
    for name in ('av_analysis.json', 'av_analysis.json.tmp', 'frame_seconds.json'):
        check(not (cache/name).is_symlink(), 'Linked analysis')
    row = dict(fingerprint=fp, review_index=str(folder/'index.json'))
    if reference:
        row['reference'] = reference
    else:
        row.update(video=video, analysis=str(cache/'av_analysis.json'))
    if video:
        row['frames'] = str(cache/'frame_seconds.json')
    ready = folder.exists()
    with tempfile.TemporaryDirectory(dir=cache) as scratch:
        tmp = Path(scratch)
        grid = grid_output(tmp, video['layout'] == 'vertical') if video and not ready else None
        if reference:
            audio, duration = reference['audio'], reference['duration']
        else:
            av = analyze_av(str(path), job_name=key, with_scdet=True, review_grid=grid)
            audio, duration = av['audio']['has_audio'], av['duration']
        times = []
        if video and not ready:
            if not (tmp/'clock.txt').exists():  # A/V report predates the review grids.
                _, threads = check_thermal_ram(label='frame review')
                run_monitored(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n',
                               '-threads', str(threads), '-filter_threads', '1',
                               '-protocol_whitelist', 'file', '-i', str(path), '-map', '0:v:0',
                               '-an', '-vf', grid[0], *grid[1]], check=True)
            times = read_clock(tmp)
            index = cache/'frame_seconds.json'
            check(file_fingerprint(path) == fp, 'Changed while indexing')
            if not index.exists():
                style.save(index, dict(digest=fp['digest'], seconds=times))
            else:
                pts = frame_times(cache, fp)
                check(len(pts) == len(times) and all(abs(a-b) < .000002 for a,b in zip(pts,times)),
                      'Review frames differ from original index')
                times = pts
        elif video:
            times = frame_times(cache, fp)
        if ready:
            validate(folder, fp, times, duration)
            return row
        parts, decoded = [], None
        if audio:
            check_thermal_ram(label='agent audio', min_disk_gib=12 + duration*RATE*5/2**30)
            parts, decoded = audio_parts(path, tmp, duration)
        check(file_fingerprint(path) == fp, 'Source changed during review preparation')
        style.save(tmp/'index.json', dict(version=VERSION, source=fp, duration=duration,
                   frames=len(times), tiles=TILES, clock=json_sha256(times), audio=parts,
                   decoded_seconds=decoded, second_step=1, digest=inventory(tmp, len(times), parts)))
        check(not folder.exists() and not folder.is_symlink(), 'Review destination changed')
        tmp.rename(folder)
    return row
