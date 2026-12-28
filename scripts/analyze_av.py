"""FFmpeg-based local analysis: silence, unwanted pauses, black/frozen frames, loudness, and scdet."""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio import run_monitored
from studio import (
    check,
    check_thermal_ram,
    display_size,
    file_fingerprint,
    first,
    heavy_lock,
    json_sha256,
    local,
    probe,
)


def _ensure_regular(file_arg):
    """Resolve media/<name> or a direct regular non-symlink local file."""
    p = Path(file_arg)
    if p.parent == Path('.') and (Path('media') / file_arg).exists():
        return local('media', file_arg)
    resolved = p.resolve()
    check(resolved.is_file() and not resolved.is_symlink(), f'Input must be a regular non-symlink file: {file_arg}')
    return resolved


def analyze_av(
    file_arg,
    job_name=None,
    pause_min=0.8,
    silence_db=-45.0,
    black_dur=0.15,
    freeze_dur=0.75,
    with_scdet=False,
    scdet_thresh=10.0,
    force=False,
    review_grid=None,
):
    """Run local FFmpeg A/V quality and pause diagnostics with cached JSON output."""
    src = _ensure_regular(file_arg)
    fp = file_fingerprint(src)

    job = job_name or re.sub(r'[^A-Za-z0-9_-]+', '_', src.stem)
    check(re.fullmatch('[A-Za-z0-9_-]+',job),'Use a simple job name')
    out_dir = Path('analysis') / job
    check(not out_dir.is_symlink(),'No linked job directories')
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_path = out_dir / 'av_analysis.json'

    params = {
        'pause_min': pause_min,
        'silence_db': silence_db,
        'black_dur': black_dur,
        'freeze_dur': freeze_dur,
        'with_scdet': with_scdet,
        'scdet_thresh': scdet_thresh,
    }
    sig = json_sha256({'source': fp, 'params': params})
    if not force and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text())
            if cached.get('cache_signature') == sig and cached.get('source') == fp and cached.get('params') == params:
                print(f'Reusing cached A/V analysis: {cache_path}', flush=True)
                return cached
        except (json.JSONDecodeError, OSError):
            pass

    _, threads = check_thermal_ram(min_mem_gib=1.5, min_disk_gib=12.0, out_dir='out', label='analyze_av')
    info = probe(src)
    v = first(info, 'video')
    a = first(info, 'audio')
    dur = float(info['format'].get('duration', 0.0))

    audio_stats = {'has_audio': a is not None, 'integrated_lufs': None, 'lra_lu': None, 'true_peak_dbfs': None, 'silences': [], 'unwanted_pauses': []}
    if a is not None:
        res_a = run_monitored([
            'ffmpeg', '-nostdin', '-hide_banner', '-threads', str(threads),
            '-protocol_whitelist', 'file', '-i', str(src), '-vn',
            '-af', f'ebur128=peak=true,silencedetect=n={silence_db}dB:d=0.35',
            '-f', 'null', '-',
        ], capture_output=True, text=True, check=True)
        stderr = res_a.stderr

        def _grab(pat):
            m = re.findall(pat, stderr)
            return float(m[-1]) if m else None

        audio_stats['integrated_lufs'] = _grab(r'Integrated loudness:\s*\n\s*I:\s*([0-9.-]+)\s*LUFS')
        audio_stats['lra_lu'] = _grab(r'Loudness range:\s*\n\s*LRA:\s*([0-9.-]+)\s*LU')
        audio_stats['true_peak_dbfs'] = _grab(r'True peak:\s*\n\s*Peak:\s*([0-9.-]+)\s*dBFS')

        silences = []
        cur_start = None
        for line in stderr.splitlines():
            ms = re.search(r'silence_start:\s*([0-9.-]+)', line)
            if ms:
                cur_start = max(0.0, float(ms.group(1)))
            me = re.search(r'silence_end:\s*([0-9.-]+)\s*\|\s*silence_duration:\s*([0-9.-]+)', line)
            if me:
                s0 = cur_start if cur_start is not None else 0.0
                s1 = float(me.group(1))
                sd = float(me.group(2))
                silences.append({'start': round(s0, 3), 'end': round(s1, 3), 'duration': round(sd, 3)})
                cur_start = None
        if cur_start is not None and dur > cur_start:
            silences.append({'start': round(cur_start, 3), 'end': round(dur, 3), 'duration': round(dur - cur_start, 3)})

        audio_stats['silences'] = silences
        audio_stats['unwanted_pauses'] = [
            {
                **item,
                'suggested_trim_start': round(item['start'] + 0.15, 3),
                'suggested_trim_end': round(item['end'] - 0.15, 3),
                'reason': f"Pause >= {pause_min}s; trim middle keeping ~0.15s natural breath",
            }
            for item in silences
            if item['duration'] >= pause_min and item['duration'] > 0.35
        ]

    video_stats = {'has_video': v is not None, 'black_frames': [], 'frozen_frames': [], 'scdet_cuts': []}
    if v is not None:
        dw, dh, rot = display_size(v)
        video_stats['display_size'] = [dw, dh]
        video_stats['rotation'] = rot
        vf_parts = []
        if dw * dh > 640 * 360:
            vf_parts.append('scale=640:-2')
        vf_parts.append(f'blackdetect=d={black_dur}:pix_th=0.10')
        vf_parts.append(f'freezedetect=n=0.003:d={freeze_dur}')
        if with_scdet:
            vf_parts.append(f'scdet=threshold={scdet_thresh}')

        output = ['-f', 'null', '-']
        if review_grid:
            vf_parts.append(review_grid[0])
            output = review_grid[1]
        res_v = run_monitored([
            'ffmpeg', '-nostdin', '-hide_banner', '-threads', str(threads),
            '-filter_threads', '1', '-protocol_whitelist', 'file', '-i', str(src), '-an',
            '-map', '0:v:0', '-vf', ','.join(vf_parts), *output,
        ], capture_output=True, text=True, check=True)

        for line in res_v.stderr.splitlines():
            mb = re.search(r'black_start:([0-9.-]+)\s+black_end:([0-9.-]+)\s+black_duration:([0-9.-]+)', line)
            if mb:
                video_stats['black_frames'].append({
                    'start': round(float(mb.group(1)), 3),
                    'end': round(float(mb.group(2)), 3),
                    'duration': round(float(mb.group(3)), 3),
                })
            mf = re.search(r'lavfi\.freezedetect\.freeze_(start|end|duration):\s*([0-9.-]+)', line)
            if mf:
                kind, val = mf.group(1), round(float(mf.group(2)), 3)
                if kind == 'start':
                    video_stats['frozen_frames'].append({'start': val})
                elif video_stats['frozen_frames']:
                    video_stats['frozen_frames'][-1][kind] = val
            msc = re.search(r'lavfi\.scd\.score:\s*([0-9.-]+),\s*lavfi\.scd\.time:\s*([0-9.-]+)', line)
            if msc:
                video_stats['scdet_cuts'].append({
                    'time': round(float(msc.group(2)), 3),
                    'score': round(float(msc.group(1)), 2),
                })

    result = {
        'cache_signature': sig,
        'source': fp,
        'duration': round(dur, 3),
        'params': params,
        'audio': audio_stats,
        'video': video_stats,
    }
    tmp = cache_path.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    tmp.replace(cache_path)
    print(f'A/V analysis saved: {cache_path}', flush=True)
    return result


def main():
    """CLI entrypoint for FFmpeg A/V silence, black, freeze, loudness, and scdet checks."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('file', help='Filename in media/ or local path')
    ap.add_argument('--job', help='Job folder name under analysis/')
    ap.add_argument('--pause-min', type=float, default=0.8, help='Flag pauses >= seconds (default: 0.8)')
    ap.add_argument('--silence-db', type=float, default=-45.0)
    ap.add_argument('--with-scdet', action='store_true', help='Also run FFmpeg scdet scene cut detection')
    ap.add_argument('--scdet-thresh', type=float, default=10.0)
    ap.add_argument('--force', action='store_true', help='Ignore cached av_analysis.json')
    a = ap.parse_args()
    from scripts.approval import tool
    tool('analyze_av')

    with heavy_lock():
        os.nice(10)
        res = analyze_av(
            a.file, job_name=a.job, pause_min=a.pause_min,
            silence_db=a.silence_db, with_scdet=a.with_scdet,
            scdet_thresh=a.scdet_thresh, force=a.force,
        )
    print(json.dumps({
        'duration': res['duration'],
        'integrated_lufs': res['audio']['integrated_lufs'],
        'unwanted_pauses': len(res['audio']['unwanted_pauses']),
        'black_frames': len(res['video']['black_frames']),
        'frozen_frames': len(res['video']['frozen_frames']),
        'scdet_cuts': len(res['video']['scdet_cuts']),
    }, indent=2))


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Stopped: interrupted by user')
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit('Stopped: ' + str(exc))
