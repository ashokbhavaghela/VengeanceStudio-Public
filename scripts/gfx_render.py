"""Cached PangoCairo RGBA vector graphics, lower thirds, callouts, counters & PiP masks."""
import argparse
import math
import sys
from pathlib import Path

import cairo
import gi

gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Pango, PangoCairo  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.presets import load_preset  # noqa: E402
from studio import json_sha256  # noqa: E402

CACHE_DIR = ROOT / 'assets' / 'generated'


def _hex_rgba(hex_str, default_alpha=1.0):
    """Convert #RRGGBB or #AARRGGBB to normalized (r, g, b, a)."""
    h = hex_str.lstrip('#')
    if len(h) == 6:
        return int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0, default_alpha
    if len(h) == 8:
        return int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0, int(h[6:8], 16) / 255.0, int(h[0:2], 16) / 255.0
    raise ValueError(f'Invalid hex color: {hex_str}')


def _rounded_rect(ctx, x, y, w, h, r):
    """Draw rounded rectangle path."""
    r = max(1.0, min(r, w / 2.0, h / 2.0))
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    ctx.close_path()


def _make_layout(ctx, text, font_family, px_size, bold, max_w, align=Pango.Alignment.LEFT):
    """Create PangoCairo layout using exact pixel sizing so preview & 1080p match proportionally."""
    layout = PangoCairo.create_layout(ctx)
    desc = Pango.FontDescription(font_family)
    desc.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
    desc.set_absolute_size(max(6.0, float(px_size)) * Pango.SCALE)
    layout.set_font_description(desc)
    layout.set_alignment(align)
    layout.set_width(int(max(10, max_w) * Pango.SCALE))
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    layout.set_text(text, -1)
    _, logical = layout.get_pixel_extents()
    return layout, logical.width, logical.height


def _fit_layout_in_box(ctx, text, font_family, start_px, bold, max_w, max_h, align=Pango.Alignment.LEFT):
    """Scale pixel font size down gently if wrapped text exceeds box height."""
    px = float(start_px)
    while px >= 7.0:
        lay, lw, lh = _make_layout(ctx, text, font_family, px, bold, max_w, align)
        if lh <= max_h:
            return lay, lw, lh
        px *= 0.88
    return _make_layout(ctx, text, font_family, 7.0, bold, max_w, align)


def _cached_path(spec, ext='.png'):
    """Return deterministic cache path inside assets/generated/ for graphic spec."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"{spec['kind']}_{json_sha256(spec)[:12]}{ext}"


def render_title_card(
    title,
    subtitle='',
    badge='',
    width=1080,
    height=1920,
    preset_name='gujarati_social',
    transparent=False,
    out_path=None,
    force=False,
):
    """Render styled multi-script title card or transparent hero title overlay."""
    preset = load_preset(preset_name)
    c = preset['colors']
    typo = preset['typography']
    spec = {
        'kind': 'title_card_v2', 'title': title, 'subtitle': subtitle, 'badge': badge,
        'w': width, 'h': height, 'preset': preset_name, 'transparent': transparent,
    }
    dest = Path(out_path) if out_path else _cached_path(spec)
    if dest.is_file() and not force:
        return str(dest)

    dest.parent.mkdir(parents=True, exist_ok=True)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surf)
    s = width / 1080.0

    if not transparent:
        grad = cairo.LinearGradient(0, 0, width, height)
        r0, g0, b0, _ = _hex_rgba(c['bg'])
        grad.add_color_stop_rgb(0.0, r0, g0, b0)
        grad.add_color_stop_rgb(1.0, min(1.0, r0 + 0.05), min(1.0, g0 + 0.07), min(1.0, b0 + 0.14))
        ctx.set_source(grad)
        ctx.paint()

        ctx.set_source_rgba(*_hex_rgba(c['secondary'], 0.06))
        ctx.set_line_width(max(0.8, 1.5 * s))
        step = max(24, width // 12)
        for gx in range(0, width + 1, step):
            ctx.move_to(gx, 0)
            ctx.line_to(gx, height)
        for gy in range(0, height + 1, step):
            ctx.move_to(0, gy)
            ctx.line_to(width, gy)
        ctx.stroke()

        glow = cairo.RadialGradient(width * 0.5, height * 0.44, 10 * s, width * 0.5, height * 0.44, width * 0.65)
        pr, pg, pb, _ = _hex_rgba(c['primary'])
        glow.add_color_stop_rgba(0.0, pr, pg, pb, 0.22)
        glow.add_color_stop_rgba(1.0, pr, pg, pb, 0.0)
        ctx.set_source(glow)
        ctx.paint()

    max_w = int(width * 0.84)
    t_px = float(typo['title_size']) * 1.15 * s
    s_px = float(typo['subtitle_size']) * 1.15 * s
    b_px = max(9.0, 26.0 * s)

    t_layout, _, th = _fit_layout_in_box(ctx, title, typo['font_gu'], t_px, True, max_w, height * 0.26, Pango.Alignment.CENTER)
    s_layout, _, sh = _fit_layout_in_box(ctx, subtitle, typo['font_gu'], s_px, False, max_w, height * 0.18, Pango.Alignment.CENTER) if subtitle else (None, 0, 0)
    b_layout = None
    bw, bh = 0, 0
    if badge:
        b_layout, bw, bh = _make_layout(ctx, badge, typo['font_en'], b_px, True, max_w, Pango.Alignment.LEFT)
        b_layout.set_width(-1)
        _, b_log = b_layout.get_pixel_extents()
        bw, bh = b_log.width, b_log.height

    gap1 = 30 * s
    gap2 = 24 * s
    bar_h = max(3.0, 6.0 * s)
    pill_pad_y = max(5.0, 12.0 * s)
    total_h = th + (gap2 + sh if subtitle else 0) + (bh + pill_pad_y * 2 + gap1 if badge else 0) + bar_h + gap2
    y_cur = (height - total_h) * 0.46

    if badge and b_layout:
        pill_w = min(max_w, bw + max(24.0, 68.0 * s))
        pill_h = bh + pill_pad_y * 2
        pill_x = (width - pill_w) / 2.0
        _rounded_rect(ctx, pill_x, y_cur, pill_w, pill_h, pill_h / 2.0)
        ctx.set_source_rgba(*_hex_rgba(c['primary'], 0.18))
        ctx.fill_preserve()
        ctx.set_source_rgba(*_hex_rgba(c['primary'], 0.88))
        ctx.set_line_width(max(1.0, 2.2 * s))
        ctx.stroke()
        ctx.move_to((width - bw) / 2.0, y_cur + pill_pad_y)
        ctx.set_source_rgba(*_hex_rgba(c['primary'], 1.0))
        PangoCairo.show_layout(ctx, b_layout)
        y_cur += pill_h + gap1

    bar_w = max(30, int(width * 0.14))
    _rounded_rect(ctx, (width - bar_w) / 2.0, y_cur, bar_w, bar_h, bar_h / 2.0)
    ctx.set_source_rgba(*_hex_rgba(c['primary'], 1.0))
    ctx.fill()
    y_cur += bar_h + gap2

    ctx.move_to((width - max_w) / 2.0, y_cur)
    ctx.set_source_rgba(*_hex_rgba(c['text'], 1.0))
    PangoCairo.show_layout(ctx, t_layout)
    y_cur += th + gap2

    if subtitle and s_layout:
        ctx.move_to((width - max_w) / 2.0, y_cur)
        ctx.set_source_rgba(*_hex_rgba(c['secondary'], 0.94))
        PangoCairo.show_layout(ctx, s_layout)

    surf.write_to_png(str(dest))
    return str(dest)


def render_lower_third(title, subtitle='', width=920, height=168, preset_name='gujarati_social', out_path=None, force=False):
    """Render compact RGBA lower-third graphic scaled proportionally without clipping."""
    preset = load_preset(preset_name)
    c = preset['colors']
    typo = preset['typography']
    spec = {'kind': 'lower_third_v2', 'title': title, 'subtitle': subtitle, 'w': width, 'h': height, 'preset': preset_name}
    dest = Path(out_path) if out_path else _cached_path(spec)
    if dest.is_file() and not force:
        return str(dest)

    dest.parent.mkdir(parents=True, exist_ok=True)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surf)
    s = width / 920.0

    pad_edge = max(2.0, 4.0 * s)
    rad = max(6.0, float(preset['spacing'].get('corner_radius', 18)) * s)
    _rounded_rect(ctx, pad_edge, pad_edge, width - pad_edge * 2, height - pad_edge * 2, rad)
    ctx.set_source_rgba(*_hex_rgba(c['bg'], 0.90))
    ctx.fill_preserve()
    ctx.set_source_rgba(*_hex_rgba(c['primary'], 0.55))
    ctx.set_line_width(max(1.0, 2.2 * s))
    ctx.stroke()

    bar_x = 20.0 * s
    bar_y = 20.0 * s
    bar_w = max(3.0, 10.0 * s)
    _rounded_rect(ctx, bar_x, bar_y, bar_w, height - bar_y * 2, bar_w / 2.0)
    ctx.set_source_rgba(*_hex_rgba(c['primary'], 1.0))
    ctx.fill()

    text_x = 46.0 * s
    text_w = width - text_x - 24.0 * s
    t_lay, _, th = _fit_layout_in_box(ctx, title, typo['font_gu'], 42.0 * s, True, text_w, height * 0.45)
    s_lay, _, sh = _fit_layout_in_box(ctx, subtitle, typo['font_gu'], 28.0 * s, False, text_w, height * 0.34) if subtitle else (None, 0, 0)

    gap = 6.0 * s
    total_h = th + (gap + sh if subtitle else 0)
    y0 = max(6.0 * s, (height - total_h) / 2.0)
    ctx.move_to(text_x, y0)
    ctx.set_source_rgba(*_hex_rgba(c['text'], 1.0))
    PangoCairo.show_layout(ctx, t_lay)
    if subtitle and s_lay:
        ctx.move_to(text_x, y0 + th + gap)
        ctx.set_source_rgba(*_hex_rgba(c['primary'], 0.98))
        PangoCairo.show_layout(ctx, s_lay)

    surf.write_to_png(str(dest))
    return str(dest)


def render_callout(text, tag='', width=540, height=116, preset_name='educational', out_path=None, force=False):
    """Render compact RGBA callout/label pill scaled cleanly without text clipping."""
    preset = load_preset(preset_name)
    c = preset['colors']
    typo = preset['typography']
    spec = {'kind': 'callout_v2', 'text': text, 'tag': tag, 'w': width, 'h': height, 'preset': preset_name}
    dest = Path(out_path) if out_path else _cached_path(spec)
    if dest.is_file() and not force:
        return str(dest)

    dest.parent.mkdir(parents=True, exist_ok=True)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surf)
    s = width / 540.0

    pad_e = max(2.0, 4.0 * s)
    _rounded_rect(ctx, pad_e, pad_e, width - pad_e * 2, height - pad_e * 2, max(6.0, 20.0 * s))
    ctx.set_source_rgba(*_hex_rgba(c['bg'], 0.92))
    ctx.fill_preserve()
    ctx.set_source_rgba(*_hex_rgba(c['primary'], 0.90))
    ctx.set_line_width(max(1.0, 2.5 * s))
    ctx.stroke()

    dot_x = 32.0 * s
    dot_r = max(3.5, 9.0 * s)
    ctx.arc(dot_x, height / 2.0, dot_r, 0, 2 * math.pi)
    ctx.set_source_rgba(*_hex_rgba(c['accent'], 1.0))
    ctx.fill()

    text_x = 54.0 * s
    display = f'{tag}: {text}' if tag else text
    lay, _, lh = _fit_layout_in_box(ctx, display, typo['font_gu'], 28.0 * s, True, width - text_x - 18.0 * s, height * 0.78)
    ctx.move_to(text_x, (height - lh) / 2.0)
    ctx.set_source_rgba(*_hex_rgba(c['text'], 1.0))
    PangoCairo.show_layout(ctx, lay)

    surf.write_to_png(str(dest))
    return str(dest)


def render_cta_badge(text='ફોલો અને સબ્સ્ક્રાઇબ કરો', width=620, height=110, preset_name='gujarati_social', out_path=None, force=False):
    """Render Subscribe / CTA pill with proportionally scaled vector play icon."""
    preset = load_preset(preset_name)
    c = preset['colors']
    typo = preset['typography']
    spec = {'kind': 'cta_v2', 'text': text, 'w': width, 'h': height, 'preset': preset_name}
    dest = Path(out_path) if out_path else _cached_path(spec)
    if dest.is_file() and not force:
        return str(dest)

    dest.parent.mkdir(parents=True, exist_ok=True)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surf)
    s = width / 620.0

    pad_e = max(2.0, 4.0 * s)
    _rounded_rect(ctx, pad_e, pad_e, width - pad_e * 2, height - pad_e * 2, (height - pad_e * 2) / 2.0)
    ctx.set_source_rgba(*_hex_rgba(c['primary'], 1.0))
    ctx.fill()

    cx, cy = 58.0 * s, height / 2.0
    circ_r = max(8.0, 27.0 * s)
    ctx.arc(cx, cy, circ_r, 0, 2 * math.pi)
    ctx.set_source_rgba(*_hex_rgba(c['bg'], 1.0))
    ctx.fill()
    ctx.move_to(cx - 6.5 * s, cy - 10.5 * s)
    ctx.line_to(cx + 12.5 * s, cy)
    ctx.line_to(cx - 6.5 * s, cy + 10.5 * s)
    ctx.close_path()
    ctx.set_source_rgba(*_hex_rgba(c['primary'], 1.0))
    ctx.fill()

    text_x = 102.0 * s
    lay, _, lh = _fit_layout_in_box(ctx, text, typo['font_gu'], 32.0 * s, True, width - text_x - 24.0 * s, height * 0.78)
    ctx.move_to(text_x, (height - lh) / 2.0)
    ctx.set_source_rgba(*_hex_rgba(c['bg'], 1.0))
    PangoCairo.show_layout(ctx, lay)

    surf.write_to_png(str(dest))
    return str(dest)


def render_rounded_mask(width, height, radius=28, out_path=None, force=False):
    """Render cached grayscale PNG rounded-rectangle alpha mask for PiP alphamerge."""
    spec = {'kind': 'pip_mask', 'w': width, 'h': height, 'r': radius}
    dest = Path(out_path) if out_path else _cached_path(spec)
    if dest.is_file() and not force:
        return str(dest)

    dest.parent.mkdir(parents=True, exist_ok=True)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surf)
    ctx.set_source_rgb(0, 0, 0)
    ctx.paint()
    _rounded_rect(ctx, 0, 0, width, height, radius)
    ctx.set_source_rgb(1, 1, 1)
    ctx.fill()
    surf.write_to_png(str(dest))
    return str(dest)


def render_counter_strip(
    start_val,
    end_val,
    duration=2.5,
    fps=30,
    prefix='',
    suffix='',
    label='',
    width=380,
    height=150,
    preset_name='educational',
    easing='cubic',
    force=False,
):
    """Render compact cached RGBA PNG frame sequence for animated numeric counters."""
    preset = load_preset(preset_name)
    c = preset['colors']
    typo = preset['typography']
    n_frames = max(2, int(round(duration * fps)))
    spec = {
        'kind': 'counter_v2', 's': start_val, 'e': end_val, 'dur': duration, 'fps': fps,
        'pre': prefix, 'suf': suffix, 'lbl': label, 'w': width, 'h': height,
        'preset': preset_name, 'easing': easing,
    }
    seq_dir = CACHE_DIR / f"counter_{json_sha256(spec)[:12]}"
    if seq_dir.is_dir() and len(list(seq_dir.glob('frame_*.png'))) == n_frames and not force:
        return str(seq_dir), n_frames

    seq_dir.mkdir(parents=True, exist_ok=True)
    s = width / 380.0
    val_sz = 56.0 * s
    lbl_sz = 26.0 * s
    pad_e = max(2.0, 4.0 * s)

    from studio import processing_loop
    with processing_loop('counter graphics') as tick:
        for idx in range(n_frames):
            tick()
            p = min(1.0, idx / max(1, n_frames - 1))
            if easing == 'ease_out':
                e = 1.0 - (1.0 - p) ** 3
            elif easing == 'ease_in':
                e = p ** 3
            elif easing == 'linear':
                e = p
            else:
                e = 3 * p * p - 2 * p * p * p
            cur_num = int(round(start_val + (end_val - start_val) * e))
            val_txt = f'{prefix}{cur_num}{suffix}'

            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
            ctx = cairo.Context(surf)
            _rounded_rect(ctx, pad_e, pad_e, width - pad_e * 2, height - pad_e * 2, max(6.0, 22.0 * s))
            ctx.set_source_rgba(*_hex_rgba(c['bg'], 0.92))
            ctx.fill_preserve()
            ctx.set_source_rgba(*_hex_rgba(c['primary'], 0.85))
            ctx.set_line_width(max(1.0, 2.5 * s))
            ctx.stroke()

            v_lay, _, vh = _fit_layout_in_box(ctx, val_txt, typo['font_en'], val_sz, True, width - 24.0 * s, height * 0.52, Pango.Alignment.CENTER)
            l_lay, _, lh = _fit_layout_in_box(ctx, label, typo['font_gu'], lbl_sz, True, width - 24.0 * s, height * 0.34, Pango.Alignment.CENTER) if label else (None, 0, 0)
            gap = 4.0 * s
            tot_h = vh + (gap + lh if label else 0)
            y0 = (height - tot_h) / 2.0
            ctx.move_to(12.0 * s, y0)
            ctx.set_source_rgba(*_hex_rgba(c['primary'], 1.0))
            PangoCairo.show_layout(ctx, v_lay)
            if label and l_lay:
                ctx.move_to(12.0 * s, y0 + vh + gap)
                ctx.set_source_rgba(*_hex_rgba(c['text'], 0.96))
                PangoCairo.show_layout(ctx, l_lay)
            surf.write_to_png(str(seq_dir / f'frame_{idx:04d}.png'))

    return str(seq_dir), n_frames


def render_panel(kind, title, detail, value, width, height, preset_name):
    """Three vector panels sized for vertical and wide timelines."""
    preset = load_preset(preset_name)
    colors = preset['colors']
    spec = dict(kind=kind+'_v1',title=title,detail=detail,value=value,w=width,h=height,preset=preset)
    dest = _cached_path(spec)
    if dest.is_file():
        return str(dest)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32,width,height)
    ctx = cairo.Context(surface)
    w,h = width,height
    def box(x,y,bw,bh,r,color,alpha=1.0):
        _rounded_rect(ctx,x,y,bw,bh,r)
        ctx.set_source_rgba(*_hex_rgba(colors[color],alpha))
        ctx.fill()
    def label(text,x,y,bw,bh,sz,color,bold=True):
        layout,_,lh = _fit_layout_in_box(ctx,text,preset['typography']['font_gu'],
                                         sz,bold,bw,bh)
        if lh > bh+2:
            raise ValueError(f'Shorten {kind} panel text or increase height')
        ctx.move_to(x,y+(bh-lh)/2)
        ctx.set_source_rgba(*_hex_rgba(colors[color]))
        PangoCairo.show_layout(ctx,layout)
    box(0,0,w,h,.09*h,'bg',.95)
    if kind=='chapter':
        box(.025*w,.1*h,.18*w,.8*h,.07*h,'primary')
        label(str(value),.05*w,.14*h,.14*w,.72*h,.46*h,'bg')
        label(title,.24*w,.10*h,.72*w,.48*h,.28*h,'text')
        label(detail,.24*w,.56*h,.72*w,.34*h,.18*h,'secondary',False)
    elif kind=='quote':
        box(.038*w,.12*h,.009*w,.76*h,.004*w,'secondary')
        label('“',.069*w,.09*h,.1*w,.63*h,.43*h,'primary')
        label(title,.16*w,.09*h,.80*w,.55*h,.23*h,'text')
        label(detail,.16*w,.64*h,.80*w,.26*h,.15*h,'primary',False)
    elif kind=='metric':
        pct = float(value)
        if not 0 <= pct <= 100:
            raise ValueError('Metric must be a percentage in [0,100]')
        label(title,.045*w,.07*h,.64*w,.39*h,.21*h,'text')
        label(f'{pct:g}%',.71*w,.07*h,.26*w,.39*h,.26*h,'primary')
        box(.045*w,.51*h,.91*w,.07*h,.035*h,'text',.23)
        if pct:
            box(.045*w,.51*h,.91*w*pct/100,.07*h,.035*h,'primary')
        label(detail,.045*w,.62*h,.91*w,.30*h,.16*h,'text',False)
    else:
        raise ValueError('Unsupported panel')
    surface.write_to_png(str(dest))
    return str(dest)


def main():
    """CLI smoke utility for rendering cached Phase 4 RGBA vector graphics."""
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='kind', required=True)

    p_t = sub.add_parser('title')
    p_t.add_argument('title')
    p_t.add_argument('--subtitle', default='')
    p_t.add_argument('--badge', default='')
    p_t.add_argument('--preset', default='gujarati_social')
    p_t.add_argument('--transparent', action='store_true')
    p_t.add_argument('--out')

    p_l = sub.add_parser('lower-third')
    p_l.add_argument('title')
    p_l.add_argument('--subtitle', default='')
    p_l.add_argument('--preset', default='gujarati_social')
    p_l.add_argument('--out')

    p_c = sub.add_parser('callout')
    p_c.add_argument('text')
    p_c.add_argument('--tag', default='')
    p_c.add_argument('--preset', default='educational')
    p_c.add_argument('--out')

    p_cta = sub.add_parser('cta')
    p_cta.add_argument('--text', default='ફોલો અને સબ્સ્ક્રાઇબ કરો')
    p_cta.add_argument('--preset', default='gujarati_social')
    p_cta.add_argument('--out')

    a = ap.parse_args()
    from scripts.approval import tool
    tool('gfx_render')
    from studio import heavy_lock, check_thermal_ram
    with heavy_lock():
        check_thermal_ram(label='gfx_render')
        if a.kind == 'title':
            print(render_title_card(a.title, a.subtitle, a.badge, preset_name=a.preset, transparent=a.transparent, out_path=a.out))
        elif a.kind == 'lower-third':
            print(render_lower_third(a.title, a.subtitle, preset_name=a.preset, out_path=a.out))
        elif a.kind == 'callout':
            print(render_callout(a.text, a.tag, preset_name=a.preset, out_path=a.out))
        else:
            print(render_cta_badge(a.text, preset_name=a.preset, out_path=a.out))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError) as exc:
        sys.exit('Stopped: ' + str(exc))
