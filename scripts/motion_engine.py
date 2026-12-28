"""Data-driven streaming Motion Graphics, Transitions, Keyframes & Animated Captions Engine."""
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

from scripts.grade import grade_chain
from scripts.timeline import compute_timeline_duration, overlap, rates, audio_time, video_time
from scripts.caption_fx import build_animated_captions  # noqa: E402
from scripts.gfx_render import (  # noqa: E402
    render_panel,
    render_callout,
    render_counter_strip,
    render_cta_badge,
    render_lower_third,
    render_rounded_mask,
    render_title_card,
)
from scripts.presets import load_preset  # noqa: E402
from scripts.decision_panel import single_window
from scripts.performance import preview_size, source_probe, tracked, x264_settings

from studio import run_monitored
from studio import (  # noqa: E402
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
    resource,
)

IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp'}
SUPPORTED_XFADES = {
    'fade', 'fadeblack', 'fadewhite', 'dissolve', 'slideleft', 'slideright',
    'slideup', 'slidedown', 'smoothleft', 'smoothright', 'smoothup', 'smoothdown',
    'wipeleft', 'wiperight', 'wipeup', 'wipedown', 'circleopen', 'circleclose',
    'radial', 'zoomin', 'hblur', 'pixelize',
}


def _resolve_asset(path_str):
    """Resolve an asset or media path safely as a regular non-symlink file."""
    p = Path(path_str)
    if p.parent == Path('.') and (Path('media') / path_str).exists():
        return local('media', path_str)
    raw = p if p.is_absolute() else ROOT / p
    check(not raw.is_symlink(), f'Asset must be a regular non-symlink file: {path_str}')
    resolved = raw.resolve()
    check(resolved.is_file() and resolved.is_relative_to(ROOT.resolve()),
          f'Asset must be a file inside the Studio folder: {path_str}')
    return resolved


def _check_sdr(info, name):
    """Reject HDR video: this engine tags output bt709 without tone mapping."""
    v = first(info, 'video')
    if v:
        check(v.get('color_transfer') not in ('arib-std-b67', 'smpte2084'),
              f'HDR clip, convert to SDR first: {name}')


def _easing_expr(t_var, dur, easing='cubic'):
    """Return FFmpeg expression for normalized eased progress in [0, 1]."""
    p = f'clip(({t_var})/{dur:.6f},0,1)'
    if easing == 'linear':
        return p
    if easing == 'ease_in':
        return f'pow({p},3)'
    if easing == 'ease_out':
        return f'(1-pow(1-{p},3))'
    return f'(3*pow({p},2)-2*pow({p},3))'


def _kf_lerp_expr(keyframes, field, default_val):
    """Build piecewise-linear FFmpeg expression across [{t, x, y, zoom}] keyframes."""
    if not keyframes:
        return f'{default_val:.4f}'
    pts = sorted(keyframes, key=lambda k: float(k['t']))
    expr = f'{float(pts[-1].get(field, default_val)):.4f}'
    for i in range(len(pts) - 2, -1, -1):
        t0, t1 = float(pts[i]['t']), float(pts[i + 1]['t'])
        v0 = float(pts[i].get(field, default_val))
        v1 = float(pts[i + 1].get(field, default_val))
        span = max(0.001, t1 - t0)
        seg = f'({v0:.4f}+({v1 - v0:.4f})*clip((t-{t0:.3f})/{span:.3f},0,1))'
        expr = f'if(lt(t,{t1:.3f}),{seg},{expr})'
    return expr


def _build_camera_filters(src_label, sc, w, h, src_w, src_h, preset):
    """Build fit + camera zoom/pan/keyframe/shake FFmpeg filter chain outputting WxH."""
    dur = float(sc['duration'])
    fit = sc.get('fit', 'crop')
    cam = sc.get('camera') or {}
    default_zoom = float(preset['animation_intensity'].get('motion_zoom_pct', 1.0)) if cam.get('auto_zoom') else 1.0
    z0 = float(cam.get('zoom_start', 1.0))
    z1 = float(cam.get('zoom_end', default_zoom))
    px0 = float(cam.get('pan_x_start', sc.get('x', 0.5)))
    px1 = float(cam.get('pan_x_end', px0))
    py0 = float(cam.get('pan_y_start', sc.get('y', 0.5)))
    py1 = float(cam.get('pan_y_end', py0))
    easing = cam.get('easing', preset['animation_intensity'].get('easing', 'cubic'))
    has_motion = bool(cam) and (abs(z1 - z0) > 1e-4 or abs(z0 - 1.0) > 1e-4 or abs(px1 - px0) > 1e-4 or abs(py1 - py0) > 1e-4 or cam.get('keyframes') or cam.get('shake'))

    if fit == 'blur_pad':
        e = _easing_expr('t', dur, easing)
        zoom_fg = f'({z0:.4f}+({z1 - z0:.4f})*{e})' if has_motion else '1'
        fg_scale = (
            f"scale=w='trunc({w}*{zoom_fg}/2)*2':h=-2:eval=frame:flags=bicubic,crop={w}:'min(ih,{h})'"
            if (src_w / max(1, src_h) > w / float(h))
            else f"scale=w=-2:h='trunc({h}*{zoom_fg}/2)*2':eval=frame:flags=bicubic"
        )
        if not has_motion:
            fg_scale = f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic'
        return (
            f'{src_label}split=2[bp_bg_{id(sc)}][bp_fg_{id(sc)}];'
            f'[bp_bg_{id(sc)}]scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2,'
            f'crop={w}:{h},gblur=sigma=24,eq=brightness=-0.12[bp_b_{id(sc)}];'
            f'[bp_fg_{id(sc)}]{fg_scale}[bp_f_{id(sc)}];'
            f'[bp_b_{id(sc)}][bp_f_{id(sc)}]overlay=(W-w)/2:(H-h)/2'
        )

    if fit == 'pad':
        return f'{src_label}scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black'

    # Default 'crop' with optional smooth keyframe zoom, pan, face-following, or controlled shake
    if not has_motion:
        return (
            f'{src_label}scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=bicubic,'
            f'crop={w}:{h}:(iw-{w})*{px0:.4f}:(ih-{h})*{py0:.4f}:exact=1'
        )

    e = _easing_expr('t', dur, easing)
    if cam.get('keyframes'):
        kfs = cam['keyframes']
        z_expr = _kf_lerp_expr(kfs, 'zoom', z0)
        x_expr = _kf_lerp_expr(kfs, 'x', px0)
        y_expr = _kf_lerp_expr(kfs, 'y', py0)
    else:
        z_expr = f'({z0:.4f}+({z1 - z0:.4f})*{e})'
        x_expr = f'({px0:.4f}+({px1 - px0:.4f})*{e})'
        y_expr = f'({py0:.4f}+({py1 - py0:.4f})*{e})'

    # Add tiny damped camera shake only if requested and clamped safely inside zoom margin
    shake = cam.get('shake')
    sx_off = '0'
    sy_off = '0'
    if shake:
        amp = float(shake.get('amp_px', 4.0)) * (w / 1080.0)
        freq = float(shake.get('freq_hz', 6.0))
        sx_off = f'({amp:.2f}*sin(2*PI*{freq:.2f}*t))'
        sy_off = f'({amp * 0.7:.2f}*cos(2*PI*{freq * 1.13:.2f}*t))'

    src_ratio = src_w / float(max(1, src_h))
    tgt_ratio = w / float(h)
    if src_ratio >= tgt_ratio:
        scale_cmd = f"scale=w=-2:h='trunc({h}*{z_expr}/2)*2':eval=frame:flags=bicubic"
    else:
        scale_cmd = f"scale=w='trunc({w}*{z_expr}/2)*2':h=-2:eval=frame:flags=bicubic"

    cx_cmd = f"clip((iw-{w})*{x_expr}+{sx_off},0,max(0,iw-{w}))"
    cy_cmd = f"clip((ih-{h})*{y_expr}+{sy_off},0,max(0,ih-{h}))"
    return f"{src_label}{scale_cmd},crop={w}:{h}:'{cx_cmd}':'{cy_cmd}':exact=1"


def _collect_fingerprints(cfg, preset, resolved_assets):
    """Fingerprint timeline config, preset, and all source/media/caption files."""
    fps_map = {}
    for p in sorted(set(resolved_assets), key=str):
        fps_map[str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)] = file_fingerprint(p)
    return json_sha256({
        'engine_version': 5,
        'timeline': cfg,
        'preset': preset,
        'assets': fps_map,
    })


@tracked('motion')
@single_window
def render_motion_timeline(job_name, mode='preview', hw='cpu', out_dir=None, force=False):
    """Render a data-driven Phase 4 JSON timeline into preview, or final1080."""
    job_file = local('jobs', job_name)
    stem = job_file.stem
    check(re.fullmatch('[A-Za-z0-9_-]+', stem), 'Use a simple job filename')
    cfg = json.loads(job_file.read_text(encoding='utf-8'))

    preset = load_preset(cfg.get('preset', 'gujarati_social'), cfg.get('preset_overrides'))
    fps_num, fps_expr = parse_fps(cfg.get('fps', 30))
    layout = cfg.get('layout', 'vertical')
    base_w, base_h = LAYOUT_DIMS[layout]
    scale_factor = 1.0
    if mode == 'preview':
        graphics = bool(cfg.get('overlays') or cfg.get('captions') or layout == 'feed'
                        or any(sc.get('pip') or sc.get('type') == 'title_card'
                               for sc in cfg.get('scenes', [])))
        w, h = preview_size(base_w, base_h, graphics=graphics)
        scale_factor = w / base_w
        default_dir = 'previews'
    else:
        check(mode == 'final1080', 'mode must be preview, or final1080')
        w, h = base_w, base_h
        default_dir = 'exports'

    target_dir = Path(out_dir or default_dir)
    check(not target_dir.is_symlink(), 'No symlink output directories')
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / f'{stem}-{mode}.mp4'
    if force:
        # Keep published outputs immutable, even when a fresh render is requested.
        n = 1
        while dest.exists() or dest.is_symlink():
            n += 1
            dest = target_dir / f'{stem}-{mode}-v{n}.mp4'
    check(not dest.exists() and not dest.is_symlink(), f'Output already exists: {dest}. Use a new versioned job name.')

    scenes = cfg['scenes']
    expected_total = compute_timeline_duration(scenes, preset)
    if cfg.get('duration') is not None:
        check(abs(expected_total - float(cfg['duration'])) < 0.08, f'Timeline scenes total {expected_total:.3f}s != declared {cfg["duration"]}s')

    analysis_dir = Path('analysis') / stem
    analysis_dir.mkdir(parents=True, exist_ok=True)

    from scripts.preflight import preflight
    preflight('motion', job_file, cfg)
    from scripts.workflow import Workflow
    workflow = Workflow(job_file, 'motion', cfg, mode)
    from scripts import cleanup
    started = cleanup.begin(stem)
    generated = []
    # Track all input files for checkpoint/fingerprint validation
    asset_paths = []
    in_args = []
    filters = []
    next_in = 0

    def _add_still_input(path_str, dur_s):
        nonlocal next_in
        p = _resolve_asset(path_str)
        asset_paths.append(p)
        idx = next_in
        next_in += 1
        in_args.extend(['-threads', '1', '-loop', '1', '-framerate', fps_expr, '-t', f'{dur_s:.6f}', '-i', str(p)])
        return idx

    def _add_video_input(path_str, start_s=0.0, dur_s=None, loop=False):
        nonlocal next_in
        p = _resolve_asset(path_str)
        asset_paths.append(p)
        idx = next_in
        next_in += 1
        args = ['-threads', '1', '-protocol_whitelist', 'file']
        if loop:
            args += ['-stream_loop', '-1']
        if start_s > 0:
            args += ['-ss', f'{start_s:.6f}']
        if dur_s is not None:
            args += ['-t', f'{dur_s:.6f}']
        args += ['-i', str(p)]
        in_args.extend(args)
        info = source_probe(p, probe)
        _check_sdr(info, path_str)
        return idx, info

    # 1. Build base visual + audio stream per scene
    scene_v = []
    scene_a = []
    scene_durs = []
    has_real_audio = False

    for i, sc in enumerate(scenes):
        dur = float(sc['duration'])
        scene_durs.append(dur)
        stype = sc.get('type', 'auto')
        fit = sc.get('fit', 'crop')

        parts = rates(sc)
        retime = any(u != 1 or v != 1 for _,_,_,_,u,v in parts)
        if retime:
            check(stype != 'title_card' and fit not in ('split_v','split_h')
                  and Path(sc['source']).suffix.lower() not in IMAGE_EXTS,
                  'Speed changes require a single video scene')
        if stype == 'title_card':
            card_png = render_title_card(
                sc.get('title', ''),
                subtitle=sc.get('subtitle', ''),
                badge=sc.get('badge', ''),
                width=w,
                height=h,
                preset_name=sc.get('preset', preset['name']),
                transparent=False,
            )
            generated.append(card_png)
            idx = _add_still_input(card_png, dur)
            sw, sh = w, h
            has_audio = False
            v_expr = _build_camera_filters(f'[{idx}:v:0]', sc, w, h, sw, sh, preset)
        elif fit in ('split_v', 'split_h'):
            src1 = _resolve_asset(sc['source'])
            src2 = _resolve_asset(sc['source2'])
            asset_paths.extend([src1, src2])
            if src1.suffix.lower() in IMAGE_EXTS:
                i1 = _add_still_input(str(src1), dur)
                has_a1 = False
            else:
                i1, d1 = _add_video_input(str(src1), float(sc.get('start', 0)), dur)
                has_a1 = first(d1, 'audio') is not None
            has_a2 = False
            if src2.suffix.lower() in IMAGE_EXTS:
                i2 = _add_still_input(str(src2), dur)
            else:
                i2, d2 = _add_video_input(str(src2), float(sc.get('start2', 0)), dur)
                has_a2 = first(d2,'audio') is not None

            half_w = w if fit == 'split_v' else (w // 2 - 2)
            half_h = (h // 2 - 2) if fit == 'split_v' else h
            bar_w, bar_h = (w, 4) if fit == 'split_v' else (4, h)
            div_in = next_in
            next_in += 1
            in_args.extend(['-f', 'lavfi', '-t', f'{dur:.6f}', '-i', f"color=c={preset['colors']['primary']}:s={bar_w}x{bar_h}:r={fps_expr}"])

            def _split_half(in_idx, tag, fit_kind):
                if fit_kind == 'blur_pad':
                    return (
                        f'[{in_idx}:v:0]setpts=PTS-STARTPTS,fps={fps_expr},split=2[{tag}_bg][{tag}_fg];'
                        f'[{tag}_bg]scale={half_w}:{half_h}:force_original_aspect_ratio=increase:force_divisible_by=2,crop={half_w}:{half_h},gblur=sigma=22,eq=brightness=-0.12[{tag}_b];'
                        f'[{tag}_fg]scale={half_w}:{half_h}:force_original_aspect_ratio=decrease:force_divisible_by=2[{tag}_f];'
                        f'[{tag}_b][{tag}_f]overlay=(W-w)/2:(H-h)/2[{tag}]'
                    )
                return f'[{in_idx}:v:0]setpts=PTS-STARTPTS,fps={fps_expr},scale={half_w}:{half_h}:force_original_aspect_ratio=increase:force_divisible_by=2,crop={half_w}:{half_h}[{tag}]'

            filters.append(_split_half(i1, f'sp1_{i}', sc.get('split1_fit', 'crop')))
            filters.append(_split_half(i2, f'sp2_{i}', sc.get('split2_fit', 'crop')))
            if fit == 'split_v':
                filters.append(f'[sp1_{i}][{div_in}:v:0][sp2_{i}]vstack=inputs=3[sp_m_{i}]')
            else:
                filters.append(f'[sp1_{i}][{div_in}:v:0][sp2_{i}]hstack=inputs=3[sp_m_{i}]')
            v_expr = f'[sp_m_{i}]scale={w}:{h}:flags=bicubic'
            track = sc.get('split_audio','first')
            check(track in ('first','second','mix'),'split_audio must be first, second or mix')
            if track == 'mix':
                check(has_a1 and has_a2,'Mix requires sound on both sources')
            if track == 'second':
                check(has_a2,'Second source has no sound')
            idx = i2 if track=='second' else i1
            has_audio = has_a2 if track=='second' else has_a1
        else:
            src_p = _resolve_asset(sc['source'])
            if src_p.suffix.lower() in IMAGE_EXTS:
                idx = _add_still_input(str(src_p), dur)
                info = source_probe(src_p, probe)
                sv = first(info, 'video')
                sw, sh = int(sv['width']), int(sv['height'])
                has_audio = False
            else:
                start = float(sc.get('start',0))
                check(start >= 0, 'Negative source start')
                idx, info = _add_video_input(str(src_p), start, parts[-1][3])
                sv = first(info, 'video')
                sw, sh, _ = display_size(sv)
                has_audio = first(info, 'audio') is not None
            v_in = f'[{idx}:v:0]'
            if retime:
                check(start + parts[-1][3] <= float(sv.get('duration',info['format']['duration']))+.025,
                      f'Scene {i} speed curve exceeds source')
                curve = video_time(parts,fps_expr,sc.get('smooth',False))
                filters.append(f'{v_in}{curve}[speed{i}]')
                v_in = f'[speed{i}]'
            v_expr = _build_camera_filters(v_in, sc, w, h, sw, sh, preset)

        if mode == 'preview':
            v_expr = v_expr.replace('flags=bicubic', 'flags=fast_bilinear')
        # Normalize base scene stream
        filters.append(f'{v_expr},setpts=PTS-STARTPTS,fps={fps_expr},setsar=1,format=rgba[sc_base_{i}]')
        cur_label = f'[sc_base_{i}]'

        # Optional B-Roll overlay with mask reveal or smooth fade
        if sc.get('broll'):
            br = sc['broll']
            br_s = float(br.get('rel_start', 0.0))
            br_e = float(br.get('rel_end', dur))
            br_dur = max(0.3, br_e - br_s)
            br_p = _resolve_asset(br['source'])
            if br_p.suffix.lower() in IMAGE_EXTS:
                bi = _add_still_input(str(br_p), br_dur)
            else:
                bi, _ = _add_video_input(str(br_p), float(br.get('start', 0.0)), br_dur)
            br_chain = (
                f'[{bi}:v:0]setpts=PTS-STARTPTS,fps={fps_expr},'
                f'scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2,crop={w}:{h},format=rgba'
            )
            if br.get('mask_reveal') == 'wipe_left':
                mi = next_in
                next_in += 1
                in_args += ['-f', 'lavfi', '-t', f'{br_dur:.6f}', '-i', f'color=c=black:s={w}x{h}:r={fps_expr}']
                filters.append(f"{br_chain}[br_fg_{i}]")
                filters.append(f"[{mi}:v:0]geq=lum='if(lt(X,W*clip(T/0.6,0,1)),255,0)':cb=128:cr=128,format=gray[br_m_{i}]")
                filters.append(f"[br_fg_{i}][br_m_{i}]alphamerge,fade=t=out:st={max(0, br_dur - 0.2):.3f}:d=0.2:alpha=1,setpts=PTS+{br_s:.3f}/TB[br_ov_{i}]")
            else:
                filters.append(f"{br_chain},fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st={max(0, br_dur - 0.25):.3f}:d=0.25:alpha=1,setpts=PTS+{br_s:.3f}/TB[br_ov_{i}]")
            filters.append(f"{cur_label}[br_ov_{i}]overlay=0:0:eof_action=pass:enable='between(t,{br_s:.3f},{br_e:.3f})'[sc_br_{i}]")
            cur_label = f'[sc_br_{i}]'

        grade = sc.get('grade',cfg.get('grade'))
        if grade and stype != 'title_card':
            correction = grade_chain(grade, asset_paths)
            if correction:
                filters.append(f'{cur_label}{correction},format=rgba[graded{i}]')
                cur_label = f'[graded{i}]'

        # Optional Picture-in-Picture (PiP) with PangoCairo rounded alpha mask
        if sc.get('pip'):
            pip = sc['pip']
            p_s = float(pip.get('rel_start', 0.0))
            p_e = float(pip.get('rel_end', dur))
            p_dur = max(0.3, p_e - p_s)
            pip_w = max(80, (int(round(w * float(pip.get('w_frac', 0.36)))) // 2) * 2)
            pip_h = max(80, (int(round(pip_w * float(pip.get('aspect', 1.2)))) // 2) * 2)
            pip_p = _resolve_asset(pip['source'])
            if pip_p.suffix.lower() in IMAGE_EXTS:
                pi = _add_still_input(str(pip_p), p_dur)
            else:
                pi, _ = _add_video_input(str(pip_p), float(pip.get('start', 0.0)), p_dur)
            rad = max(8, int(round(int(pip.get('radius', 26)) * scale_factor)))
            mask_png = render_rounded_mask(pip_w, pip_h, radius=rad)
            generated.append(mask_png)
            mi = _add_still_input(mask_png, p_dur)
            px = int(round(w * float(pip.get('x', 0.60))))
            py = int(round(h * float(pip.get('y', 0.10))))
            filters.append(
                f'[{pi}:v:0]setpts=PTS-STARTPTS,fps={fps_expr},'
                f'scale={pip_w}:{pip_h}:force_original_aspect_ratio=increase:force_divisible_by=2,crop={pip_w}:{pip_h},format=rgba[pip_fg_{i}]'
            )
            filters.append(f'[{mi}:v:0]format=gray[pip_mk_{i}]')
            filters.append(
                f'[pip_fg_{i}][pip_mk_{i}]alphamerge,'
                f'fade=t=in:st=0:d=0.22:alpha=1,fade=t=out:st={max(0, p_dur - 0.22):.3f}:d=0.22:alpha=1,'
                f'setpts=PTS+{p_s:.3f}/TB[pip_ov_{i}]'
            )
            e_pip = _easing_expr(f't-{p_s:.3f}', 0.28, 'ease_out')
            filters.append(f"{cur_label}[pip_ov_{i}]overlay=x='{px}':y='{py}+(1-{e_pip})*{int(round(40 * scale_factor))}':eof_action=pass:enable='between(t,{p_s:.3f},{p_e:.3f})'[sc_pip_{i}]")
            cur_label = f'[sc_pip_{i}]'

        filters.append(f'{cur_label}format=yuv420p,tpad=stop_mode=clone:stop_duration=0.15,trim=duration={dur:.6f},setpts=PTS-STARTPTS[sv{i}]')
        scene_v.append(f'[sv{i}]')

        if has_audio and not sc.get('mute_source_audio'):
            has_real_audio = True
            a_in = f'[{idx}:a:0]'
            if fit in ('split_v','split_h') and track=='mix':
                for num,src in enumerate((i1,i2)):
                    filters.append(f'[{src}:a:0]asetpts=PTS-STARTPTS,aresample=48000,'
                                   f'aformat=channel_layouts=stereo[mic{i}_{num}]')
                filters.append(f'[mic{i}_0][mic{i}_1]amix=inputs=2:duration=longest:normalize=1[mics{i}]')
                a_in = f'[mics{i}]'
            if retime:
                a_in = audio_time(filters,a_in,parts,f'tempo{i}')
            filters.append(
                f'{a_in}asetpts=PTS-STARTPTS,aresample=48000,'
                f'aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS[sa{i}]'
            )
        else:
            filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS[sa{i}]')
        scene_a.append(f'[sa{i}]')

    # 2. Chain scenes with xfade + synced acrossfade (or concat for hard cuts)
    cur_v = scene_v[0]
    cur_a = scene_a[0]
    acc_dur = scene_durs[0]
    for i in range(1, len(scenes)):
        sc = scenes[i]
        tr = sc.get('transition_in')
        if tr:
            tr_type = tr.get('type', preset['transitions']['default_type'])
            if tr_type == 'mask_wipe':
                tr_type = 'wipeleft'
            check(tr_type in SUPPORTED_XFADES, f'Unsupported transition: {tr_type}')
            tr_dur = overlap(sc, preset)
            offset = acc_dur - tr_dur
            filters.append(f'{cur_v}settb=AVTB[prev{i}];{scene_v[i]}settb=AVTB[next{i}];[prev{i}][next{i}]xfade=transition={tr_type}:duration={tr_dur:.6f}:offset={offset:.6f}[xv{i}]')
            filters.append(f'{cur_a}{scene_a[i]}acrossfade=d={tr_dur:.6f}:c1=tri:c2=tri[xa{i}]')
            acc_dur += scene_durs[i] - tr_dur
        else:
            filters.append(f'{cur_v}{cur_a}{scene_v[i]}{scene_a[i]}concat=n=2:v=1:a=1[xv{i}][xa{i}]')
            acc_dur += scene_durs[i]
        cur_v = f'[xv{i}]'
        cur_a = f'[xa{i}]'

    filters.append(f'{cur_v}fps={fps_expr},tpad=stop_mode=clone:stop_duration=0.12,trim=duration={acc_dur:.6f},format=rgba[tl_base]')
    cur_tl = '[tl_base]'

    # 3. Timeline Overlays (Lower thirds, Callouts, Titles, Counters, CTA Badges, Progress Bar)
    for ov_idx, ov in enumerate(cfg.get('overlays', [])):
        kind = ov['type']
        t0 = float(ov['start'])
        t1 = float(ov['end'])
        ov_dur = max(0.25, t1 - t0)
        ov_preset = ov.get('preset', preset['name'])

        if kind == 'progress_bar':
            bar_h = max(4, int(round(int(ov.get('height', 10)) * scale_factor)))
            bar_y = 0 if ov.get('position', 'top') == 'top' else (h - bar_h)
            bar_col = ov.get('color', preset['colors']['primary'])
            bi = next_in
            next_in += 1
            in_args.extend(['-f', 'lavfi', '-t', f'{ov_dur:.6f}', '-i', f'color=c={bar_col}:s={w}x{bar_h}:r={fps_expr}'])
            filters.append(f"[{bi}:v:0]format=rgba,setpts=PTS+{t0:.3f}/TB[ov_pb_{ov_idx}]")
            filters.append(
                f"{cur_tl}[ov_pb_{ov_idx}]overlay=x='-W+W*clip((t-{t0:.3f})/{ov_dur:.6f},0,1)':y={bar_y}:"
                f"eof_action=pass:enable='between(t,{t0:.3f},{t1:.3f})'[tl_pb_{ov_idx}]"
            )
            cur_tl = f'[tl_pb_{ov_idx}]'
            continue

        if kind == 'counter':
            cw = max(120, (int(round(int(ov.get('width', 380)) * scale_factor)) // 2) * 2)
            ch = max(50, (int(round(int(ov.get('height', 150)) * scale_factor)) // 2) * 2)
            seq_dir, n_frames = render_counter_strip(
                int(ov.get('start_val', 0)),
                int(ov.get('end_val', 100)),
                duration=min(ov_dur, float(ov.get('count_duration', ov_dur))),
                fps=fps_num,
                prefix=ov.get('prefix', ''),
                suffix=ov.get('suffix', ''),
                label=ov.get('label', ''),
                width=cw,
                height=ch,
                preset_name=ov_preset,
                easing=ov.get('easing', 'cubic'),
            )
            generated.extend(Path(seq_dir) / f'frame_{n:04d}.png' for n in range(n_frames))
            ci = next_in
            next_in += 1
            in_args += ['-framerate', fps_expr, '-i', str(Path(seq_dir) / 'frame_%04d.png')]
            # Hold final frame for remaining overlay duration using tpad
            rem_hold = max(0.0, ov_dur - float(ov.get('count_duration', ov_dur)))
            pad_f = f',tpad=stop_mode=clone:stop_duration={rem_hold + 0.1:.3f}' if rem_hold > 0 else ',tpad=stop_mode=clone:stop_duration=0.1'
            x_px = int(round(w * float(ov.get('x', 0.5)) - cw / 2.0))
            y_px = int(round(h * float(ov.get('y', 0.25)) - ch / 2.0))
            filters.append(
                f'[{ci}:v:0]format=rgba{pad_f},trim=duration={ov_dur:.6f},'
                f'fade=t=in:st=0:d=0.18:alpha=1,fade=t=out:st={max(0, ov_dur - 0.18):.3f}:d=0.18:alpha=1,'
                f'setpts=PTS+{t0:.3f}/TB[ov_cnt_{ov_idx}]'
            )
            filters.append(f"{cur_tl}[ov_cnt_{ov_idx}]overlay={x_px}:{y_px}:eof_action=pass:enable='between(t,{t0:.3f},{t1:.3f})'[tl_cnt_{ov_idx}]")
            cur_tl = f'[tl_cnt_{ov_idx}]'
            continue

        # Static cached PangoCairo RGBA sprites (lower_third, callout, cta_badge, title_overlay)
        if kind in ('chapter','metric','quote'):
            gw = int(w * float(ov.get('w_frac',.86))) // 2 * 2
            gh = int(gw * float(ov.get('aspect',.28))) // 2 * 2
            x_px = round((w-gw)*float(ov.get('x',.5)))
            y_px = round(h*float(ov.get('y',.20))-gh/2)
            check(120<=gw<=w and 48<=gh<=h and 0<=x_px<=w-gw and 0<=y_px<=h-gh,
                  f'Move or resize {kind} to fit the frame')
            png_p = render_panel(kind,ov['title'],ov.get('detail',''),ov.get('value',1),gw,gh,ov_preset)
        elif kind == 'lower_third':
            gw = max(200, (int(round(int(ov.get('width', 920)) * scale_factor)) // 2) * 2)
            gh = max(48, (int(round(int(ov.get('height', 168)) * scale_factor)) // 2) * 2)
            png_p = render_lower_third(ov['title'], ov.get('subtitle', ''), width=gw, height=gh, preset_name=ov_preset)
            x_px = int(round((w - gw) * float(ov.get('x', 0.5))))
            y_px = int(round(h * float(ov.get('y', 0.60))))
        elif kind == 'callout':
            gw = max(160, (int(round(int(ov.get('width', 560)) * scale_factor)) // 2) * 2)
            gh = max(40, (int(round(int(ov.get('height', 112)) * scale_factor)) // 2) * 2)
            png_p = render_callout(ov['text'], ov.get('tag', ''), width=gw, height=gh, preset_name=ov_preset)
            x_px = int(round(w * float(ov.get('x', 0.5)) - gw / 2.0))
            y_px = int(round(h * float(ov.get('y', 0.16)) - gh / 2.0))
        elif kind == 'cta_badge':
            gw = max(180, (int(round(int(ov.get('width', 640)) * scale_factor)) // 2) * 2)
            gh = max(40, (int(round(int(ov.get('height', 110)) * scale_factor)) // 2) * 2)
            png_p = render_cta_badge(ov.get('text', 'ફોલો અને સબ્સ્ક્રાઇબ કરો'), width=gw, height=gh, preset_name=ov_preset)
            x_px = int(round(w * float(ov.get('x', 0.5)) - gw / 2.0))
            y_px = int(round(h * float(ov.get('y', 0.72)) - gh / 2.0))
        elif kind == 'image_overlay':
            img_src = _resolve_asset(ov.get('file') or ov['image'])
            png_p = str(img_src)
            gw, gh = w, h
            x_px, y_px = 0, 0
        else:
            check(kind == 'title_overlay', f'Unknown overlay type: {kind}')
            gw, gh = w, h
            png_p = render_title_card(ov['title'], ov.get('subtitle', ''), ov.get('badge', ''), width=w, height=h, preset_name=ov_preset, transparent=True)
            x_px, y_px = 0, 0

        if kind != 'image_overlay':
            generated.append(png_p)
        oi = _add_still_input(png_p, ov_dur)
        is_image = kind == 'image_overlay'
        enter = ov.get('enter_anim', 'none' if is_image else 'slide_up')
        slide_px = int(round(int(ov.get('slide_px', 44)) * scale_factor))
        e_in = _easing_expr(f't-{t0:.3f}', min(0.32, ov_dur / 2.0), 'ease_out')
        y_expr = f'{y_px}+(1-{e_in})*{slide_px}' if enter == 'slide_up' else f'{y_px}'
        scale_f = f',scale={gw}:{gh}:flags=bicubic' if kind == 'image_overlay' else ''
        fade_f = (
            f'fade=t=in:st=0:d=0.22:alpha=1,fade=t=out:st={max(0, ov_dur - 0.18):.3f}:d=0.18:alpha=1,'
            if ov.get('fade', not is_image) else ''
        )
        filters.append(
            f'[{oi}:v:0]format=rgba{scale_f},{fade_f}setpts=PTS+{t0:.3f}/TB[ov_sp_{ov_idx}]'
        )
        filters.append(f"{cur_tl}[ov_sp_{ov_idx}]overlay=x='{x_px}':y='{y_expr}':eof_action=pass:enable='between(t,{t0:.3f},{t1:.3f})'[tl_sp_{ov_idx}]")
        cur_tl = f'[tl_sp_{ov_idx}]'

    # 4. Animated Captions (ASS via libass/HarfBuzz)
    if cfg.get('captions'):
        cap = cfg['captions']
        if cap.get('transcripts'):
            from scripts.timeline import sync_motion
            from scripts.transcribe import _load_speech_map
            paths = [_resolve_asset(p) for p in cap['transcripts']]
            asset_paths.extend(paths)
            mapping = _load_speech_map(None,paths,[],auto_discover=False)
            cap_src = sync_motion(cfg,mapping)
            check(cap_src,'No speech matched these sources and time ranges')
        else:
            cap_src = cap.get('events') or str(_resolve_asset(cap['source']))
        if isinstance(cap_src, str):
            asset_paths.append(Path(cap_src))
        ass_out = analysis_dir / f'{stem}_{mode}.ass'
        srt_out = Path('jobs') / f'{stem}.srt' if not (Path('jobs') / f'{stem}.srt').exists() else (analysis_dir / f'{stem}_{mode}.srt')
        build_animated_captions(
            cap_src,
            ass_out,
            out_srt=srt_out,
            preset_name=preset['name'],
            preset_overrides=cap.get('preset_overrides'),
            animation=cap.get('animation'),
            layout=layout,
            width=w,
            height=h,
        )
        filters.append(f"{cur_tl}format=yuv420p,ass={escape_filter_path(str(ass_out))}[v_final_cpu]")
    else:
        filters.append(f'{cur_tl}format=yuv420p[v_final_cpu]')

    # 5. Audio Mixing (Music bed + SFX cues + Voice ducking + Loudnorm)
    audio_cfg = cfg.get('audio') or {}
    mix_inputs = [cur_a]
    if audio_cfg.get('music'):
        has_real_audio = True
        m = audio_cfg['music']
        mi, _ = _add_video_input(m['file'], float(m.get('start', 0.0)), acc_dur, loop=bool(m.get('loop', True)))
        vol_db = float(m.get('volume_db', -14.0))
        fi = float(m.get('fade_in', 0.4))
        fo = float(m.get('fade_out', 0.8))
        filters.append(
            f'[{mi}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,'
            f'atrim=duration={acc_dur:.6f},volume={vol_db:.1f}dB,'
            f'afade=t=in:st=0:d={fi:.3f},afade=t=out:st={max(0, acc_dur - fo):.3f}:d={fo:.3f}[aud_music]'
        )
        mix_inputs.append('[aud_music]')

    for s_idx, sfx in enumerate(audio_cfg.get('sfx', [])):
        has_real_audio = True
        si, s_info = _add_video_input(sfx['file'], 0.0, None, loop=False)
        delay_ms = max(0, int(round(float(sfx['at']) * 1000)))
        vol_db = float(sfx.get('volume_db', -8.0))
        filters.append(
            f'[{si}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,'
            f'volume={vol_db:.1f}dB,adelay={delay_ms}|{delay_ms},apad,atrim=duration={acc_dur:.6f}[aud_sfx_{s_idx}]'
        )
        mix_inputs.append(f'[aud_sfx_{s_idx}]')

    if len(mix_inputs) > 1:
        filters.append(f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:normalize=0[a_mixed]")
    else:
        filters.append(f'{cur_a}anull[a_mixed]')

    if audio_cfg.get('loudnorm', True) and has_real_audio:
        filters.append('[a_mixed]loudnorm=I=-16:TP=-1.0:LRA=11[normalized]')
    else:
        filters.append('[a_mixed]anull[normalized]')

    if audio_cfg.get('limiter', True) and has_real_audio:
        limit_val = float(audio_cfg.get('limit_linear', 0.79))
        filters.append(f'[normalized]alimiter=limit={limit_val:.3f}:level=0[limited]')
        norm_out = '[limited]'
    else:
        norm_out = '[normalized]'

    filters.append(f'{norm_out}aresample=48000,asetpts=N/SR/TB,apad,atrim=end_sample={round(acc_dur*48000)},asetpts=N/SR/TB[a_final]')

    # Checkpoint & Fingerprint Validation before rendering
    fp_hash = _collect_fingerprints(cfg, preset, asset_paths)
    ckpt_path = analysis_dir / 'CHECKPOINT.json'
    ckpt = {
        'status': 'in_progress',
        'job_signature': fp_hash,
        'mode': mode,
        'expected_duration': acc_dur,
        'updated_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    ckpt_path.write_text(json.dumps(ckpt, indent=2) + '\n', encoding='utf-8')

    min_mem = 1.5 if mode == 'preview' else 2.2
    resource(str(target_dir))
    _, threads = check_thermal_ram(min_mem_gib=min_mem, min_disk_gib=12.0, out_dir=str(target_dir), label=f'{stem}-{mode}')

    tmp = dest.with_suffix('.partial.mp4')
    use_vaapi = hw == 'vaapi' or (hw == 'auto' and mode == 'preview' and Path('/dev/dri/renderD128').exists())

    def _encode(vaapi_flag):
        cleanup_stale_partial(tmp)
        f_run = list(filters)
        args = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n', '-filter_complex_threads', '1']
        if vaapi_flag:
            args += ['-init_hw_device', 'vaapi=va:/dev/dri/renderD128', '-filter_hw_device', 'va']
            f_run.append('[v_final_cpu]format=nv12,hwupload[v_final]')
            v_enc = ['-c:v', 'h264_vaapi', '-qp', '24' if mode == 'preview' else '18']
        else:
            f_run.append('[v_final_cpu]null[v_final]')
            v_enc = ['-c:v', 'libx264', '-threads', str(threads), *x264_settings(mode == 'preview', 18), '-pix_fmt', 'yuv420p']

        args += in_args + [
            '-filter_complex', ';'.join(f_run),
            '-map', '[v_final]', '-map', '[a_final]',
            '-map_metadata', '-1', '-map_chapters', '-1',
            *v_enc,
            '-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
            '-c:a', 'aac', '-ar', '48000', '-b:a', '192k',
            '-movflags', '+faststart', str(tmp),
        ]
        run_monitored(args, check=True)

    try:
        try:
            workflow.encode(dest)
            _encode(use_vaapi)
        except subprocess.CalledProcessError:
            if not use_vaapi or hw == 'vaapi':
                raise
            print('Warning: VAAPI encode failed; falling back to CPU libx264.', file=sys.stderr, flush=True)
            workflow.retry()
            _encode(False)

        workflow.qc(dest)
        out_info = probe(tmp)
        ov, oa = first(out_info, 'video'), first(out_info, 'audio')
        check(ov and oa and ov['width'] == w and ov['height'] == h and ov['codec_name'] == 'h264' and oa['codec_name'] == 'aac', 'Stream verification failed')
        v_dur = float(ov['duration'])
        a_dur = float(oa['duration'])
        check(abs(v_dur - acc_dur) < 1.1/fps_num + .005 and abs(v_dur - a_dur) < 1.1/fps_num + .005, f'Duration/sync check failed: v={v_dur:.3f}, a={a_dur:.3f}, expected={acc_dur:.3f}')
        run_monitored(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', str(threads), '-i', str(tmp), '-f', 'null', '-'], check=True)
        workflow.commit(dest)
        os.link(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()

    ckpt['status'] = 'completed'
    ckpt['output'] = str(dest)
    ckpt['actual_duration'] = float(out_info['format']['duration'])
    ckpt['updated_at'] = datetime.datetime.now().isoformat(timespec='seconds')
    ckpt_path.write_text(json.dumps(ckpt, indent=2) + '\n', encoding='utf-8')
    workflow.verified(dest)
    from scripts.social_pack import after_export
    after_export(workflow, dest)
    cleanup.finish(stem, started, mode, dest, generated)
    print(f'Motion render verified: {dest} ({w}x{h}, {fps_expr} fps, {out_info["format"]["duration"]}s)')
    return str(dest)


def main():
    """CLI entrypoint for Phase 4 motion graphics timeline rendering."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('job', help='Timeline JSON filename inside jobs/')
    ap.add_argument('--mode', choices=['preview', 'final1080'], default='preview')
    ap.add_argument('--hw', choices=['cpu', 'vaapi', 'auto'], default='cpu')
    ap.add_argument('--out-dir', help='Override output directory')
    ap.add_argument('--force', action='store_true', help='Render a new numbered version if the output exists')
    a = ap.parse_args()

    with heavy_lock():
        os.nice(10)
        render_motion_timeline(a.job, mode=a.mode, hw=a.hw, out_dir=a.out_dir, force=a.force)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Stopped: interrupted by user')
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit('Stopped: ' + str(exc))
