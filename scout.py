"""Make a timestamped 3x3 review grid or a low-resolution muted proxy of a source range."""
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

from studio import run_monitored, thermal_checkpoint
from studio import check, cleanup_stale_partial, display_size, first, heavy_lock, local, probe, resource


def _grid_tile_dims(video_stream):
    """Pick landscape (360x208) or portrait (208x360) tile size from display aspect."""
    dw, dh, _ = display_size(video_stream)
    return (208, 360) if dh > dw else (360, 208)


def make_grid(p, video_stream, out_dir, label, start, seconds):
    """Sample 9 timestamped frames across [start, start+seconds] into a 3x3 JPEG grid."""
    dest = Path(out_dir) / f'{label}.jpg'
    check(not dest.exists(), 'Choose new label; grid output already exists')
    tw, th = _grid_tile_dims(video_stream)
    scale = (
        f'scale={tw}:{th}:force_original_aspect_ratio=decrease:force_divisible_by=2,'
        f'pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2'
    )
    base = [
        'ffmpeg', '-v', 'error', '-nostdin', '-xerror', '-n',
        '-threads', '2', '-filter_threads', '1', '-protocol_whitelist', 'file',
    ]
    frames = []
    for i in range(9):
        t = start + seconds * (i + 0.5) / 9
        vf = scale + f",drawtext=text='{t:.2f} s':x=6:y=6:fontsize=16:fontcolor=white:box=1:boxcolor=black@0.7"
        thermal_checkpoint()
        buf = run_monitored(
            base + ['-ss', str(t), '-i', str(p), '-map', '0:v:0', '-vf', vf, '-frames:v', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1'], check=True, capture_output=True
        ).stdout
        check(len(buf) == tw * th * 3, 'Missing sample. Shorten range.')
        frames.append(buf)
    cmd = [
        'ffmpeg', '-v', 'error', '-nostdin', '-n', '-filter_threads', '1',
        '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{tw}x{th}', '-i', 'pipe:0',
        '-vf', 'tile=3x3', '-frames:v', '1', '-q:v', '3', str(dest),
    ]
    run_monitored(cmd, input=b''.join(frames), check=True)
    print('Grid saved:', dest, f'{tw*3}x{th*3}')


def make_proxy(p, out_dir, label, start, seconds, hw='cpu'):
    """Render a muted 15 fps <=640px proxy clip for local review."""
    dest = Path(out_dir) / f'{label}.mp4'
    check(not dest.exists(), 'Choose new label; proxy output already exists')
    tmp = dest.with_suffix('.partial.mp4')

    def _run(use_vaapi):
        cleanup_stale_partial(tmp)
        args = [
            'ffmpeg', '-v', 'error', '-nostdin', '-xerror', '-n',
            '-threads', '2', '-filter_threads', '1', '-protocol_whitelist', 'file',
        ]
        vf = 'fps=15,scale=640:640:force_original_aspect_ratio=decrease:force_divisible_by=2,format=yuv420p'
        if use_vaapi:
            args += ['-init_hw_device', 'vaapi=va:/dev/dri/renderD128', '-filter_hw_device', 'va']
            vf += ',format=nv12,hwupload'
            v_enc = ['-c:v', 'h264_vaapi', '-qp', '27']
        else:
            v_enc = ['-c:v', 'libx264', '-threads', '2', '-preset', 'veryfast', '-crf', '27']
        args += [
            '-ss', str(start), '-t', str(seconds), '-i', str(p),
            '-map', '0:v:0', '-an', '-vf', vf,
            '-map_metadata', '-1', '-map_chapters', '-1',
            *v_enc, str(tmp),
        ]
        run_monitored(args, check=True)

    use_vaapi = hw == 'vaapi' or (hw == 'auto' and Path('/dev/dri/renderD128').exists())
    try:
        try:
            _run(use_vaapi)
        except subprocess.CalledProcessError:
            if not use_vaapi or hw == 'vaapi':
                raise
            print('Warning: VAAPI proxy failed; falling back to CPU libx264.', file=sys.stderr, flush=True)
            cleanup_stale_partial(tmp)
            _run(False)
        check(abs(float(probe(tmp)['format']['duration']) - seconds) < 0.2, 'Incomplete proxy')
        os.link(tmp, dest)
        print('Proxy saved:', dest)
    finally:
        if tmp.exists():
            tmp.unlink()


def main():
    """CLI entrypoint for grid and proxy generation."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mode', choices=['grid', 'proxy'])
    ap.add_argument('file')
    ap.add_argument('label', help='unique output label')
    ap.add_argument('start', type=float)
    ap.add_argument('seconds', type=float)
    ap.add_argument('--hw', choices=['cpu', 'vaapi', 'auto'], default='cpu', help='Proxy encoder backend (default: cpu)')
    ap.add_argument('--out-dir', default='out', help='Output directory (default: out)')
    a = ap.parse_args()
    from scripts.approval import tool
    tool('scout')

    for f in ('media', 'out'):
        check(not Path(f).is_symlink(), 'No directory links')
        Path(f).mkdir(exist_ok=True)
    out_dir = Path(a.out_dir)
    check(not out_dir.is_symlink(), 'No directory links')
    out_dir.mkdir(parents=True, exist_ok=True)

    with heavy_lock():
        os.nice(10)

        check(re.fullmatch('[A-Za-z0-9_-]+', a.label), 'Use a simple label')
        p = local('media', a.file)
        info = probe(p)
        v = first(info, 'video')
        check(v and not v.get('disposition', {}).get('attached_pic'), 'Check video stream')
        check(v.get('color_transfer') not in ('smpte2084', 'arib-std-b67') and '2020' not in str(v.get('color_primaries')), 'Use HDR-aware preview')
        dw, dh, _ = display_size(v)
        check(dw * dh <= 4096 * 2160, 'Use a dedicated workflow above 4K')
        check(1 <= a.seconds <= 600 and a.start >= 0 and a.start + a.seconds <= float(info['format']['duration']) + 0.01, 'Choose a valid 1–600 second window')
        m, d = resource(a.out_dir)
        check(m >= 1.5 and d > 12, 'Low resources')

        from scripts import cleanup
        owner = re.fullmatch(rf'([A-Za-z0-9_-]+)_{a.mode}(?:_\w+)?', a.label)
        if owner:
            started = cleanup.begin(owner[1])
        if a.mode == 'grid':
            make_grid(p, v, a.out_dir, a.label, a.start, a.seconds)
        else:
            make_proxy(p, a.out_dir, a.label, a.start, a.seconds, hw=a.hw)
        if owner:
            suffix = '.jpg' if a.mode == 'grid' else '.mp4'
            cleanup.record(owner[1], started, [out_dir / (a.label + suffix)])


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Stopped: interrupted by user')
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit('Stopped: ' + str(exc))
