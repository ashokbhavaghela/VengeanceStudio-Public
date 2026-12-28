"""Local, SDR rough-cut and delivery helper. Run with --help. No downloads."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from scripts import thermal
from scripts.thermal import CoolingTimeout, ThermalStop
from scripts.decision_panel import single_window, check_open
from scripts.performance import preview_size, source_probe, tracked, x264_settings, timed

R = Path(__file__).resolve().parent
os.chdir(R)

VENV_PYTHON = R / '.venv' / 'bin' / 'python'
WHISPER_CLI = R / 'tools' / 'whisper.cpp' / 'build' / 'bin' / 'whisper-cli'
WHISPER_MODEL = R / 'tools' / 'models' / 'ggml-small-q5_1.bin'
YUNET_MODEL = R / 'tools' / 'models' / 'face_detection_yunet_2023mar.onnx'

FULL_HASH_LIMIT = 128 * 1024 * 1024
SAMPLE_BYTES = 2 * 1024 * 1024

ALLOWED_JOB_KEYS = {'layout', 'fps', 'shots', 'captions', 'caption_style'}
ALLOWED_SHOT_KEYS = {'file', 'start', 'end', 'fit', 'x', 'y'}
ALLOWED_PIX_FMTS = {'yuv420p', 'yuvj420p', 'nv12'}
ALLOWED_TRANSFERS = {None, 'unknown', 'bt709', 'smpte170m', 'iec61966-2-1'}
FPS_RATIONAL = {
    24: '24',
    25: '25',
    30: '30',
    50: '50',
    60: '60',
    '24': '24',
    '25': '25',
    '30': '30',
    '50': '50',
    '60': '60',
    23.976: '24000/1001',
    29.97: '30000/1001',
    59.94: '60000/1001',
    '24000/1001': '24000/1001',
    '30000/1001': '30000/1001',
    '60000/1001': '60000/1001',
}
LAYOUT_DIMS = {
    'vertical': (1080, 1920),
    'wide': (1920, 1080),
    'square': (1080, 1080),
    'feed': (1080, 1350),
}


def check(ok, why):
    """Raise ValueError with a concise reason when validation fails."""
    if not ok:
        raise ValueError(why)


def _read_meminfo():
    """Return memory and swap availability in GiB from /proc/meminfo."""
    info = {}
    for line in Path('/proc/meminfo').read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2:
            info[parts[0].rstrip(':')] = int(parts[1]) / 1048576.0
    return {
        'mem_avail_gib': info.get('MemAvailable', 0.0),
        'swap_free_gib': info.get('SwapFree', 0.0),
        'swap_total_gib': info.get('SwapTotal', 0.0),
    }


def _read_cpu_temp():
    """Return highest x86 package/core temperature in Celsius, or None."""
    temps = []
    for zone in Path('/sys/class/thermal').glob('thermal_zone*'):
        try:
            ztype = (zone / 'type').read_text().strip()
            if 'pkg' in ztype or 'cpu' in ztype.lower() or 'x86' in ztype:
                temps.append(int((zone / 'temp').read_text().strip()) / 1000.0)
        except (OSError, ValueError):
            continue
    # Package and core sensor indices can change at boot. Use the hottest reading.
    for hw in Path('/sys/class/hwmon').glob('hwmon*'):
        try:
            if (hw / 'name').read_text().strip() not in ('coretemp', 'k10temp', 'zenpower'):
                continue
        except OSError:
            continue
        for sensor in hw.glob('temp*_input'):
            try:
                temps.append(int(sensor.read_text().strip()) / 1000.0)
            except (OSError, ValueError):
                continue
    return max(temps) if temps else None


def _read_ac_online():
    """Return True if AC power is connected, False if on battery, or None."""
    for ac in Path('/sys/class/power_supply').glob('AC*/online'):
        try:
            return ac.read_text().strip() == '1'
        except OSError:
            continue
    return None


def system_health(out_dir='out'):
    """Collect RAM, swap, disk, CPU temperature, and AC power telemetry."""
    mem = _read_meminfo()
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    disk = shutil.disk_usage(target).free / (2 ** 30)
    return {
        **mem,
        'disk_free_gib': disk,
        'cpu_temp_c': _read_cpu_temp(),
        'ac_online': _read_ac_online(),
    }


def check_thermal_ram(min_mem_gib=1.8, min_disk_gib=12.0, out_dir='out', label='task'):
    """Verify RAM, disk, and CPU temperature; return (health, recommended_threads)."""
    health = system_health(out_dir)
    check(
        health['mem_avail_gib'] >= min_mem_gib and health['disk_free_gib'] > min_disk_gib,
        f"Stopping before {label}: low RAM ({health['mem_avail_gib']:.2f} GiB) or disk ({health['disk_free_gib']:.2f} GiB)",
    )
    temp = thermal.temperature(health['cpu_temp_c'])
    while temp >= thermal.PAUSE:
        thermal.guard.cool(temp, _read_cpu_temp, check_open, label)
        health = system_health(out_dir)
        check(health['mem_avail_gib'] >= min_mem_gib and health['disk_free_gib'] > min_disk_gib,
              'Low resources after cooldown')
        temp = thermal.temperature(health['cpu_temp_c'])
    threads = 1 if thermal.guard.rest(temp) or health['swap_free_gib'] < 0.30 else 2
    return health, threads


@contextlib.contextmanager
def heavy_lock():
    """Ensure only one heavy FFmpeg, Whisper, or analysis process runs at a time."""
    out_path = Path('out')
    check(not out_path.is_symlink(), 'No symlink directories')
    out_path.mkdir(exist_ok=True)
    fd = os.open('out/.render.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise OSError('Another heavy render, Whisper, or analysis job is already running') from exc
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def resource(out_dir='out'):
    """Print available RAM, swap, disk, and thermals; return (mem_gib, disk_gib)."""
    h = system_health(out_dir)
    temp_str = f"{h['cpu_temp_c']:.1f}°C" if h['cpu_temp_c'] is not None else 'N/A'
    ac_str = 'AC' if h['ac_online'] else ('Battery' if h['ac_online'] is False else 'Unknown')
    print(
        f"Available memory {h['mem_avail_gib']:.2f} GiB, "
        f"swap free {h['swap_free_gib']:.2f}/{h['swap_total_gib']:.2f} GiB, "
        f"disk {h['disk_free_gib']:.2f} GiB, CPU temp {temp_str}, power {ac_str}",
        flush=True,
    )
    return h['mem_avail_gib'], h['disk_free_gib']


def sha256_full(path):
    """Compute full SHA-256 hex digest of a regular file."""
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


@timed('હૅશ')
def file_fingerprint(path, force_full=False):
    """Build size, mtime_ns, and SHA-256 digest fingerprint for a regular file."""
    p = Path(path)
    check(p.is_file() and not p.is_symlink(), f'Expected regular non-symlink file: {p}')
    st = p.stat()
    size = st.st_size
    if force_full or size <= FULL_HASH_LIMIT:
        mode = 'full_sha256'
        digest = sha256_full(p)
    else:
        mode = 'sampled_sha256'
        h = hashlib.sha256(f'{size}:{st.st_mtime_ns}'.encode())
        with p.open('rb') as f:
            h.update(f.read(SAMPLE_BYTES))
            mid = max(0, (size // 2) - (SAMPLE_BYTES // 2))
            f.seek(mid)
            h.update(f.read(SAMPLE_BYTES))
            f.seek(max(0, size - SAMPLE_BYTES))
            h.update(f.read(SAMPLE_BYTES))
        digest = h.hexdigest()
    return {
        'name': p.name,
        'size': size,
        'mtime_ns': st.st_mtime_ns,
        'hash_mode': mode,
        'digest': digest,
    }


def json_sha256(obj):
    """Compute canonical SHA-256 hash of a JSON-serializable object."""
    payload = json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


@timed('ffprobe')
def probe(p):
    """Run ffprobe on a local regular file and return parsed JSON."""
    return json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-protocol_whitelist', 'file',
        '-show_streams', '-show_format', '-of', 'json', str(p),
    ]))


def local(folder, name):
    """Resolve a regular non-symlink file directly inside folder."""
    p = Path(folder) / name
    check(
        Path(name).name == name and p.is_file() and not p.is_symlink(),
        f'Use a regular file directly inside {folder} — {name}',
    )
    return p


def first(d, kind):
    """Return the first stream matching codec_type kind, or None."""
    return next((s for s in d['streams'] if s['codec_type'] == kind), None)


def display_size(video_stream):
    """Return (display_width, display_height, rotation_deg) accounting for display matrix."""
    w = int(video_stream['width'])
    h = int(video_stream['height'])
    rot = 0
    for sd in video_stream.get('side_data_list', []):
        if 'rotation' in sd:
            rot = int(round(float(sd['rotation'])))
            break
    if rot == 0 and 'rotate' in video_stream.get('tags', {}):
        rot = int(round(float(video_stream['tags']['rotate'])))
    if abs(rot) % 180 == 90:
        return h, w, rot
    return w, h, rot


def escape_filter_path(path_str):
    """Escape a filesystem path for use inside an FFmpeg filter argument."""
    for old, new in (
        ('\\', '\\\\'),
        (':', '\\:'),
        ("'", "\\'"),
        ('[', '\\['),
        (']', '\\]'),
        (',', '\\,'),
        (';', '\\;'),
    ):
        path_str = path_str.replace(old, new)
    return path_str


def parse_fps(fps_val):
    """Validate delivery fps and return (numeric_fps, ffmpeg_fps_expr)."""
    if isinstance(fps_val, bool):
        raise ValueError('fps cannot be boolean')
    if isinstance(fps_val, str):
        s = fps_val.strip()
        if s in FPS_RATIONAL:
            if '/' in s:
                num, den = s.split('/')
                return float(num) / float(den), s
            return float(s), s
        try:
            fps_val = float(s)
        except ValueError as exc:
            raise ValueError('Choose supported delivery fps (23.976, 24, 25, 29.97, 30, 50, 59.94, 60)') from exc
    if isinstance(fps_val, (int, float)):
        for key, expr in FPS_RATIONAL.items():
            if isinstance(key, (int, float)) and abs(float(fps_val) - float(key)) < 0.005:
                return float(key), expr
    raise ValueError('Choose supported delivery fps (23.976, 24, 25, 29.97, 30, 50, 59.94, 60)')


def detect_source_fps(video_stream):
    """Detect exact delivery fps from source stream preserving 24000/1001, 30000/1001, 60000/1001."""
    raw = video_stream.get('avg_frame_rate') or '0/0'
    if raw in ('0/0', '0/1', 'N/A', ''):
        raw = video_stream.get('r_frame_rate', '30/1')
    if raw in ('24000/1001', '30000/1001', '60000/1001'):
        return raw
    try:
        if '/' in str(raw):
            num, den = str(raw).split('/')
            val = float(num) / float(den)
        else:
            val = float(raw)
    except (ValueError, ZeroDivisionError):
        return 30
    for rational, target in (('24000/1001', 24000 / 1001), ('30000/1001', 30000 / 1001), ('60000/1001', 60000 / 1001)):
        if abs(val - target) < 0.015:
            return rational
    for whole in (24, 25, 30, 50, 60):
        if abs(val - whole) < 0.02:
            return whole
    best = min((24, 25, 30, 50, 60), key=lambda k: abs(k - val))
    return best


def subtitle_style(w, h, style_mode='outline'):
    """Return libass force_style string tuned for aspect ratio and platform safe zones."""
    ratio = w / float(h)
    if h > w and ratio < 0.7:
        size, margin_v, margin_lr = 10, 64, 18
    elif h > w:
        size, margin_v, margin_lr = 12, 36, 16
    elif h == w:
        size, margin_v, margin_lr = 13, 28, 16
    else:
        size, margin_v, margin_lr = 15, 24, 20

    if style_mode == 'box':
        return (
            f'FontName=Noto Sans Gujarati,FontSize={size},BorderStyle=3,'
            f'Outline=4,Shadow=0,BackColour=&H99000000,'
            f'MarginL={margin_lr},MarginR={margin_lr},MarginV={margin_v},Alignment=2'
        )
    check(style_mode == 'outline', 'caption_style must be outline or box')
    return (
        f'FontName=Noto Sans Gujarati,FontSize={size},Outline=1.5,Shadow=0.5,'
        f'MarginL={margin_lr},MarginR={margin_lr},MarginV={margin_v},Alignment=2'
    )


def cleanup_stale_partial(tmp):
    """Preserve interrupted renders and invalid chunks beside their original path."""
    check(not tmp.is_symlink(), f'Refusing linked partial: {tmp}')
    if tmp.exists():
        check(tmp.is_file(), f'Expected file: {tmp}')
        saved = tmp.with_name(f'{tmp.name}.recovered-{time.time_ns()}')
        os.link(tmp, saved)
        tmp.unlink()
        print(f'Previous work preserved at {saved}', flush=True)


def thermal_checkpoint():
    """Check CPU before launching a child and between in-process batches."""
    check_open()
    temp = thermal.temperature(_read_cpu_temp())
    if temp >= thermal.PAUSE:
        thermal.guard.cool(temp, _read_cpu_temp, check_open, 'Studio')


@contextlib.contextmanager
def processing_loop(label):
    """Throttle CPU-only loops without changing the caller's permanent affinity."""
    thermal_checkpoint()
    with thermal.rotating_worker(label) as rotation:
        next_check = time.monotonic() + thermal.POLL_SECONDS

        def tick():
            nonlocal next_check
            if time.monotonic() < next_check:
                return
            check_open()
            temp = thermal.temperature(_read_cpu_temp())
            rotation.observe(temp)
            if temp >= thermal.PAUSE:
                thermal.guard.cool(temp, _read_cpu_temp, check_open, label)
            else:
                rest = thermal.guard.rest(temp)
                if rest:
                    time.sleep(rest)
                    thermal_checkpoint()
            rotation.rotate()
            next_check = time.monotonic() + thermal.POLL_SECONDS

        yield tick


@timed('રેન્ડર')
def run_monitored(args, *, check=False, capture_output=False, interval=thermal.POLL_SECONDS,
                  timeout=None, **kwargs):
    """Suspend the same child during cooling. Never relaunch a render or replay approval."""
    thermal_checkpoint()
    label = Path(args[0]).name
    width = thermal.worker_width(args)
    rhythm = bool(width and label.startswith('python'))
    if rhythm:
        # Keep the rhythm worker and its PCM decoder in a private process group.
        label = 'rhythm'
        kwargs['process_group'] = 0
    if capture_output:
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    payload = kwargs.pop('input', None)
    if payload is not None:
        kwargs['stdin'] = subprocess.PIPE
    deadline = time.monotonic() + timeout if timeout is not None else None
    with subprocess.Popen(args, **kwargs) as child:
        def send(sig):
            if not rhythm:
                child.send_signal(sig)
                return
            try:
                os.killpg(child.pid, sig)
            except ProcessLookupError:
                pass

        try:
            rotation = thermal.CoreRotation(child, width, label) if width else None
            while True:
                try:
                    check_open()
                    if deadline is not None and time.monotonic() >= deadline:
                        raise ValueError(f'{Path(args[0]).name} timed out')
                    out, err = child.communicate(input=payload, timeout=interval)
                    break
                except subprocess.TimeoutExpired:
                    payload = None
                    if child.poll() is not None:
                        continue
                    temp = thermal.temperature(_read_cpu_temp())
                    if rotation:
                        rotation.observe(temp)
                    rest = thermal.guard.rest(temp)
                    warm = bool(rest)
                    # This machine has hit the thermal limit even with one ASR thread.
                    if label == 'whisper-cli':
                        rest = max(rest, thermal.POLL_SECONDS)
                    if temp < thermal.PAUSE and not rest:
                        if rotation:
                            rotation.rotate()
                        continue
                    paused = time.monotonic()
                    send(signal.SIGSTOP)
                    if temp < thermal.PAUSE:
                        time.sleep(rest)
                        temp = thermal.temperature(_read_cpu_temp())
                        if rotation:
                            rotation.observe(temp)
                    if temp >= thermal.PAUSE:
                        thermal.guard.cool(temp, _read_cpu_temp, check_open, label)
                    check_open()
                    if rotation:
                        rotation.rotate(warm=warm or temp >= thermal.SLOW)
                    send(signal.SIGCONT)
                    if deadline is not None:
                        deadline += time.monotonic() - paused
        except BaseException:
            if rhythm:
                send(signal.SIGKILL)
            else:
                child.kill()
            child.wait()
            raise
        result = subprocess.CompletedProcess(args, child.returncode, out, err)
        if check:
            result.check_returncode()
        return result


def test_vaapi():
    """Verify VAAPI device access and H.264 hardware encode with a 0.2s null render."""
    node = Path('/dev/dri/renderD128')
    if not node.exists():
        return False, 'No /dev/dri/renderD128'
    cmd = [
        'ffmpeg', '-nostdin', '-v', 'error', '-vaapi_device', str(node),
        '-f', 'lavfi', '-i', 'color=c=black:s=640x360:d=0.2',
        '-vf', 'format=nv12,hwupload', '-c:v', 'h264_vaapi', '-f', 'null', '-',
    ]
    res = run_monitored(cmd, capture_output=True, text=True)
    if res.returncode == 0:
        return True, 'h264_vaapi OK'
    return False, (res.stderr.strip() or 'VAAPI test failed')


def _build_shot_filters(shots, w, h, fps_expr, preview=False):
    """Inspect all shots and build FFmpeg input args, filter expressions, and metadata."""
    in_args = []
    filters = []
    links = ''
    total = 0.0
    needs_pc_to_tv = False

    for i, item in enumerate(shots):
        check(set(item) <= ALLOWED_SHOT_KEYS, 'Unknown shot key')
        p = local('media', item['file'])
        d = source_probe(p, probe)
        v = first(d, 'video')
        a = first(d, 'audio')
        check(v and not v.get('disposition', {}).get('attached_pic'), 'Missing video or cover art first')
        check(v.get('sample_aspect_ratio', '1:1') in ('1:1', 'N/A'), 'Normalize non-square pixels first')
        check(
            v.get('pix_fmt') in ALLOWED_PIX_FMTS
            and v.get('color_transfer') in ALLOWED_TRANSFERS
            and '2020' not in str(v.get('color_primaries')),
            'Inspect colour / HDR / pixel format separately',
        )
        dw, dh, _ = display_size(v)
        check(dw * dh <= 4096 * 2160, 'Use separate high-resolution workflow')
        check(len(shots) <= 2 or dw * dh <= 1920 * 1080, 'Use at most two UHD shots')
        if v.get('pix_fmt') == 'yuvj420p' or v.get('color_range') == 'pc':
            needs_pc_to_tv = True
        if a:
            check(
                len([s for s in d['streams'] if s['codec_type'] == 'audio']) == 1 and a['channels'] <= 2,
                'Select or mix audio tracks first',
            )
            check(
                abs(float(a.get('start_time', 0)) - float(v.get('start_time', 0))) < 0.1,
                'Resolve A/V offset before cutting',
            )
        start = float(item['start'])
        end = float(item['end'])
        t = end - start
        src_dur = float(v.get('duration', d['format']['duration']))
        check(0 <= start and 0.25 <= t and end <= src_dur + 0.025, 'Check shot times')
        total += t
        in_args += ['-threads', '1', '-protocol_whitelist', 'file', '-ss', str(start), '-t', str(t), '-i', str(p)]

        fit = item.get('fit', 'pad')
        range_opts = ':in_range=pc:out_range=tv' if (v.get('pix_fmt') == 'yuvj420p' or v.get('color_range') == 'pc') else ''
        if fit == 'pad':
            scale = (
                f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2{range_opts},'
                f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black'
            )
        else:
            check(fit == 'crop', 'fit must be pad or crop')
            x = float(item.get('x', 0.5))
            y = float(item.get('y', 0.5))
            check(0 <= x <= 1 and 0 <= y <= 1, 'Invalid crop position')
            scale = (
                f'scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2{range_opts},'
                f'crop={w}:{h}:(iw-ow)*{x}:(ih-oh)*{y}'
            )

        if preview:
            scale = scale.replace('force_divisible_by=2', 'force_divisible_by=2:flags=fast_bilinear')
        filters.append(
            f'[{i}:v:0]setpts=PTS-STARTPTS,fps={fps_expr},{scale},setsar=1,format=yuv420p,'
            f'tpad=stop_mode=clone:stop_duration=0.15,trim=duration={t},setpts=PTS-STARTPTS[v{i}]'
        )
        if a:
            fade = ''
            if t >= 0.05:
                fade = f',afade=t=in:st=0:d=0.008,afade=t=out:st={max(0.0, t - 0.008):.6f}:d=0.008'
            audio_expr = (
                f'[{i}:a:0]asetpts=PTS-STARTPTS,aresample=48000,'
                f'aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=duration={t},asetpts=PTS-STARTPTS{fade}[a{i}]'
            )
        else:
            audio_expr = f'anullsrc=r=48000:cl=stereo,atrim=duration={t},asetpts=PTS-STARTPTS[a{i}]'
        filters.append(audio_expr)
        links += f'[v{i}][a{i}]'

    check(total <= 180.001, 'Starter limit 180 s')
    return in_args, filters, links, total, needs_pc_to_tv


def _run_encode(in_args, filters, tmp, w, h, mode, threads, use_vaapi, loudnorm):
    """Execute FFmpeg encode using either libx264 (CPU) or h264_vaapi."""
    cleanup_stale_partial(tmp)
    filter_list = list(filters)
    if loudnorm:
        filter_list.append('[audio_raw]loudnorm=I=-16:TP=-1.0:LRA=11[audio]')
    else:
        filter_list.append('[audio_raw]anull[audio]')

    args = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n', '-filter_complex_threads', '1']
    if use_vaapi:
        args += ['-init_hw_device', 'vaapi=va:/dev/dri/renderD128', '-filter_hw_device', 'va']
        filter_list.append('[video_cpu]format=nv12,hwupload[video]')
        v_codec = ['-c:v', 'h264_vaapi', '-qp', '24' if mode == 'preview' else '19']
    else:
        filter_list.append('[video_cpu]null[video]')
        v_codec = [
            '-c:v', 'libx264', '-threads', str(threads),
            *x264_settings(mode == 'preview', 19),
            '-pix_fmt', 'yuv420p',
        ]

    args += in_args + [
        '-filter_complex', ';'.join(filter_list),
        '-map', '[video]', '-map', '[audio]',
        '-map_metadata', '-1', '-map_chapters', '-1',
        *v_codec,
        '-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
        '-c:a', 'aac', '-ar', '48000', '-b:a', '192k',
        '-movflags', '+faststart', str(tmp),
    ]
    run_monitored(args, check=True)


@tracked('basic')
@single_window
def render(job, mode, hw='cpu', loudnorm=False, out_dir='out'):
    """Render a job JSON into preview, or final1080 with full QC verification."""
    name = job.stem
    check(re.fullmatch('[A-Za-z0-9_-]+', name), 'Use a simple job name')
    j = json.loads(job.read_text())
    check(set(j) <= ALLOWED_JOB_KEYS, 'Unknown job key')
    fps_num, fps_expr = parse_fps(j['fps'])
    w, h = LAYOUT_DIMS[j['layout']]
    if mode == 'preview':
        w, h = preview_size(w, h)
    else:
        check(mode == 'final1080', 'Only final1080 is supported')
    shots = j['shots']
    check(1 <= len(shots) <= 6, 'Use 1-6 shots. For larger jobs use the long-form workflow.')

    out_path = Path(out_dir)
    check(not out_path.is_symlink(), 'No symlink directories')
    out_path.mkdir(parents=True, exist_ok=True)
    dest = out_path / f'{name}-{mode}.mp4'
    check(not dest.exists(), 'Output exists. Use a new versioned job name.')

    from scripts.preflight import preflight
    preflight('basic', job, j)
    from scripts.workflow import Workflow
    workflow = Workflow(job, 'basic', j, mode, loudnorm=loudnorm)
    from scripts import cleanup
    started = cleanup.begin(name)
    in_args, filters, links, total, _ = _build_shot_filters(shots, w, h, fps_expr, preview=mode == 'preview')
    filters.append(f'{links}concat=n={len(shots)}:v=1:a=1[cut][audio_raw]')
    check(type(j.get('captions', False)) is bool, 'captions must be true or false')
    if j.get('captions'):
        sub = local('jobs', name + '.srt')
        style = subtitle_style(w, h, j.get('caption_style', 'outline'))
        filters.append(f"[cut]subtitles={escape_filter_path(str(sub))}:force_style='{style}'[video_cpu]")
    else:
        filters.append('[cut]null[video_cpu]')

    min_mem = 1.5 if mode == 'preview' else 2.3
    resource(out_dir)
    _, threads = check_thermal_ram(min_mem_gib=min_mem, min_disk_gib=12.0, out_dir=out_dir, label=f'{name}-{mode}')

    tmp = dest.with_suffix('.partial.mp4')
    use_vaapi = hw == 'vaapi' or (hw == 'auto' and mode == 'preview' and Path('/dev/dri/renderD128').exists())

    try:
        try:
            workflow.encode(dest)
            _run_encode(in_args, filters, tmp, w, h, mode, threads, use_vaapi, loudnorm)
        except subprocess.CalledProcessError:
            if not use_vaapi or hw == 'vaapi':
                raise
            print('Warning: VAAPI encode failed; falling back to CPU libx264.', file=sys.stderr, flush=True)
            workflow.retry()
            cleanup_stale_partial(tmp)
            _run_encode(in_args, filters, tmp, w, h, mode, threads, False, loudnorm)

        workflow.qc(dest)
        data = probe(tmp)
        video = first(data, 'video')
        audio = first(data, 'audio')
        check(
            video and audio and video['width'] == w and video['height'] == h
            and video['codec_name'] == 'h264' and audio['codec_name'] == 'aac',
            'Stream check failed',
        )
        check(
            abs(float(video['duration']) - total) < 0.09 + len(shots) / fps_num
            and abs(float(video['duration']) - float(audio['duration'])) < 0.12,
            'Check duration and sync',
        )
        run_monitored(
            ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', str(threads), '-i', str(tmp), '-f', 'null', '-'],
            check=True,
        )
        workflow.commit(dest)
        os.link(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()

    workflow.verified(dest)
    from scripts.social_pack import after_export
    after_export(workflow, dest)
    cleanup.finish(name, started, mode, dest)
    print(
        'Decode passed:', dest, w, h,
        'duration', data['format']['duration'],
        'Review visually and listen before publishing.',
    )


def run_doctor(out_dir='out', do_vaapi_test=False):
    """Report system health, installed editing tools, Phase 3 AI models, fonts, and GPU status."""
    resource(out_dir)
    for tool in ('ffmpeg', 'ffprobe', 'mpv', 'yt-dlp', 'mediainfo', 'kdenlive'):
        print(f'{tool:12s}:', shutil.which(tool))
    whisper_path = WHISPER_CLI if WHISPER_CLI.is_file() else shutil.which('whisper-cli')
    print(f'{"whisper-cli":12s}:', whisper_path)
    if WHISPER_MODEL.is_file():
        print(f'{"whisper-mdl":12s}:', WHISPER_MODEL, f'({WHISPER_MODEL.stat().st_size / 1e6:.1f} MB)')
    else:
        print(f'{"whisper-mdl":12s}: missing')
    if YUNET_MODEL.is_file():
        print(f'{"yunet-mdl":12s}:', YUNET_MODEL, f'({YUNET_MODEL.stat().st_size / 1024:.0f} KB)')
    else:
        print(f'{"yunet-mdl":12s}: missing')

    if VENV_PYTHON.is_file():
        res = subprocess.run(
            [str(VENV_PYTHON), '-c', 'import cv2, numpy, scenedetect; print(f"cv2={cv2.__version__}, numpy={numpy.__version__}, scenedetect={scenedetect.__version__}")'],
            capture_output=True, text=True,
        )
        print(f'{".venv":12s}:', res.stdout.strip() if res.returncode == 0 else f'error ({res.stderr.strip()})')
    else:
        print(f'{".venv":12s}: missing')

    if shutil.which('fc-match'):
        for font in ('Noto Sans Gujarati', 'Noto Sans Devanagari'):
            res = subprocess.run(['fc-match', font], capture_output=True, text=True)
            print(f'font ({font}):', res.stdout.strip() if res.returncode == 0 else 'missing')
    nodes = list(Path('/dev/dri').glob('renderD*'))
    print('GPU nodes (not an encode test):', nodes)
    if do_vaapi_test:
        ok, msg = test_vaapi()
        print('VAAPI encode test:', msg if ok else f'FAILED ({msg})')


def main():
    """CLI entrypoint for doctor, inspect, preview, and final1080."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mode', choices=['doctor', 'inspect', 'preview', 'final1080'])
    ap.add_argument('name', nargs='?', help='media filename for inspect; JSON filename for renders')
    ap.add_argument('--hw', choices=['cpu', 'vaapi', 'auto'], default='cpu', help='Video encoder backend (default: cpu)')
    ap.add_argument('--loudnorm', action='store_true', help='Normalize output audio to -16 LUFS / -1.0 dBTP')
    ap.add_argument('--out-dir', default='out', help='Output directory (default: out)')
    ap.add_argument('--test-vaapi', action='store_true', help='Run live 0.2s VAAPI test in doctor mode')
    a = ap.parse_args()
    if a.mode in ('doctor', 'inspect'):
        from scripts.approval import tool
        tool(a.mode)

    for folder in ('out', 'media', 'jobs'):
        check(not Path(folder).is_symlink(), 'No symlink directories')
        Path(folder).mkdir(exist_ok=True)
    if a.mode == 'doctor':
        run_doctor(a.out_dir, do_vaapi_test=a.test_vaapi)
        return
    check(a.name, 'Missing filename')
    if a.mode == 'inspect':
        print(json.dumps(probe(local('media', a.name)), indent=2))
        return
    with heavy_lock():
        os.nice(10)
        render(local('jobs', a.name), a.mode, hw=a.hw, loudnorm=a.loudnorm, out_dir=a.out_dir)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Stopped: interrupted by user')
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit('Stopped: ' + str(exc))
