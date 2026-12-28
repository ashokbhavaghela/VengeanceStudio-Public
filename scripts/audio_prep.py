"""Local audio measurement, two-pass EBU R128 normalization, and music ducking."""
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
from studio import check, cleanup_stale_partial, first, heavy_lock, probe, resource


def _require_input(path_str):
    """Validate that an input media path exists as a regular file."""
    p = Path(path_str).resolve()
    check(p.is_file() and not p.is_symlink(), f'Input must be a regular file: {path_str}')
    return p


def _require_new_output(path_str):
    """Validate that the output path does not already exist."""
    p = Path(path_str).resolve()
    check(not p.exists(), f'Output exists (use a new versioned name): {p}')
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def measure_audio(path_str):
    """Measure EBU R128 loudness, true peak, and silence intervals without altering files."""
    p = _require_input(path_str)
    info = probe(p)
    check(first(info, 'audio') is not None, 'No audio stream found')
    cmd = [
        'ffmpeg', '-nostdin', '-hide_banner', '-threads', '2',
        '-protocol_whitelist', 'file', '-i', str(p), '-vn',
        '-af', 'ebur128=peak=true,silencedetect=n=-50dB:d=0.4',
        '-f', 'null', '-',
    ]
    res = run_monitored(cmd, capture_output=True, text=True, check=True)
    stderr = res.stderr

    def _grab(pattern):
        m = re.findall(pattern, stderr)
        return float(m[-1]) if m else None

    silences = []
    cur_start = None
    for line in stderr.splitlines():
        m_start = re.search(r'silence_start:\s*([0-9.-]+)', line)
        if m_start:
            cur_start = float(m_start.group(1))
        m_end = re.search(r'silence_end:\s*([0-9.-]+)\s*\|\s*silence_duration:\s*([0-9.-]+)', line)
        if m_end:
            silences.append({
                'start': cur_start if cur_start is not None else 0.0,
                'end': float(m_end.group(1)),
                'duration': float(m_end.group(2)),
            })
            cur_start = None

    return {
        'file': str(p),
        'integrated_lufs': _grab(r'Integrated loudness:\s*\n\s*I:\s*([0-9.-]+)\s*LUFS'),
        'lra_lu': _grab(r'Loudness range:\s*\n\s*LRA:\s*([0-9.-]+)\s*LU'),
        'true_peak_dbfs': _grab(r'True peak:\s*\n\s*Peak:\s*([0-9.-]+)\s*dBFS'),
        'silence_intervals': silences,
    }


def _extract_loudnorm_stats(stderr):
    """Parse JSON stats printed by FFmpeg's loudnorm pass-1 filter."""
    match = re.findall(r'\{[^{}]*"input_i"[^{}]*\}', stderr, re.DOTALL)
    check(bool(match), 'Failed to parse loudnorm pass-1 statistics')
    return json.loads(match[-1])


def _audio_codec_args(out_path):
    """Pick clean audio encoding args matching output file extension."""
    ext = out_path.suffix.lower()
    if ext == '.wav':
        return ['-c:a', 'pcm_s16le', '-ar', '48000', '-ac', '2']
    return ['-c:a', 'aac', '-ar', '48000', '-ac', '2', '-b:a', '192k']


def clean_audio(in_path, out_path, target=-16.0, tp=-1.0, lra=11.0, denoise=False, highpass_hz=0):
    """Normalize audio using two-pass EBU R128 loudnorm with optional highpass/denoise."""
    src = _require_input(in_path)
    dest = _require_new_output(out_path)
    mem, disk = resource(str(dest.parent))
    check(mem >= 1.5 and disk > 12, 'Low memory or disk space')

    info = probe(src)
    has_video = first(info, 'video') is not None
    check(first(info, 'audio') is not None, 'No audio stream found')

    pre = ['aresample=48000', 'aformat=sample_fmts=fltp:channel_layouts=stereo']
    if highpass_hz > 0:
        pre.append(f'highpass=f={int(highpass_hz)}')
    if denoise:
        pre.append('afftdn=nf=-25')
    pre_chain = ','.join(pre)

    pass1_af = f'{pre_chain},loudnorm=I={target}:TP={tp}:LRA={lra}:print_format=json'
    p1 = run_monitored([
        'ffmpeg', '-nostdin', '-hide_banner', '-threads', '2', '-protocol_whitelist', 'file',
        '-i', str(src), '-vn', '-af', pass1_af, '-f', 'null', '-',
    ], capture_output=True, text=True, check=True)
    stats = _extract_loudnorm_stats(p1.stderr)

    pass2_af = (
        f"{pre_chain},loudnorm=I={target}:TP={tp}:LRA={lra}:"
        f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
        f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
        f"offset={stats['target_offset']}:linear=true"
    )

    tmp = dest.with_name(f'.partial_{dest.name}')
    cleanup_stale_partial(tmp)
    try:
        cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n', '-threads', '2', '-protocol_whitelist', 'file', '-i', str(src)]
        if has_video and dest.suffix.lower() in ('.mp4', '.mov', '.mkv'):
            cmd += ['-map', '0:v:0', '-c:v', 'copy', '-map', '0:a:0', '-af', pass2_af]
        else:
            cmd += ['-vn', '-af', pass2_af]
        cmd += [*_audio_codec_args(dest)]
        if dest.suffix.lower() == '.mp4':
            cmd += ['-movflags', '+faststart']
        cmd.append(str(tmp))
        run_monitored(cmd, check=True)
        run_monitored(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '2', '-i', str(tmp), '-f', 'null', '-'], check=True)
        os.link(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()

    after = measure_audio(str(dest))
    print(json.dumps({'output': str(dest), 'before': stats, 'after': after}, indent=2, ensure_ascii=False))


def duck_mix(voice_path, music_path, out_path, music_db=-18.0, target=-16.0):
    """Mix voice and background music using sidechain ducking and loudness normalization."""
    v_src = _require_input(voice_path)
    m_src = _require_input(music_path)
    dest = _require_new_output(out_path)
    mem, disk = resource(str(dest.parent))
    check(mem >= 1.5 and disk > 12, 'Low memory or disk space')

    v_info = probe(v_src)
    check(first(v_info, 'audio') is not None, 'Voice input has no audio stream')
    check(first(probe(m_src), 'audio') is not None, 'Music input has no audio stream')
    has_video = first(v_info, 'video') is not None
    dur = float(v_info['format']['duration'])

    fade_st = max(0.0, dur - 0.6)
    fc = (
        '[0:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asplit=2[v_main][v_sc];'
        f'[1:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,'
        f'volume={music_db}dB,atrim=duration={dur},afade=t=out:st={fade_st:.3f}:d=0.6[m_base];'
        '[m_base][v_sc]sidechaincompress=threshold=0.02:ratio=6:attack=20:release=350[m_ducked];'
        f'[v_main][m_ducked]amix=inputs=2:duration=first:normalize=0,loudnorm=I={target}:TP=-1.0:LRA=11[aout]'
    )

    tmp = dest.with_name(f'.partial_{dest.name}')
    cleanup_stale_partial(tmp)
    try:
        cmd = [
            'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n', '-threads', '2',
            '-protocol_whitelist', 'file', '-i', str(v_src),
            '-stream_loop', '-1', '-protocol_whitelist', 'file', '-i', str(m_src),
            '-filter_complex', fc,
        ]
        if has_video and dest.suffix.lower() in ('.mp4', '.mov', '.mkv'):
            cmd += ['-map', '0:v:0', '-c:v', 'copy']
        cmd += ['-map', '[aout]', *_audio_codec_args(dest)]
        if dest.suffix.lower() == '.mp4':
            cmd += ['-movflags', '+faststart']
        cmd.append(str(tmp))
        run_monitored(cmd, check=True)
        run_monitored(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '2', '-i', str(tmp), '-f', 'null', '-'], check=True)
        os.link(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()

    print(json.dumps({'output': str(dest), 'measured': measure_audio(str(dest))}, indent=2, ensure_ascii=False))


def main():
    """CLI entrypoint for audio measurement, two-pass cleaning, and music ducking."""
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_m = sub.add_parser('measure', help='Measure EBU R128 loudness and silences')
    p_m.add_argument('input')

    p_c = sub.add_parser('clean', help='Two-pass loudnorm with optional highpass/denoise')
    p_c.add_argument('input')
    p_c.add_argument('output')
    p_c.add_argument('--target', type=float, default=-16.0)
    p_c.add_argument('--tp', type=float, default=-1.0)
    p_c.add_argument('--lra', type=float, default=11.0)
    p_c.add_argument('--denoise', action='store_true')
    p_c.add_argument('--highpass', type=int, default=0)

    p_d = sub.add_parser('duck', help='Duck background music under speech')
    p_d.add_argument('voice')
    p_d.add_argument('music')
    p_d.add_argument('output')
    p_d.add_argument('--music-db', type=float, default=-18.0)
    p_d.add_argument('--target', type=float, default=-16.0)

    a = ap.parse_args()
    from scripts.approval import tool
    tool('audio_prep')
    with heavy_lock():
        os.nice(10)
        if a.cmd == 'measure':
            print(json.dumps(measure_audio(a.input), indent=2, ensure_ascii=False))
        elif a.cmd == 'clean':
            clean_audio(a.input, a.output, a.target, a.tp, a.lra, a.denoise, a.highpass)
        else:
            duck_mix(a.voice, a.music, a.output, a.music_db, a.target)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Stopped: interrupted by user')
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit('Stopped: ' + str(exc))
