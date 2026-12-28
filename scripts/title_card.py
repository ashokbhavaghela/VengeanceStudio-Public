"""Generate Gujarati/Devanagari/English title overlays & animated cards via PangoCairo + FFmpeg."""
import argparse
import os
import subprocess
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

from studio import run_monitored
from studio import LAYOUT_DIMS, check, cleanup_stale_partial, parse_fps, probe, resource


def _hex_to_rgba(hex_color, alpha=1.0):
    """Convert #RRGGBB hex string to normalized (r, g, b, a) floats."""
    h = hex_color.lstrip('#')
    check(len(h) == 6, f'Expected #RRGGBB color, got {hex_color}')
    return int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0, alpha


def _draw_rounded_rect(ctx, x, y, w, h, r):
    """Trace a rounded rectangle path on a Cairo context."""
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -1.5708, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, 1.5708)
    ctx.arc(x + r, y + h - r, r, 1.5708, 3.1416)
    ctx.arc(x + r, y + r, r, 3.1416, 4.7124)
    ctx.close_path()


def render_png(
    text,
    out_png,
    width=1080,
    height=1920,
    font='Noto Sans Gujarati Bold 42',
    fg='#FFFFFF',
    bg='#0D1117',
    bg_alpha=0.82,
    position='lower',
    transparent=False,
):
    """Render properly shaped Gujarati/Devanagari/English text onto a PNG canvas."""
    dest = Path(out_png)
    check(not dest.exists(), f'Output exists: {dest}')
    dest.parent.mkdir(parents=True, exist_ok=True)

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)

    if not transparent:
        ctx.set_source_rgba(*_hex_to_rgba(bg, 1.0))
        ctx.paint()

    layout = PangoCairo.create_layout(ctx)
    layout.set_font_description(Pango.FontDescription(font))
    layout.set_alignment(Pango.Alignment.CENTER)
    max_text_w = int(width * 0.80)
    layout.set_width(max_text_w * Pango.SCALE)
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    layout.set_text(text, -1)

    _, logical = layout.get_pixel_extents()
    pad_x, pad_y = 36, 24
    box_w = min(width - 80, logical.width + pad_x * 2)
    box_h = logical.height + pad_y * 2
    box_x = (width - box_w) / 2.0
    if position == 'center':
        box_y = (height - box_h) / 2.0
    elif position == 'upper':
        box_y = height * 0.14
    else:
        check(position == 'lower', 'position must be lower, center, or upper')
        box_y = height * (0.72 if height > width else 0.78) - box_h / 2.0

    if transparent:
        _draw_rounded_rect(ctx, box_x, box_y, box_w, box_h, 20)
        ctx.set_source_rgba(*_hex_to_rgba(bg, bg_alpha))
        ctx.fill()

    text_x = (width - max_text_w) / 2.0
    text_y = box_y + pad_y
    ctx.move_to(text_x, text_y)
    ctx.set_source_rgba(*_hex_to_rgba(fg, 1.0))
    PangoCairo.show_layout(ctx, layout)

    surface.write_to_png(str(dest))
    print('PNG saved:', dest, f'{width}x{height}')


def render_card_mp4(text, out_mp4, layout_name='vertical', duration=3.0, fps=30, font='Noto Sans Gujarati Bold 42', fg='#FFFFFF', bg='#0D1117'):
    """Create an animated fade-in/out MP4 title card with silent 48kHz stereo audio."""
    dest = Path(out_mp4)
    check(not dest.exists(), f'Output exists: {dest}')
    check(1.0 <= duration <= 15.0, 'Card duration must be 1.0–15.0 s')
    w, h = LAYOUT_DIMS[layout_name]
    fps_num, fps_expr = parse_fps(fps)
    mem, disk = resource(str(dest.parent if dest.parent.exists() else '.'))
    check(mem >= 1.5 and disk > 12, 'Low memory or disk space')

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_png = dest.with_suffix('.tmp_card.png')
    tmp_mp4 = dest.with_suffix('.partial.mp4')
    cleanup_stale_partial(tmp_png)
    cleanup_stale_partial(tmp_mp4)

    try:
        render_png(text, str(tmp_png), width=w, height=h, font=font, fg=fg, bg=bg, position='center', transparent=False)
        fade_out_st = max(0.0, duration - 0.35)
        vf = (
            f'fps={fps_expr},format=yuv420p,setsar=1,'
            f'fade=t=in:st=0:d=0.35,fade=t=out:st={fade_out_st:.3f}:d=0.35'
        )
        run_monitored([
            'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n',
            '-framerate', fps_expr, '-loop', '1', '-t', str(duration), '-i', str(tmp_png),
            '-f', 'lavfi', '-t', str(duration), '-i', 'anullsrc=r=48000:cl=stereo',
            '-vf', vf,
            '-c:v', 'libx264', '-threads', '2', '-preset', 'veryfast', '-crf', '19', '-pix_fmt', 'yuv420p',
            '-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
            '-c:a', 'aac', '-ar', '48000', '-b:a', '192k', '-shortest',
            '-movflags', '+faststart', str(tmp_mp4),
        ], check=True)
        run_monitored(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '2', '-i', str(tmp_mp4), '-f', 'null', '-'], check=True)
        info = probe(tmp_mp4)
        os.link(tmp_mp4, dest)
        print('Card MP4 verified:', dest, f'{w}x{h}', 'fps:', fps_num, 'duration:', info['format']['duration'])
    finally:
        for f in (tmp_png, tmp_mp4):
            if f.exists():
                f.unlink()


def main():
    """CLI entrypoint for Gujarati/Hindi/English PNG overlays and animated card clips."""
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_png = sub.add_parser('png', help='Generate transparent or solid PNG overlay')
    p_png.add_argument('text')
    p_png.add_argument('output')
    p_png.add_argument('--layout', choices=list(LAYOUT_DIMS.keys()), default='vertical')
    p_png.add_argument('--font', default='Noto Sans Gujarati Bold 42')
    p_png.add_argument('--fg', default='#FFFFFF')
    p_png.add_argument('--bg', default='#0D1117')
    p_png.add_argument('--position', choices=['lower', 'center', 'upper'], default='lower')
    p_png.add_argument('--transparent', action='store_true')

    p_card = sub.add_parser('card', help='Generate animated fade-in/out MP4 title card')
    p_card.add_argument('text')
    p_card.add_argument('output')
    p_card.add_argument('--layout', choices=list(LAYOUT_DIMS.keys()), default='vertical')
    p_card.add_argument('--duration', type=float, default=3.0)
    p_card.add_argument('--fps', type=str, default='30')
    p_card.add_argument('--font', default='Noto Sans Gujarati Bold 42')
    p_card.add_argument('--fg', default='#FFFFFF')
    p_card.add_argument('--bg', default='#0D1117')

    a = ap.parse_args()
    from scripts.approval import tool
    tool('title_card')
    from studio import heavy_lock, check_thermal_ram
    with heavy_lock():
        check_thermal_ram(label='title_card')
        os.nice(10)
        if a.cmd == 'png':
            w, h = LAYOUT_DIMS[a.layout]
            render_png(a.text, a.output, width=w, height=h, font=a.font, fg=a.fg, bg=a.bg, position=a.position, transparent=a.transparent)
        else:
            render_card_mp4(a.text, a.output, a.layout, a.duration, a.fps, a.font, a.fg, a.bg)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Stopped: interrupted by user')
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit('Stopped: ' + str(exc))
