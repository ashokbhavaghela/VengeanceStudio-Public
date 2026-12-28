"""Proxy-based scene boundary detection (PySceneDetect + FFmpeg scdet) and OpenCV YuNet smart reframing."""
import argparse
import gc
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio import run_monitored, thermal_checkpoint, ThermalStop, processing_loop
from studio import VENV_PYTHON

# Ensure isolated .venv packages (cv2, numpy, scenedetect) are used without touching system Python.
if Path(sys.prefix).resolve() != VENV_PYTHON.parent.parent.resolve() and VENV_PYTHON.is_file():
    try:
        import cv2  # noqa: F401
        import scenedetect  # noqa: F401
    except ImportError:
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), __file__, *sys.argv[1:]])

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from scenedetect import AdaptiveDetector, ContentDetector, SceneManager, open_video  # noqa: E402

from scripts.timeline import split_ranges
from scout import make_proxy  # noqa: E402
from studio import (  # noqa: E402
    YUNET_MODEL,
    check,
    check_thermal_ram,
    detect_source_fps,
    display_size,
    file_fingerprint,
    first,
    heavy_lock,
    json_sha256,
    local,
    probe,
)


def _resolve_media(file_arg):
    """Resolve media/<name> or a direct regular non-symlink local file."""
    p = Path(file_arg)
    if p.parent == Path('.') and (Path('media') / file_arg).exists():
        return local('media', file_arg)
    resolved = p.resolve()
    check(resolved.is_file() and not resolved.is_symlink(), f'Input must be a regular non-symlink file: {file_arg}')
    return resolved


def _ensure_analysis_proxy(src, src_fp, src_info, use_proxy=True, start=0., seconds=None):
    """Create or reuse a lightweight 15fps <=640px proxy for fast low-RAM analysis."""
    v = first(src_info, 'video')
    check(v and not v.get('disposition', {}).get('attached_pic'), 'Invalid or missing video stream')
    dw, dh, rot = display_size(v)
    dur = seconds if seconds is not None else float(src_info['format']['duration'])

    if not use_proxy or (not start and dur == float(src_info['format']['duration']) and dw * dh <= 640 * 640 and dur <= 20.0 and rot == 0):
        return src, False

    proxies_dir = Path('proxies')
    proxies_dir.mkdir(exist_ok=True)
    label = f"{re.sub(r'[^A-Za-z0-9_-]+', '_', src.stem)}_{src_fp['digest'][:8]}_proxy"
    if start or dur < float(src_info['format']['duration']):
        label += f'_{round(start*1000)}_{round(dur*1000)}'
    proxy_path = proxies_dir / f'{label}.mp4'
    if proxy_path.is_file() and not proxy_path.is_symlink():
        print(f'Reusing analysis proxy: {proxy_path}', flush=True)
        return proxy_path, True

    check(dur <= 600.0, "Proxy window exceeds 600s")
    print(f'Generating lightweight analysis proxy: {proxy_path}', flush=True)
    make_proxy(src, str(proxies_dir), label, start, dur, hw='cpu')
    return proxy_path, True


def detect_scenes_pyscenedetect(video_path, duration, detector_kind='adaptive'):
    """Detect shot boundaries using PySceneDetect on proxy video."""
    video = open_video(str(video_path))
    manager = SceneManager()
    detector = (ContentDetector(threshold=27.0, min_scene_len=10) if detector_kind == 'content'
                else AdaptiveDetector(adaptive_threshold=3.0, min_scene_len=10))
    manager.add_detector(detector)
    # Apply the same temperature stops to the native detector loop.
    read = video.read
    count = 0
    def guarded_read(*args, **kwargs):
        nonlocal count
        if count % 15 == 0:
            thermal_checkpoint()
        count += 1
        return read(*args, **kwargs)
    video.read = guarded_read
    process_frame = detector.process_frame
    with processing_loop('scene detection') as tick:
        def guarded_frame(*args, **kwargs):
            tick()
            return process_frame(*args, **kwargs)
        detector.process_frame = guarded_frame
        manager.detect_scenes(video, show_progress=False)
    scene_list = manager.get_scene_list()
    del manager, video
    gc.collect()

    if not scene_list:
        return [{'scene_id': 0, 'start': 0.0, 'end': round(duration, 3), 'duration': round(duration, 3)}]

    scenes = []
    for idx, (s, e) in enumerate(scene_list):
        t0 = round(s.seconds if hasattr(s, 'seconds') else s.get_seconds(), 3)
        t1 = round(min(duration, e.seconds if hasattr(e, 'seconds') else e.get_seconds()), 3)
        if t1 - t0 >= 0.25:
            scenes.append({'scene_id': idx, 'start': t0, 'end': t1, 'duration': round(t1 - t0, 3)})
    return scenes or [{'scene_id': 0, 'start': 0.0, 'end': round(duration, 3), 'duration': round(duration, 3)}]


def detect_scenes_ffmpeg_scdet(video_path, duration, thresh=10.0):
    """Lightweight FFmpeg scdet fallback for shot boundary detection."""
    res = run_monitored([
        'ffmpeg', '-nostdin', '-hide_banner', '-threads', '2',
        '-protocol_whitelist', 'file', '-i', str(video_path), '-an',
        '-vf', f'scdet=threshold={thresh}', '-f', 'null', '-',
    ], capture_output=True, text=True, check=True)
    cuts = [0.0]
    for line in res.stderr.splitlines():
        m = re.search(r'lavfi\.scd\.time:\s*([0-9.-]+)', line)
        if m:
            t = round(float(m.group(1)), 3)
            if t - cuts[-1] >= 0.4 and duration - t >= 0.4:
                cuts.append(t)
    cuts.append(round(duration, 3))
    return [
        {'scene_id': i, 'start': cuts[i], 'end': cuts[i + 1], 'duration': round(cuts[i + 1] - cuts[i], 3)}
        for i in range(len(cuts) - 1)
    ]


def _evaluate_frame_faces(faces, fw, fh, target_aspect=9 / 16):
    """Analyze detected YuNet faces and recommend crop vs pad preserving all subjects."""
    if faces is None or len(faces) == 0:
        return {'faces': 0, 'fit': 'pad', 'x': 0.5, 'y': 0.35, 'confidence': 0.0, 'uncertain': True, 'reason': 'no_face_detected'}

    # Filter tiny background false-positives relative to primary subject.
    boxes = []
    for row in faces:
        bx, by, bw, bh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
        score = float(row[14]) if len(row) > 14 else float(row[4])
        if bw >= fw * 0.04 and bh >= fh * 0.05:
            boxes.append((bx, by, bw, bh, score))
    if not boxes:
        return {'faces': 0, 'fit': 'pad', 'x': 0.5, 'y': 0.35, 'confidence': 0.0, 'uncertain': True, 'reason': 'no_prominent_face'}

    max_area = max(b[2] * b[3] for b in boxes)
    prominent = [b for b in boxes if (b[2] * b[3]) >= 0.18 * max_area]
    avg_conf = sum(b[4] for b in prominent) / len(prominent)

    src_aspect = fw / float(fh)
    if src_aspect <= target_aspect + 0.02:
        # Source is already vertical or narrower; avoid horizontal cropping distortion.
        return {'faces': len(prominent), 'fit': 'pad', 'x': 0.5, 'y': 0.35, 'confidence': round(avg_conf, 3), 'uncertain': False, 'reason': 'already_vertical_or_narrow'}

    crop_w = fh * target_aspect
    half_crop = crop_w / 2.0

    if len(prominent) == 1:
        bx, by, bw, bh, _ = prominent[0]
        cx = bx + bw / 2.0
        max_shift = max(1e-6, fw - crop_w)
        left = min(max(0.0, cx - half_crop), max_shift)
        x_norm = left / max_shift
        return {
            'faces': 1,
            'fit': 'crop',
            'x': round(float(np.clip(x_norm, 0.0, 1.0)), 3),
            'y': 0.3,
            'confidence': round(avg_conf, 3),
            'uncertain': False,
            'reason': 'single_face_tracked',
        }

    # Multi-person framing: preserve all prominent faces without slicing edges.
    min_x = min(b[0] - b[2] * 0.25 for b in prominent)
    max_x = max(b[0] + b[2] * 1.25 for b in prominent)
    span_w = max_x - min_x
    if span_w > crop_w * 0.94:
        return {
            'faces': len(prominent),
            'fit': 'pad',
            'x': 0.5,
            'y': 0.35,
            'confidence': round(avg_conf, 3),
            'uncertain': False,
            'reason': 'multi_person_wide_preserve_original',
        }

    group_cx = (min_x + max_x) / 2.0
    max_shift = max(1e-6, fw - crop_w)
    left = min(max(0.0, group_cx - half_crop), max_shift)
    return {
        'faces': len(prominent),
        'fit': 'crop',
        'x': round(float(np.clip(left / max_shift, 0.0, 1.0)), 3),
        'y': 0.3,
        'confidence': round(avg_conf, 3),
        'uncertain': False,
        'reason': 'multi_person_group_framed',
    }


def _smooth_and_plan_scene(scene, samples, src_file):
    """Apply deadband smoothing and split shots only when crop shifts meaningfully."""
    s0, s1 = scene['start'], scene['end']
    if not samples:
        return [{'file': src_file, 'start': s0, 'end': s1, 'fit': 'pad', 'confidence': 0.0, 'uncertain': True, 'reason': 'no_samples_preserve_framing'}]

    confident = [sp for sp in samples if not sp['uncertain']]
    if len(confident) < max(1, int(0.35 * len(samples))):
        return [{'file': src_file, 'start': s0, 'end': s1, 'fit': 'pad', 'confidence': 0.0, 'uncertain': True, 'reason': 'low_face_confidence_preserve_framing'}]

    pad_ratio = sum(1 for sp in confident if sp['fit'] == 'pad') / len(confident)
    if pad_ratio > 0.35:
        avg_conf = round(sum(sp['confidence'] for sp in confident) / len(confident), 3)
        reasons = {sp['reason'] for sp in confident if sp['fit'] == 'pad'}
        reason = 'multi_person_wide_preserve_original' if 'multi_person_wide_preserve_original' in reasons else 'preserve_original_framing'
        return [{'file': src_file, 'start': s0, 'end': s1, 'fit': 'pad', 'confidence': avg_conf, 'uncertain': False, 'reason': reason}]

    # Temporal smoothing with 5% deadband hysteresis over crop samples.
    crop_samples = [sp for sp in confident if sp['fit'] == 'crop']
    xs = [sp['x'] for sp in crop_samples]
    smoothed_x = []
    for i in range(len(xs)):
        win = xs[max(0, i - 1):min(len(xs), i + 2)]
        med = float(np.median(win))
        if smoothed_x and abs(med - smoothed_x[-1]) < 0.05:
            smoothed_x.append(smoothed_x[-1])
        else:
            smoothed_x.append(round(med, 3))

    # Split into sub-shots only if smoothed crop center shifts >= 0.12 across >= 1.5s spans.
    shots = []
    grp_start_idx = 0
    for i in range(1, len(crop_samples)):
        span_t = crop_samples[i]['time'] - crop_samples[grp_start_idx]['time']
        if abs(smoothed_x[i] - smoothed_x[grp_start_idx]) >= 0.12 and span_t >= 1.5 and (s1 - crop_samples[i]['time']) >= 1.0:
            mid_t = round((crop_samples[i - 1]['time'] + crop_samples[i]['time']) / 2.0, 3)
            grp_xs = smoothed_x[grp_start_idx:i]
            grp_confs = [crop_samples[k]['confidence'] for k in range(grp_start_idx, i)]
            shots.append({
                'file': src_file,
                'start': s0 if not shots else shots[-1]['end'],
                'end': mid_t,
                'fit': 'crop',
                'x': round(float(np.median(grp_xs)), 3),
                'y': 0.3,
                'confidence': round(sum(grp_confs) / len(grp_confs), 3),
                'reason': 'smooth_face_track',
            })
            grp_start_idx = i

    tail_xs = smoothed_x[grp_start_idx:]
    tail_confs = [crop_samples[k]['confidence'] for k in range(grp_start_idx, len(crop_samples))]
    shots.append({
        'file': src_file,
        'start': s0 if not shots else shots[-1]['end'],
        'end': s1,
        'fit': 'crop',
        'x': round(float(np.median(tail_xs)), 3),
        'y': 0.3,
        'confidence': round(sum(tail_confs) / len(tail_confs), 3),
        'reason': 'smooth_face_track',
    })
    return shots


def track_faces_and_reframe(proxy_path, scenes, src_file, sample_fps=3.0, target_layout='vertical', conf_thresh=0.72):
    """Run YuNet face detection on proxy frames and release model immediately after."""
    check(YUNET_MODEL.is_file(), f'YuNet model missing at {YUNET_MODEL}')
    target_aspect = {'vertical': 9 / 16, 'feed': 4 / 5, 'square': 1.0, 'wide': 16 / 9}[target_layout]

    cap = cv2.VideoCapture(str(proxy_path))
    check(cap.isOpened(), f'Failed to open video in OpenCV: {proxy_path}')
    fw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    fh = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 15.0)
    step_frames = max(1, int(round(fps / max(0.5, sample_fps))))

    detector = cv2.FaceDetectorYN.create(str(YUNET_MODEL), '', (fw, fh), conf_thresh, 0.3, 100)
    frame_samples = []
    frame_idx = 0
    try:
        with processing_loop('face tracking') as tick:
            while True:
                tick()
                ok, frame = cap.read()
                if not ok:
                    break
                if frame_idx and frame_idx % 300 == 0:
                    check_thermal_ram(min_mem_gib=1.0,label='tracking')
                if frame_idx % step_frames == 0:
                    t_sec = round(frame_idx / fps, 3)
                    _, faces = detector.detect(frame)
                    ev = _evaluate_frame_faces(faces, fw, fh, target_aspect=target_aspect)
                    frame_samples.append({'time': t_sec, **ev})
                frame_idx += 1
    finally:
        cap.release()
        del detector
        gc.collect()

    all_shots = []
    scene_summaries = []
    for sc in scenes:
        sc_samples = [sp for sp in frame_samples if sc['start'] - 0.05 <= sp['time'] <= sc['end'] + 0.05]
        planned = _smooth_and_plan_scene(sc, sc_samples, src_file)
        all_shots.extend(planned)
        scene_summaries.append({
            **sc,
            'sampled_frames': len(sc_samples),
            'max_faces': max((sp['faces'] for sp in sc_samples), default=0),
            'planned_shots': planned,
        })
    return scene_summaries, all_shots, len(frame_samples)


def _clean_shot_dict(sh):
    """Strip analysis metadata down to clean studio.py / longform.py shot keys."""
    return {
        k: sh[k]
        for k in ('file', 'start', 'end', 'fit', 'x', 'y')
        if k in sh and (sh['fit'] == 'crop' or k not in ('x', 'y'))
    }


def _write_draft_outputs(all_shots, src_info, target_layout, job, draft_mode='auto'):
    """Write complete timeline drafts without silently truncating >6 shots, preserving rational fps."""
    v = first(src_info, 'video')
    fps_val = detect_source_fps(v)
    dw, dh, _ = display_size(v)
    is_uhd = (dw * dh > 1920 * 1080)
    max_shots = 2 if is_uhd else 6
    total_dur = sum(float(sh['end']) - float(sh['start']) for sh in all_shots)
    studio_eligible = len(all_shots) <= max_shots and total_dur <= 180.0
    clean_shots = [_clean_shot_dict(sh) for sh in all_shots]

    if draft_mode == 'studio':
        check(studio_eligible, f'Timeline has {len(clean_shots)} shots ({total_dur:.1f}s); exceeds studio.py limit — use --draft-mode auto/longform/batches')

    if draft_mode == 'studio' or (draft_mode == 'auto' and studio_eligible):
        draft_path = Path('jobs') / f'{job}_reframe_draft.json'
        check(not draft_path.exists(), f'{draft_path} already exists; keeping existing file untouched')
        draft_path.write_text(json.dumps({'layout': target_layout, 'fps': fps_val, 'captions': False, 'shots': clean_shots}, indent=2) + '\n')
        print(f'Draft studio.py job saved ({len(clean_shots)} shots, fps={fps_val}): {draft_path}', flush=True)
        return [str(draft_path)]

    long_shots = list(split_ranges(clean_shots, 600))
    if draft_mode in ('auto', 'longform') and len(long_shots) <= 60:
        lf_path = Path('jobs') / f'{job}_longform_draft.json'
        check(not lf_path.exists(), f'{lf_path} already exists; keeping existing file untouched')
        lf_doc = {
            'layout': target_layout,
            'fps': fps_val,
            'quality': 'final1080',
            'hw': 'cpu',
            'segments': long_shots,
        }
        lf_path.write_text(json.dumps(lf_doc, indent=2) + '\n')
        print(f'Complete longform.py draft saved (all {len(long_shots)} shots, fps={fps_val}): {lf_path}', flush=True)
        return [str(lf_path)]

    # Batches fallback (explicit --draft-mode batches or >60 segments)
    batches = []
    cur_batch = []
    cur_dur = 0.0
    for sh in split_ranges(clean_shots, 180):
        sd = float(sh['end']) - float(sh['start'])
        if cur_batch and (len(cur_batch) >= max_shots or cur_dur + sd > 180.0):
            batches.append(cur_batch)
            cur_batch = []
            cur_dur = 0.0
        cur_batch.append(sh)
        cur_dur += sd
    if cur_batch:
        batches.append(cur_batch)

    written = []
    for b_idx, batch in enumerate(batches, 1):
        b_path = Path('jobs') / f'{job}_batch_{b_idx:02d}.json'
        check(not b_path.exists(), f'{b_path} already exists; keeping existing file untouched')
        b_path.write_text(json.dumps({'layout': target_layout, 'fps': fps_val, 'captions': False, 'shots': batch}, indent=2) + '\n')
        written.append(str(b_path))
    print(f'Complete studio.py batch drafts saved ({len(clean_shots)} shots across {len(written)} batches, fps={fps_val}): {written}', flush=True)
    return written


def analyze_video(
    file_arg,
    job_name=None,
    detector='auto',
    target_layout='vertical',
    sample_fps=3.0,
    no_proxy=False,
    write_draft_job=False,
    draft_mode='auto',
    force=False,
):
    """Run proxy-accelerated scene detection and smooth YuNet reframing analysis."""
    src = _resolve_media(file_arg)
    src_fp = file_fingerprint(src)
    src_info = probe(src)
    duration = float(src_info['format']['duration'])

    job = job_name or re.sub(r'[^A-Za-z0-9_-]+', '_', src.stem)
    check(re.fullmatch('[A-Za-z0-9_-]+',job),'Use a simple job name')
    out_dir = Path('analysis') / job
    check(not out_dir.is_symlink(),'No linked job directories')
    out_dir.mkdir(parents=True, exist_ok=True)
    scenes_path = out_dir / 'scenes.json'
    reframe_path = out_dir / 'reframing.json'

    params = {'version':2, 'detector': detector, 'target_layout': target_layout, 'sample_fps': sample_fps, 'no_proxy': no_proxy}
    sig = json_sha256({'source': src_fp, 'params': params})
    if not force and scenes_path.is_file() and reframe_path.is_file():
        try:
            prev_s = json.loads(scenes_path.read_text())
            prev_r = json.loads(reframe_path.read_text())
            if prev_s.get('cache_signature') == sig and prev_r.get('cache_signature') == sig:
                print(f'Reusing cached scene & reframing analysis in {out_dir}', flush=True)
                if write_draft_job:
                    _write_draft_outputs(prev_r['recommended_shots'], src_info, target_layout, job, draft_mode=draft_mode)
                return prev_s, prev_r
        except (json.JSONDecodeError, OSError):
            pass

    check_thermal_ram(min_mem_gib=1.5, min_disk_gib=12.0, out_dir='out', label='analyze_video')
    from scripts import cleanup
    started = cleanup.begin(job)
    cv2.setNumThreads(1)
    sections = list(split_ranges([dict(start=0,end=duration)],600)) if not no_proxy else [dict(start=0,end=duration)]
    scenes, scene_summaries, all_shots, proxies, detectors = [], [], [], [], []
    n_sampled = 0
    for section in sections:
        start = section['start']
        span = section['end']-start
        check_thermal_ram(min_mem_gib=1.5,label='analysis window')
        proxy_path,used_proxy = _ensure_analysis_proxy(src,src_fp,src_info,not no_proxy,start,span)
        if used_proxy:
            proxies.append(str(proxy_path))
        if detector == 'scdet':
            batch = detect_scenes_ffmpeg_scdet(proxy_path,span)
            used_detector = 'ffmpeg_scdet'
        else:
            try:
                batch = detect_scenes_pyscenedetect(proxy_path,span,'content' if detector=='content' else 'adaptive')
                used_detector = f'pyscenedetect_{detector}'
            except ThermalStop:
                raise
            except Exception as exc:
                print(f'PySceneDetect failed ({exc}), falling back to FFmpeg', file=sys.stderr)
                batch = detect_scenes_ffmpeg_scdet(proxy_path,span)
                used_detector = 'ffmpeg_scdet_fallback'
        detectors.append(used_detector)
        check_thermal_ram(min_mem_gib=1.5,label='face_tracking')
        batch[-1]['end'] = round(span,3)
        batch[-1]['duration'] = round(span-batch[-1]['start'],3)
        summaries,shots,count = track_faces_and_reframe(proxy_path,batch,src.name,sample_fps,target_layout)
        n_sampled += count
        for row,summary in zip(batch,summaries):
            row['scene_id'] = summary['scene_id'] = len(scenes)
            scenes.append(row)
            scene_summaries.append(summary)
        # The summaries reference the same planned shot dictionaries.
        for row in batch+summaries+shots:
            for key in ('start','end'):
                row[key] = round(row[key]+start,3)
        all_shots.extend(shots)

    scenes_doc = {
        'cache_signature': sig,
        'source': src_fp,
        'proxy_used': proxies[0] if proxies else None,
        'proxy_windows': proxies,
        'detector': ','.join(dict.fromkeys(detectors)),
        'duration': round(duration, 3),
        'scene_count': len(scenes),
        'scenes': scenes,
    }
    reframe_doc = {
        'cache_signature': sig,
        'source': src_fp,
        'target_layout': target_layout,
        'sampled_frames': n_sampled,
        'scene_summaries': scene_summaries,
        'recommended_shots': all_shots,
    }

    for path, doc in ((scenes_path, scenes_doc), (reframe_path, reframe_doc)):
        tmp = path.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + '\n')
        tmp.replace(path)

    cleanup.record(job, started, proxies)
    if write_draft_job:
        _write_draft_outputs(all_shots, src_info, target_layout, job, draft_mode=draft_mode)

    return scenes_doc, reframe_doc


def main():
    """CLI entrypoint for proxy-based scene detection and intelligent reframing."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('file', help='Filename in media/ or local path')
    ap.add_argument('--job', help='Job folder name under analysis/')
    ap.add_argument('--detector', choices=['auto', 'adaptive', 'content', 'scdet'], default='auto')
    ap.add_argument('--layout', choices=['vertical', 'feed', 'square', 'wide'], default='vertical')
    ap.add_argument('--sample-fps', type=float, default=3.0)
    ap.add_argument('--no-proxy', action='store_true', help='Analyze source directly without proxy')
    ap.add_argument('--write-draft-job', action='store_true', help='Write complete starter job(s) in jobs/ without truncating')
    ap.add_argument('--draft-mode', choices=['auto', 'studio', 'longform', 'batches'], default='auto', help='Draft output format when --write-draft-job is set')
    ap.add_argument('--force', action='store_true', help='Ignore cached JSON results')
    a = ap.parse_args()
    from scripts.approval import tool
    tool('analyze_video')

    with heavy_lock():
        os.nice(10)
        s_doc, r_doc = analyze_video(
            a.file, job_name=a.job, detector=a.detector,
            target_layout=a.layout, sample_fps=a.sample_fps,
            no_proxy=a.no_proxy, write_draft_job=a.write_draft_job,
            draft_mode=a.draft_mode, force=a.force,
        )
    print(json.dumps({
        'detector': s_doc['detector'],
        'proxy_used': s_doc['proxy_used'],
        'scene_count': s_doc['scene_count'],
        'sampled_frames': r_doc['sampled_frames'],
        'recommended_shots': r_doc['recommended_shots'],
    }, indent=2))


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Stopped: interrupted by user')
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit('Stopped: ' + str(exc))
