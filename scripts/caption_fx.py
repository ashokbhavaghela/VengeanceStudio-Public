"""Animated captions engine: Unicode cluster wrapping, timing validation, and ASS/SRT export."""
import argparse
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.presets import load_preset  # noqa: E402
from studio import run_monitored
from studio import LAYOUT_DIMS, check  # noqa: E402

try:
    import icu  # type: ignore
except ImportError:
    icu = None

VIRAMAS = {'\u0ACD', '\u094D'}  # Gujarati Sign Virama, Devanagari Sign Virama


def extract_indic_clusters(text):
    """Split text into orthographic clusters keeping Gujarati/Hindi virama conjuncts intact."""
    if not text:
        return []
    raw_units = []
    if icu is not None:
        bi = icu.BreakIterator.createCharacterInstance(icu.Locale('gu'))
        bi.setText(text)
        start = 0
        for end in bi:
            raw_units.append(text[start:end])
            start = end
    else:
        cur = ''
        for ch in text:
            cat = unicodedata.category(ch)
            if cur and cat.startswith('M'):
                cur += ch
            else:
                if cur:
                    raw_units.append(cur)
                cur = ch
        if cur:
            raw_units.append(cur)

    # Bind across virama so C + virama + C (+ vowel/mark) never breaks a conjunct.
    merged = []
    i = 0
    while i < len(raw_units):
        unit = raw_units[i]
        while unit and unit[-1] in VIRAMAS and i + 1 < len(raw_units):
            i += 1
            unit += raw_units[i]
        merged.append(unit)
        i += 1
    return merged


def cluster_len(text):
    """Return orthographic cluster count of text without slicing conjuncts."""
    return len(extract_indic_clusters(text))


def wrap_caption_lines(text, max_chars=22, max_lines=2):
    """Wrap text cleanly along whole words and punctuation preserving Indic clusters."""
    words = re.sub(r'\s+', ' ', text).strip().split(' ')
    words = [w for w in words if w]
    if not words:
        return []

    total_clusters = sum(cluster_len(w) for w in words) + max(0, len(words) - 1)
    if total_clusters <= max_chars or len(words) == 1:
        return [' '.join(words)]

    # Balance across 2 lines near punctuation or visual midpoint when possible.
    if max_lines == 2 and len(words) >= 2:
        best_idx = 1
        best_score = 10 ** 9
        for i in range(1, len(words)):
            l1 = ' '.join(words[:i])
            l2 = ' '.join(words[i:])
            c1, c2 = cluster_len(l1), cluster_len(l2)
            overflow = max(0, c1 - max_chars) * 20 + max(0, c2 - max_chars) * 20
            punct_bonus = -6 if l1[-1] in ',.;!?।•' else 0
            score = abs(c1 - c2) + overflow + punct_bonus
            if score < best_score:
                best_score = score
                best_idx = i
        l1 = ' '.join(words[:best_idx])
        l2 = ' '.join(words[best_idx:])
        if cluster_len(l1) <= max_chars * 1.35 and cluster_len(l2) <= max_chars * 1.35:
            return [l1, l2]

    lines = []
    cur = []
    cur_len = 0
    for w in words:
        w_len = cluster_len(w)
        add = w_len + (1 if cur else 0)
        if cur and cur_len + add > max_chars and len(lines) < max_lines - 1:
            lines.append(' '.join(cur))
            cur = [w]
            cur_len = w_len
        else:
            cur.append(w)
            cur_len += add
    if cur:
        lines.append(' '.join(cur))
    return lines


def hex_to_ass_color(hex_str):
    """Convert #RRGGBB or #AARRGGBB (CSS alpha) into ASS &HAABBGGRR color string."""
    h = hex_str.lstrip('#')
    if len(h) == 6:
        r, g, b = h[0:2], h[2:4], h[4:6]
        return f'&H00{b}{g}{r}'.upper()
    if len(h) == 8:
        css_a = int(h[0:2], 16)
        ass_a = 255 - css_a
        r, g, b = h[2:4], h[4:6], h[6:8]
        return f'&H{ass_a:02X}{b}{g}{r}'.upper()
    raise ValueError(f'Expected #RRGGBB or #AARRGGBB, got {hex_str}')


def _fmt_ass_time(seconds):
    """Format seconds as H:MM:SS.cs for ASS dialogue lines."""
    cs_total = max(0, int(round(seconds * 100)))
    h, rem = divmod(cs_total, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f'{h:d}:{m:02d}:{s:02d}.{cs:02d}'


def _fmt_srt_time(seconds):
    """Format seconds as HH:MM:SS,mmm for SRT subtitles."""
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def parse_srt_events(srt_path):
    """Parse an existing UTF-8 SRT file into editable caption event dicts."""
    raw = Path(srt_path).read_text(encoding='utf-8-sig').strip()
    if not raw:
        return []
    blocks = re.split(r'\r?\n\s*\r?\n', raw)
    events = []
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        ts_idx = 1 if '-->' in lines[1] else (0 if '-->' in lines[0] else -1)
        if ts_idx < 0:
            continue
        m = re.match(r'(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)', lines[ts_idx])
        if not m:
            continue
        vals = [int(x) for x in m.groups()]
        t0 = vals[0] * 3600 + vals[1] * 60 + vals[2] + vals[3] / 1000.0
        t1 = vals[4] * 3600 + vals[5] * 60 + vals[6] + vals[7] / 1000.0
        txt = ' '.join(lines[ts_idx + 1:])
        events.append({'start': t0, 'end': t1, 'text': txt, 'timing_source': 'srt_segment_only', 'words': []})
    return events


def load_caption_events(source):
    """Load caption events from speech.json, .srt, or inline list."""
    if isinstance(source, list):
        return [dict(item) for item in source]
    p = Path(source)
    check(p.is_file() and not p.is_symlink(), f'Caption source not found: {source}')
    if p.suffix.lower() == '.srt':
        return parse_srt_events(p)
    doc = json.loads(p.read_text(encoding='utf-8'))
    segs = doc if isinstance(doc,list) else doc.get('segments',[])
    events = []
    for seg in segs:
        ts_src = seg.get('timing_source', 'segment_only')
        if ts_src == 'whisper_token':
            ts_src = 'whisper_token_estimated'
        events.append({
            'start': float(seg['start']),
            'end': float(seg['end']),
            'text': str(seg['text']),
            'timing_source': ts_src,
            'words': seg.get('words', []),
            'uncertain': bool(seg.get('uncertain', False)),
        })
    return events


def _measure_audio_speech_coverage(audio_path, events):
    """Check caption windows against FFmpeg silencedetect to flag speech misalignment."""
    res = run_monitored([
        'ffmpeg', '-nostdin', '-hide_banner', '-threads', '2',
        '-protocol_whitelist', 'file', '-i', str(audio_path), '-vn',
        '-af', 'silencedetect=n=-45dB:d=0.45', '-f', 'null', '-',
    ], capture_output=True, text=True, check=True)
    silences = []
    cur = None
    for ln in res.stderr.splitlines():
        ms = re.search(r'silence_start:\s*([0-9.-]+)', ln)
        if ms:
            cur = float(ms.group(1))
        me = re.search(r'silence_end:\s*([0-9.-]+)', ln)
        if me and cur is not None:
            silences.append((cur, float(me.group(1))))
            cur = None
    warnings = []
    for idx, ev in enumerate(events):
        t0, t1 = ev['start'], ev['end']
        span = max(1e-6, t1 - t0)
        ov = sum(max(0.0, min(t1, s1) - max(t0, s0)) for s0, s1 in silences)
        if ov / span >= 0.80:
            warnings.append({'index': idx, 'start': t0, 'end': t1, 'silence_ratio': round(ov / span, 2), 'text': ev['text']})
    return warnings


def validate_caption_events(events, max_cps=20.0, min_hold=0.30, audio_path=None):
    """Sort, clamp overlaps, measure reading speed, and optionally verify against speech."""
    cleaned = []
    warnings = []
    ordered = sorted(events, key=lambda e: float(e['start']))

    for idx, ev in enumerate(ordered):
        t0 = max(0.0, float(ev['start']))
        t1 = float(ev['end'])
        text = re.sub(r'\s+', ' ', str(ev['text'])).strip()
        if not text:
            continue
        if t1 <= t0:
            t1 = t0 + min_hold
        if idx + 1 < len(ordered):
            nxt0 = float(ordered[idx + 1]['start'])
            if t1 > nxt0:
                t1 = max(t0 + 0.15, nxt0)
        dur = max(0.15, t1 - t0)
        cps = cluster_len(text) / dur
        if cps > max_cps:
            warnings.append(f'Segment {idx + 1} fast reading speed ({cps:.1f} cps > {max_cps}): "{text}"')

        words = ev.get('words') or []
        timing_source = ev.get('timing_source', 'segment_only')
        if words and all(w.get('start') is not None and w.get('end') is not None for w in words):
            # Mark model-derived Whisper word timings explicitly as estimates, never exact ground truth.
            norm_words = [
                {
                    'word': str(w['word']).strip(),
                    'start': max(t0, float(w['start'])),
                    'end': min(t1, max(float(w['start']) + 0.04, float(w['end']))),
                    'timing_source': w.get('timing_source', timing_source),
                }
                for w in words if str(w.get('word', '')).strip()
            ]
        else:
            # Cluster-weighted split for visual karaoke animation only (flagged as estimated).
            tokens = [w for w in text.split(' ') if w]
            weights = [max(1, cluster_len(w)) for w in tokens]
            total_w = max(1, sum(weights))
            cur_t = t0
            norm_words = []
            for tok, wt in zip(tokens, weights):
                w_dur = dur * (wt / total_w)
                norm_words.append({
                    'word': tok,
                    'start': round(cur_t, 3),
                    'end': round(cur_t + w_dur, 3),
                    'timing_source': 'cluster_weighted_estimate',
                })
                cur_t += w_dur
            timing_source = 'cluster_weighted_estimate'

        cleaned.append({
            'start': round(t0, 3),
            'end': round(t1, 3),
            'text': text,
            'timing_source': timing_source,
            'words': norm_words,
            'cps': round(cps, 2),
        })

    silence_warnings = _measure_audio_speech_coverage(audio_path, cleaned) if audio_path else []
    return cleaned, {'reading_speed_warnings': warnings, 'silence_alignment_warnings': silence_warnings}


def _select_font_for_text(text, typo):
    """Choose primary Noto Gujarati, Devanagari, or Sans font based on text script."""
    if re.search(r'[\u0A80-\u0AFF]', text):
        return typo.get('font_gu', 'Noto Sans Gujarati')
    if re.search(r'[\u0900-\u097F]', text):
        return typo.get('font_hi', 'Noto Sans Devanagari')
    return typo.get('font_en', 'Noto Sans')


def _ass_escape(text):
    """Escape curly braces for safe ASS dialogue injection."""
    return text.replace('{', r'\{').replace('}', r'\}').replace('\n', r'\N')


def _render_dialogue_events(ev, wrapped_lines, anim, preset, cx, cy):
    """Build ASS Dialogue lines for one caption event preserving whole-word Indic shaping."""
    t0, t1 = ev['start'], ev['end']
    dur_ms = max(50, int(round((t1 - t0) * 1000)))
    timing = preset['timing']
    colors = preset['colors']
    intensity = preset['animation_intensity']
    pop_pct = int(intensity.get('scale_pop_pct', 110))
    enter_ms = min(int(timing.get('enter_ms', 140)), dur_ms // 2)
    exit_ms = min(int(timing.get('exit_ms', 100)), dur_ms // 2)

    base_ass = hex_to_ass_color(colors['caption_base'])
    hi_ass = hex_to_ass_color(colors['caption_highlight'])
    joined_display = r'\N'.join(_ass_escape(ln) for ln in wrapped_lines)

    if anim == 'fade':
        return [f"Dialogue: 0,{_fmt_ass_time(t0)},{_fmt_ass_time(t1)},Default,,0,0,0,,{{\\fad({enter_ms},{exit_ms})}}{joined_display}"]

    if anim == 'slide':
        dy = max(8, int(round((38 if intensity.get('level') == 'high' else 26) * (cy / 1450.0))))
        return [f"Dialogue: 0,{_fmt_ass_time(t0)},{_fmt_ass_time(t1)},Default,,0,0,0,,{{\\move({cx},{cy + dy},{cx},{cy},0,{enter_ms})\\fad({enter_ms},{exit_ms})}}{joined_display}"]

    if anim == 'pop':
        t_mid = max(enter_ms + 30, min(dur_ms, enter_ms + 90))
        return [f"Dialogue: 0,{_fmt_ass_time(t0)},{_fmt_ass_time(t1)},Default,,0,0,0,,{{\\pos({cx},{cy})\\fscx84\\fscy84\\t(0,{enter_ms},\\fscx{pop_pct}\\fscy{pop_pct})\\t({enter_ms},{t_mid},\\fscx100\\fscy100)\\fad(40,{exit_ms})}}{joined_display}"]

    if anim == 'bounce':
        t_a = min(dur_ms, max(60, enter_ms))
        t_b = min(dur_ms, t_a + 70)
        t_c = min(dur_ms, t_b + 70)
        return [f"Dialogue: 0,{_fmt_ass_time(t0)},{_fmt_ass_time(t1)},Default,,0,0,0,,{{\\pos({cx},{cy})\\fscx75\\fscy75\\t(0,{t_a},\\fscx{pop_pct}\\fscy{pop_pct})\\t({t_a},{t_b},\\fscx95\\fscy95)\\t({t_b},{t_c},\\fscx100\\fscy100)}}{joined_display}"]

    if anim == 'karaoke':
        # Place \kf ONLY on whole space-delimited words so HarfBuzz keeps Indic ligatures intact.
        word_iter = iter(ev['words'])
        line_tags = []
        for ln in wrapped_lines:
            tokens = [w for w in ln.split(' ') if w]
            built = []
            for tok in tokens:
                w_info = next(word_iter, None)
                cs = max(5, int(round(((w_info['end'] - w_info['start']) if w_info else 0.25) * 100)))
                built.append(f'{{\\kf{cs}}}{_ass_escape(tok)}')
            line_tags.append(' '.join(built))
        return [f"Dialogue: 0,{_fmt_ass_time(t0)},{_fmt_ass_time(t1)},Karaoke,,0,0,0,,{{\\fad({min(100, enter_ms)},{min(80, exit_ms)})}}" + r'\N'.join(line_tags)]

    if anim == 'word_highlight':
        # Emit per-word color highlight frames while preserving full line context and baseline.
        words = ev['words']
        if not words:
            return [f"Dialogue: 0,{_fmt_ass_time(t0)},{_fmt_ass_time(t1)},Default,,0,0,0,,{{\\fad({enter_ms},{exit_ms})}}{joined_display}"]
        lines_out = []
        flat_words = []
        for ln_idx, ln in enumerate(wrapped_lines):
            for tok in [w for w in ln.split(' ') if w]:
                flat_words.append((ln_idx, tok))

        for w_idx in range(min(len(words), len(flat_words))):
            w_start = words[w_idx]['start']
            w_end = words[w_idx + 1]['start'] if w_idx + 1 < len(words) else t1
            w_end = max(w_start + 0.04, min(t1, w_end))
            rebuilt_lines = [[] for _ in wrapped_lines]
            for j, (ln_idx, tok) in enumerate(flat_words):
                c_tag = f'{{\\1c{hi_ass}}}' if j == w_idx else f'{{\\1c{base_ass}}}'
                rebuilt_lines[ln_idx].append(f'{c_tag}{_ass_escape(tok)}')
            body = r'\N'.join(' '.join(parts) for parts in rebuilt_lines)
            lines_out.append(f"Dialogue: 0,{_fmt_ass_time(w_start)},{_fmt_ass_time(w_end)},Default,,0,0,0,,{{\\pos({cx},{cy})}}{body}")
        return lines_out

    raise ValueError(f'Unsupported caption animation: {anim}')


def build_animated_captions(
    source,
    out_ass,
    out_srt=None,
    preset_name='gujarati_social',
    preset_overrides=None,
    animation=None,
    layout='vertical',
    width=None,
    height=None,
    audio_path=None,
):
    """Generate editable ASS (animated) + optional SRT caption files from source events."""
    preset = load_preset(preset_name, preset_overrides)
    w, h = (width, height) if (width and height) else LAYOUT_DIMS[layout]
    typo = preset['typography']
    colors = preset['colors']
    spacing = preset['spacing']
    timing = preset['timing']
    anim = animation or timing.get('caption_anim', 'word_highlight')

    raw_events = load_caption_events(source)
    events, validation = validate_caption_events(
        raw_events,
        max_cps=float(timing.get('max_cps', 20.0)),
        min_hold=float(timing.get('min_hold_s', 0.30)),
        audio_path=audio_path,
    )

    sample_text = ' '.join(ev['text'] for ev in events)
    font_name = _select_font_for_text(sample_text, typo)
    ref_h = 1920.0 if h >= w else 1080.0
    res_scale = h / ref_h
    base_cap_sz = int(typo.get('caption_size', 48))
    if w > h:
        base_cap_sz = max(36, int(round(base_cap_sz * 0.85)))
    font_size = max(12, int(round(base_cap_sz * res_scale)))
    bold_flag = -1 if typo.get('bold', True) else 0
    margin_v = int(round(h * float(spacing.get('margin_v_pct', 0.22))))
    margin_lr = max(16, int(round(int(spacing.get('margin_lr_px', 64)) * (w / (1080.0 if h >= w else 1920.0)))))
    outline = round(max(1.0, float(spacing.get('outline', 3.0)) * res_scale), 2)
    shadow = round(max(0.0, float(spacing.get('shadow', 1.2)) * res_scale), 2)
    border_style = int(spacing.get('border_style', 1))

    c_base = hex_to_ass_color(colors['caption_base'])
    c_hi = hex_to_ass_color(colors['caption_highlight'])
    c_out = hex_to_ass_color(colors['caption_outline'])
    c_box = hex_to_ass_color(colors['caption_box'])

    header = [
        '[Script Info]',
        'ScriptType: v4.00+',
        f'PlayResX: {w}',
        f'PlayResY: {h}',
        'WrapStyle: 0',
        'ScaledBorderAndShadow: yes',
        '',
        '[V4+ Styles]',
        'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
        f'Style: Default,{font_name},{font_size},{c_base},{c_hi},{c_out},{c_box},{bold_flag},0,0,0,100,100,0,0,{border_style},{outline},{shadow},2,{margin_lr},{margin_lr},{margin_v},1',
        f'Style: Karaoke,{font_name},{font_size},{c_hi},{c_base},{c_out},{c_box},{bold_flag},0,0,0,100,100,0,0,{border_style},{outline},{shadow},2,{margin_lr},{margin_lr},{margin_v},1',
        '',
        '[Events]',
        'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text',
    ]

    cx = w // 2
    cy = h - margin_v
    max_chars = int(typo.get('max_chars_per_line', 22))
    if w > h:
        max_chars = max(max_chars, 36)

    dialogue_lines = []
    srt_lines = []
    from studio import processing_loop
    with processing_loop('captions') as tick:
        for idx, ev in enumerate(events, 1):
            tick()
            wrapped = wrap_caption_lines(ev['text'], max_chars=max_chars, max_lines=2)
            if not wrapped:
                continue
            dialogue_lines.extend(_render_dialogue_events(ev, wrapped, anim, preset, cx, cy))
            srt_lines.extend([str(idx), f"{_fmt_srt_time(ev['start'])} --> {_fmt_srt_time(ev['end'])}", '\n'.join(wrapped), ''])

    ass_path = Path(out_ass)
    ass_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path.write_text('\n'.join(header + dialogue_lines) + '\n', encoding='utf-8')

    if out_srt:
        srt_path = Path(out_srt)
        srt_path.parent.mkdir(parents=True, exist_ok=True)
        srt_path.write_text('\n'.join(srt_lines), encoding='utf-8')

    return {
        'ass': str(ass_path),
        'srt': str(out_srt) if out_srt else None,
        'animation': anim,
        'font': font_name,
        'events': len(events),
        'timing_sources': sorted({e['timing_source'] for e in events}),
        'validation': validation,
    }


def main():
    """CLI entrypoint for building editable animated ASS/SRT captions."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source', help='speech.json or .srt file')
    ap.add_argument('out_ass', help='Output .ass file')
    ap.add_argument('--out-srt', help='Optional wrapped editable .srt output')
    ap.add_argument('--preset', default='gujarati_social')
    ap.add_argument('--anim', choices=['word_highlight', 'karaoke', 'pop', 'bounce', 'fade', 'slide'])
    ap.add_argument('--layout', choices=list(LAYOUT_DIMS.keys()), default='vertical')
    ap.add_argument('--audio', help='Optional audio path to verify caption timing vs silence')
    a = ap.parse_args()
    from scripts.approval import tool
    tool('caption_fx')
    from studio import heavy_lock, check_thermal_ram
    with heavy_lock():
        check_thermal_ram(label='caption_fx')
        res = build_animated_captions(
            a.source, a.out_ass, out_srt=a.out_srt,
            preset_name=a.preset, animation=a.anim, layout=a.layout, audio_path=a.audio,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit('Stopped: ' + str(exc))
