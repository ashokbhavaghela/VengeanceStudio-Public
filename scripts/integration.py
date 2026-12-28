"""Offline asset preparation only. No video, timeline, preview or export commands."""
import argparse
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import wave

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'integrations'
SAMPLES = {'earshot':'a soft success sound', 'huashu':'Studio', 'shotcraft':'Studio',
           'remotion':'નમૂનો', 'pixelfx':'ui/confetti'}


def generate(tool, text, value, frame, tmp, sample):
    out = tmp / ('asset.wav' if tool == 'earshot' else 'asset.png')
    env = dict(os.environ, TMPDIR=str(tmp), NUMBA_CACHE_DIR=str(tmp/'numba'),
               NUMBA_NUM_THREADS='1', NODE_OPTIONS='--max-old-space-size=1024')

    def run(*args, cwd=BASE):
        return subprocess.run(args, cwd=cwd, check=True, env=env,
                              timeout=100, stdout=subprocess.PIPE).stdout

    if tool == 'earshot':
        run(BASE/'earshot-env/bin/earshot', 'make', text, '-o', out)
        with wave.open(str(out)) as wav:
            data = wav.readframes(wav.getnframes())
            if not any(data) or wav.getframerate() != 48000:
                raise ValueError('Invalid or silent WAV')
        return out
    if tool == 'pixelfx':
        raw = run('node', BASE/'pixelfx/frame.mjs', text, str(frame))
        header, pixels = raw.split(b'\n', 1)
        image = Image.frombytes('RGBA', tuple(map(int, header.split())), pixels)
        if sample and raw == run('node', BASE/'pixelfx/frame.mjs', text, '4'):
            raise ValueError('No change in PixelFX frames')
        image.save(out)
    elif tool == 'huashu':
        page = (BASE/'huashu-design/assets/showcases/cover/cover-build.html').read_text()
        page = re.sub(r'<link [^>]*>', '', page)
        page = re.sub(r'<div class="desc">.*?</div>', '', page, flags=re.S)
        page = page.replace('Claude Code','Vengeance').replace('Parallel Workflow','Studio')
        page = page.replace('Parallel Architecture','').replace('>8<','>'+value+'<')
        page = page.replace('<span class="accent-letter">A</span>gent', html.escape(text))
        (tmp/'cover.html').write_text(page)
        run('/usr/bin/google-chrome','--headless','--disable-background-networking',
            '--disable-extensions','--disable-gpu','--no-first-run','--no-default-browser-check',
            '--user-data-dir='+str(tmp/'profile'),'--window-size=1200,510',
            '--screenshot='+str(out),(tmp/'cover.html').as_uri())
    else:
        png = run('node','still.cjs','Shotcraft' if tool == 'shotcraft' else 'StudioCard',
            str(frame),json.dumps(dict(title=text,value=value)),
            'check' if sample else 'asset', cwd=BASE/'motion-env')
        out.write_bytes(png)
    with Image.open(out) as image:
        expected = (1200,510) if tool == 'huashu' else (640,360) if sample else (1280,720)
        if tool != 'pixelfx' and image.size != expected:
            raise ValueError(str(image.size))
        if not image.getbbox() or image.convert('RGB').getcolors(1) is not None:
            raise ValueError('Empty frame')
    return out


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('tool', choices=SAMPLES)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check',action='store_true',help='Fixed synthetic sample only')
    mode.add_argument('--asset',help='New asset stem in assets/generated')
    cli.add_argument('--text',help='SFX prompt, short title, or PixelFX category/id')
    cli.add_argument('--value',default='01')
    cli.add_argument('--frame',type=int,default=24)
    args = cli.parse_args()
    if args.check:
        if args.text is not None or args.value != '01' or args.frame != 24:
            cli.error('Fixed sample only')
        text = SAMPLES[args.tool]
    else:
        text = args.text
        if not text or not text.strip() or text.startswith('-') or len(text)>160:
            cli.error('Supply --text')
        if args.tool == 'pixelfx':
            catalog = (BASE/'pixelfx/docs/CATALOG.md').read_text()
            if not re.fullmatch('[a-z0-9-]+/[a-z0-9-]+', text) or f'`{text}`' not in catalog:
                cli.error('Use an ID from integrations/pixelfx/docs/CATALOG.md')
            if not args.asset.startswith('pixelfx_'):
                cli.error('Use pixelfx_ prefix for planner detection')
        if not re.fullmatch('[0-9]{1,6}',args.value) or not 0 <= args.frame < 90:
            cli.error('Expected 1–6 digits and frame 0–89')
        if not re.fullmatch('[a-zA-Z0-9_-]{1,80}',args.asset):
            cli.error('Invalid asset stem')
        folder = ROOT/'assets/generated'
        dest = folder/(args.asset+('.wav' if args.tool=='earshot' else '.png'))
        if folder.resolve()!=folder or dest.exists() or dest.is_symlink():
            cli.error('Linked directory or asset already exists')
    os.nice(10)
    with tempfile.TemporaryDirectory(prefix='studio-asset-') as work:
        result = generate(args.tool,text,args.value,args.frame,Path(work),args.check)
        if args.check:
            print(args.tool,'OK',result.stat().st_size,'bytes')
        else:
            folder.mkdir(exist_ok=True)
            with result.open('rb') as src, dest.open('xb') as target:
                shutil.copyfileobj(src,target)
            print(dest.relative_to(ROOT))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc))
