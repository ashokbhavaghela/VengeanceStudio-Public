"""Resumable chunked long-form renderer with strict fingerprint & integrity checkpoints."""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.decision_panel import single_window
from scripts.performance import preview_size, source_probe, tracked, x264_settings

from studio import run_monitored, ThermalStop
from studio import (
    ALLOWED_PIX_FMTS,
    ALLOWED_TRANSFERS,
    LAYOUT_DIMS,
    check,
    check_thermal_ram,
    cleanup_stale_partial,
    display_size,
    escape_filter_path,
    file_fingerprint,
    first,
    heavy_lock,
    json_sha256,
    local,
    parse_fps,
    probe,
    subtitle_style,
)

ALLOWED_SEG_KEYS = {'file', 'start', 'end', 'fit', 'x', 'y', 'srt', 'caption_style'}


def _job_render_signature(cfg, w, h, fps_expr, hw):
    """Compute deterministic signature of global render & output settings."""
    sig_obj = {
        'renderer_version': 2,
        'layout': cfg['layout'],
        'quality': cfg.get('quality', 'final1080'),
        'width': w,
        'height': h,
        'fps': fps_expr,
        'hw': hw,
        'video_profile': 'h264_vaapi_qp19' if hw == 'vaapi' else (
            'libx264_ultrafast_crf27' if cfg.get('quality') == 'preview' else 'libx264_veryfast_crf19'),
        'audio_profile': 'pcm_s16le_48000_stereo',
        'color_tags': 'tv_bt709',
    }
    return json_sha256(sig_obj), sig_obj


def _segment_spec(idx, seg, job_sig_hash):
    """Resolve source/SRT fingerprints and compute unique segment + order signature."""
    check(set(seg) <= ALLOWED_SEG_KEYS, f'Segment {idx}: unknown segment key')
    src_path = local('media', seg['file'])
    src_fp = file_fingerprint(src_path, force_full=False)
    srt_fp = file_fingerprint(local('jobs', seg['srt']), force_full=True) if seg.get('srt') else None

    normalized_seg = {
        'index': idx,
        'file': seg['file'],
        'start': round(float(seg['start']), 6),
        'end': round(float(seg['end']), 6),
        'fit': seg.get('fit', 'pad'),
        'x': round(float(seg.get('x', 0.5)), 6) if seg.get('fit', 'pad') == 'crop' else None,
        'y': round(float(seg.get('y', 0.5)), 6) if seg.get('fit', 'pad') == 'crop' else None,
        'srt': seg.get('srt'),
        'caption_style': seg.get('caption_style', 'outline') if seg.get('srt') else None,
    }
    seg_hash = json_sha256({
        'job_sig': job_sig_hash,
        'segment': normalized_seg,
        'source_fp': src_fp,
        'srt_fp': srt_fp,
    })
    return {
        'seg_hash': seg_hash,
        'job_sig': job_sig_hash,
        'segment': normalized_seg,
        'source_fp': src_fp,
        'srt_fp': srt_fp,
    }


def _save_checkpoint(ckpt_path, data):
    """Write checkpoint atomically via temporary file while retaining backup."""
    ckpt_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = ckpt_path.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
    if ckpt_path.exists():
        ckpt_path.replace(ckpt_path.with_suffix('.json.bak'))
    tmp.replace(ckpt_path)


def _load_checkpoint(ckpt_path):
    """Load existing checkpoint JSON or return clean initial structure."""
    if ckpt_path.is_file():
        try:
            data = json.loads(ckpt_path.read_text())
            if isinstance(data, dict):
                data.setdefault('segment_records', {})
                data.setdefault('completed_segments', [])
                data.setdefault('verified_outputs', [])
                data.setdefault('retry_counts', {})
                return data
        except (json.JSONDecodeError, OSError):
            pass
    return {
        'status': 'in_progress',
        'job_signature': None,
        'job_settings': {},
        'last_verified_step': None,
        'verified_outputs': [],
        'completed_segments': [],
        'segment_records': {},
        'retry_counts': {},
        'next_step': None,
        'updated_at': None,
    }


def _verify_cached_chunk(chunk_file, expected_spec, cached_record, w, h, fps_num):
    """Validate config/source/SRT match and chunk binary + stream + decode integrity."""
    if not cached_record or not isinstance(cached_record, dict):
        return False, 'missing checkpoint record'
    if cached_record.get('job_sig') != expected_spec['job_sig']:
        return False, 'render settings changed'
    if cached_record.get('seg_hash') != expected_spec['seg_hash']:
        prev_src = cached_record.get('source_fp')
        prev_srt = cached_record.get('srt_fp')
        if prev_src != expected_spec['source_fp']:
            return False, 'source file changed'
        if prev_srt != expected_spec['srt_fp']:
            return False, 'subtitle SRT changed'
        return False, 'segment order, timestamps, or editing instructions changed'
    if not chunk_file.is_file() or chunk_file.is_symlink():
        return False, 'chunk file missing or symlink'

    try:
        actual_fp = file_fingerprint(chunk_file, force_full=True)
        if actual_fp['size'] != cached_record.get('chunk_size') or actual_fp['digest'] != cached_record.get('chunk_sha256'):
            return False, 'chunk file modified or truncated'
        info = probe(chunk_file)
        ov, oa = first(info, 'video'), first(info, 'audio')
        if not (ov and oa and ov['width'] == w and ov['height'] == h and ov['codec_name'] == 'h264' and ov['pix_fmt'] == 'yuv420p' and oa['codec_name'] == 'pcm_s16le'):
            return False, 'chunk stream parameters mismatch'
        expected_dur = expected_spec['segment']['end'] - expected_spec['segment']['start']
        actual_dur = float(ov.get('duration') or info['format']['duration'])
        if abs(actual_dur - expected_dur) >= 0.09 + 1.0 / fps_num:
            return False, 'chunk duration mismatch'
        run_monitored(
            ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '2', '-i', str(chunk_file), '-f', 'null', '-'],
            check=True,
        )
    except ThermalStop:
        raise
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError):
        return False, 'chunk decode integrity failed'

    return True, None


def _render_chunk(workflow, seg, idx, chunk_path, w, h, fps_num, fps_expr, hw, threads):
    """Render and decode-verify a single segment with uniform stream parameters."""
    p = local('media', seg['file'])
    d = source_probe(p, probe)
    v = first(d, 'video')
    a = first(d, 'audio')
    check(v and not v.get('disposition', {}).get('attached_pic'), f'Segment {idx}: invalid video')
    check(v.get('sample_aspect_ratio', '1:1') in ('1:1', 'N/A'), f'Segment {idx}: non-square SAR')
    check(
        v.get('pix_fmt') in ALLOWED_PIX_FMTS
        and v.get('color_transfer') in ALLOWED_TRANSFERS
        and '2020' not in str(v.get('color_primaries')),
        f'Segment {idx}: inspect color/HDR/pix_fmt separately',
    )
    dw, dh, _ = display_size(v)
    check(dw * dh <= 4096 * 2160, f'Segment {idx}: exceeds 4K limit')

    start = float(seg['start'])
    end = float(seg['end'])
    t = end - start
    src_dur = float(v.get('duration', d['format']['duration']))
    check(0 <= start and 0.25 <= t <= 600.0 and end <= src_dur + 0.025, f'Segment {idx}: invalid duration (use <=600s chunks)')

    fit = seg.get('fit', 'pad')
    range_opts = ':in_range=pc:out_range=tv' if (v.get('pix_fmt') == 'yuvj420p' or v.get('color_range') == 'pc') else ''
    if fit == 'pad':
        scale = f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2{range_opts},pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black'
    else:
        check(fit == 'crop', f'Segment {idx}: fit must be pad or crop')
        x = float(seg.get('x', 0.5))
        y = float(seg.get('y', 0.5))
        check(0 <= x <= 1 and 0 <= y <= 1, f'Segment {idx}: invalid crop coords')
        scale = f'scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2{range_opts},crop={w}:{h}:(iw-ow)*{x}:(ih-oh)*{y}'

    if workflow.preview:
        scale = scale.replace('force_divisible_by=2', 'force_divisible_by=2:flags=fast_bilinear')
    v_chain = (
        f'[0:v:0]setpts=PTS-STARTPTS,fps={fps_expr},{scale},setsar=1,format=yuv420p,'
        f'tpad=stop_mode=clone:stop_duration=0.15,trim=duration={t},setpts=PTS-STARTPTS'
    )
    if seg.get('srt'):
        sub = local('jobs', seg['srt'])
        style = subtitle_style(w, h, seg.get('caption_style', 'outline'))
        v_chain += f",subtitles={escape_filter_path(str(sub))}:force_style='{style}'"

    if a:
        fade = f',afade=t=in:st=0:d=0.008,afade=t=out:st={max(0.0, t - 0.008):.6f}:d=0.008' if t >= 0.05 else ''
        a_chain = f'[0:a:0]asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=duration={t},asetpts=PTS-STARTPTS{fade}[aout]'
    else:
        a_chain = f'anullsrc=r=48000:cl=stereo,atrim=duration={t},asetpts=PTS-STARTPTS[aout]'

    tmp = chunk_path.with_suffix('.partial.mkv')
    cleanup_stale_partial(tmp)
    use_vaapi = hw == 'vaapi' and Path('/dev/dri/renderD128').exists()

    def _encode(vaapi_flag):
        cleanup_stale_partial(tmp)
        args = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n', '-filter_complex_threads', '1']
        if vaapi_flag:
            args += ['-init_hw_device', 'vaapi=va:/dev/dri/renderD128', '-filter_hw_device', 'va']
            v_final = v_chain + ',format=nv12,hwupload[vout]'
            v_enc = ['-c:v', 'h264_vaapi', '-qp', '19']
        else:
            v_final = v_chain + '[vout]'
            v_enc = ['-c:v', 'libx264', '-threads', str(threads), *x264_settings(workflow.preview, 19), '-pix_fmt', 'yuv420p']
        args += [
            '-threads', '1', '-protocol_whitelist', 'file', '-ss', str(start), '-t', str(t), '-i', str(p),
            '-filter_complex', f'{v_final};{a_chain}',
            '-map', '[vout]', '-map', '[aout]',
            '-map_metadata', '-1', '-map_chapters', '-1',
            *v_enc,
            '-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
            '-c:a', 'pcm_s16le', '-ar', '48000', '-ac', '2',
            str(tmp),
        ]
        run_monitored(args, check=True)

    try:
        try:
            _encode(use_vaapi)
        except subprocess.CalledProcessError:
            if not use_vaapi:
                raise
            print(f'Warning: chunk {idx} VAAPI failed, falling back to CPU.', file=sys.stderr, flush=True)
            workflow.retry()
            _encode(False)

        workflow.qc(chunk_path)
        info = probe(tmp)
        ov, oa = first(info, 'video'), first(info, 'audio')
        check(ov and oa and ov['width'] == w and ov['height'] == h and ov['codec_name'] == 'h264' and oa['codec_name'] == 'pcm_s16le', f'Segment {idx}: stream mismatch')
        dur = float(ov.get('duration') or info['format']['duration'])
        check(abs(dur - t) < 0.09 + 1.0 / fps_num, f'Segment {idx}: duration mismatch')
        run_monitored(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', str(threads), '-i', str(tmp), '-f', 'null', '-'], check=True)
        workflow.chunk_checked(chunk_path)
        os.link(tmp, chunk_path)
    finally:
        if tmp.exists():
            tmp.unlink()

    chunk_fp = file_fingerprint(chunk_path, force_full=True)
    return chunk_fp['size'], chunk_fp['digest'], dur


def _cleanup_surplus_chunks(temp_dir, num_segments):
    """Preserve superseded chunk files beyond current segment count."""
    for old_chunk in temp_dir.glob('chunk_*.mkv'):
        m = re.fullmatch(r'chunk_(\d+)\.mkv', old_chunk.name)
        if m and int(m.group(1)) >= num_segments:
            cleanup_stale_partial(old_chunk)


@tracked('longform')
@single_window
def render_longform(manifest_path):
    """Execute resumable chunked encode and final stream-copy concat with strict QC."""
    job_file = local('jobs', manifest_path)
    name = job_file.stem
    check(re.fullmatch('[A-Za-z0-9_-]+', name), 'Use a simple job name')
    cfg = json.loads(job_file.read_text())

    w, h = LAYOUT_DIMS[cfg['layout']]
    scale_mode = cfg.get('quality', 'final1080')
    if scale_mode == 'preview':
        w, h = preview_size(w, h)
    else:
        check(scale_mode == 'final1080', 'quality must be preview, or final1080')

    fps_num, fps_expr = parse_fps(cfg['fps'])
    hw = cfg.get('hw', 'cpu')
    check(hw in ('cpu', 'vaapi'), 'hw must be cpu or vaapi')
    segments = cfg['segments']
    check(1 <= len(segments) <= 60, 'Provide 1-60 segments')

    out_dir = Path(cfg.get('out_dir', 'exports'))
    temp_dir = Path('temp') / name
    analysis_dir = Path('analysis') / name
    for d in (out_dir, temp_dir, analysis_dir):
        check(not d.is_symlink(), 'No symlink directories')
        d.mkdir(parents=True, exist_ok=True)

    dest = out_dir / f'{name}-{scale_mode}.mp4'
    check(not dest.exists(), f'Output exists: {dest}. Use a new versioned job name.')

    from scripts.preflight import preflight
    preflight('longform', job_file, cfg)
    from scripts.workflow import Workflow
    workflow = Workflow(job_file, 'longform', cfg, scale_mode)
    from scripts import cleanup
    started = cleanup.begin(name)
    job_sig_hash, job_sig_obj = _job_render_signature(cfg, w, h, fps_expr, hw)
    expected_specs = [_segment_spec(idx, seg, job_sig_hash) for idx, seg in enumerate(segments)]

    ckpt_path = analysis_dir / 'CHECKPOINT.json'
    ckpt = _load_checkpoint(ckpt_path)
    prev_records = ckpt.get('segment_records', {})
    if ckpt.get('job_signature') and ckpt.get('job_signature') != job_sig_hash:
        print('Job render configuration changed; invalidating cached chunks.', flush=True)
        prev_records = {}

    _cleanup_surplus_chunks(temp_dir, len(segments))
    new_records = {}
    completed = []
    chunk_paths = []
    expected_total = 0.0

    ckpt['status'] = 'in_progress'
    ckpt['job_signature'] = job_sig_hash
    ckpt['job_settings'] = job_sig_obj

    for idx, seg in enumerate(segments):
        expected_total += float(seg['end']) - float(seg['start'])
        seg_id = f'chunk_{idx:03d}'
        chunk_file = temp_dir / f'{seg_id}.mkv'
        chunk_paths.append(chunk_file)
        spec = expected_specs[idx]

        workflow.step('ભાગની તપાસ', 'જૂનો ભાગ ચકાસીએ જેથી એ જ રેન્ડર ફરી ન કરવો પડે.', seg_id)
        valid, reason = _verify_cached_chunk(chunk_file, spec, prev_records.get(seg_id), w, h, fps_num)
        if valid:
            print(f'Reusing verified {seg_id}', flush=True)
            new_records[seg_id] = prev_records[seg_id]
            completed.append(seg_id)
            continue

        workflow.encode(chunk_file)
        if prev_records.get(seg_id) or chunk_file.exists():
            print(f'Invalidating {seg_id} ({reason}); re-rendering...', flush=True)
        if chunk_file.exists():
            cleanup_stale_partial(chunk_file)

        try:
            _, threads = check_thermal_ram(min_mem_gib=2.0, min_disk_gib=12.0, out_dir=str(out_dir), label=seg_id)
        except ValueError:
            _save_checkpoint(ckpt_path, ckpt)
            raise

        print(f'Rendering {seg_id} ({idx + 1}/{len(segments)})...', flush=True)
        c_size, c_digest, c_dur = _render_chunk(workflow, seg, idx, chunk_file, w, h, fps_num, fps_expr, hw, threads)
        record = {
            **spec,
            'chunk_size': c_size,
            'chunk_sha256': c_digest,
            'chunk_duration': c_dur,
        }
        new_records[seg_id] = record
        completed.append(seg_id)
        ckpt['segment_records'] = new_records
        ckpt['completed_segments'] = completed
        ckpt['last_verified_step'] = seg_id
        ckpt['updated_at'] = datetime.datetime.now().isoformat(timespec='seconds')
        _save_checkpoint(ckpt_path, ckpt)

    # Ensure checkpoint reflects only current verified segments even if all were reused.
    ckpt['segment_records'] = new_records
    ckpt['completed_segments'] = completed

    # Verify parameter uniformity across all chunks before stream-copy concat.
    sigs = set()
    for c in chunk_paths:
        ci = probe(c)
        cv, ca = first(ci, 'video'), first(ci, 'audio')
        sigs.add((cv['codec_name'], cv['width'], cv['height'], cv['pix_fmt'], cv['r_frame_rate'], ca['codec_name'], ca['sample_rate'], ca['channels']))
    check(len(sigs) == 1, f'Chunk stream parameters differ: {sigs}')

    workflow.step('ભાગો જોડવા', 'ચકાસેલા ભાગો યોગ્ય ક્રમમાં જોડીએ.', dest)
    workflow.encode(dest)
    concat_list = temp_dir / 'concat.txt'
    concat_list.write_text(''.join(f"file '{c.resolve()}'\n" for c in chunk_paths))
    tmp_final = dest.with_suffix('.partial.mp4')
    cleanup_stale_partial(tmp_final)
    try:
        run_monitored([
            'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n',
            '-f', 'concat', '-safe', '0', '-i', str(concat_list),
            '-c:v', 'copy', '-c:a', 'aac', '-ar', '48000', '-b:a', '192k',
            '-movflags', '+faststart', str(tmp_final),
        ], check=True)
        workflow.qc(dest)
        run_monitored(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '2', '-i', str(tmp_final), '-f', 'null', '-'], check=True)
        final_info = probe(tmp_final)
        fv, fa = first(final_info, 'video'), first(final_info, 'audio')
        check(fv and fa and (fv['width'], fv['height']) == (w, h)
              and fv['codec_name'] == 'h264' and fa['codec_name'] == 'aac',
              'Assembled stream or layout mismatch')
        check(
            abs(float(fv['duration']) - expected_total) < 0.2 + len(segments) / fps_num
            and abs(float(fv['duration']) - float(fa['duration'])) < 0.2,
            'Assembled duration/sync check failed',
        )
        workflow.commit(dest)
        os.link(tmp_final, dest)
    finally:
        if tmp_final.exists():
            tmp_final.unlink()

    ckpt['status'] = 'completed'
    ckpt['last_verified_step'] = 'final_qc'
    ckpt['verified_outputs'] = sorted(set(ckpt.get('verified_outputs', []) + [str(dest)]))
    ckpt['updated_at'] = datetime.datetime.now().isoformat(timespec='seconds')
    _save_checkpoint(ckpt_path, ckpt)
    workflow.verified(dest)
    from scripts.social_pack import after_export
    after_export(workflow, dest)
    cleanup.finish(name, started, scale_mode, dest, [*chunk_paths, concat_list])
    print('Long-form export verified:', dest, 'duration:', final_info['format']['duration'])


def main():
    """CLI entrypoint for resumable long-form chunked rendering."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('job', help='JSON filename inside jobs/')
    a = ap.parse_args()
    with heavy_lock():
        os.nice(10)
        render_longform(a.job)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Stopped: interrupted by user')
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit('Stopped: ' + str(exc))
