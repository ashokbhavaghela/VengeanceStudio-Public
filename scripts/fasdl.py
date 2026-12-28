#!/usr/bin/python3
"""Batch reference import and reviewed-clip retirement."""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio import file_fingerprint

DOMAINS = ('youtube.com', 'youtu.be', 'instagram.com', 'x.com', 'twitter.com')


def supported(url):
    u = urlsplit(url)
    host = u.hostname or ''
    return (u.scheme in ('http', 'https') and not u.username
            and any(host == d or host.endswith('.' + d) for d in DOMAINS)
            and u.path not in ('', '/', '/playlist') and not u.path.startswith('/@'))


FULL_HD = 'bv[height=1080][vcodec^=avc1][ext=mp4]+ba[acodec^=mp4a][ext=m4a]/b[height=1080][vcodec^=avc1][acodec^=mp4a][ext=mp4]'


def import_clip(url, quality=FULL_HD.replace('height=1080','height<=1080')):
    if not supported(url):
        raise ValueError('YouTube, Instagram અથવા X ની વિડિયો લિંક આપો')
    refs = ROOT / 'references'
    if refs.resolve() != refs:
        raise ValueError('Linked references directory')
    refs.mkdir(exist_ok=True)
    group = refs / ('fasdl_' + uuid.uuid4().hex[:16])
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        subprocess.run(['yt-dlp', '--ignore-config', '--no-playlist', '--playlist-items', '1',
                        '--merge-output-format','mp4','--newline','--progress-delta','2', '--socket-timeout', '20', '--retries', '2',
                        '-f', quality,
                        '-o', 'clip.%(ext)s', '--', url], cwd=tmp, check=True)
        clips = [p for p in Path(tmp).glob('clip.*') if p.suffix in ('.mp4','.mkv','.webm','.mov','.m4v')]
        if len(clips) != 1:
            raise ValueError('એક સંપૂર્ણ વિડિયો મળ્યો નથી')
        clip = clips[0]
        result = subprocess.check_output(['ffprobe','-v','error','-select_streams','V:0',
                                          '-show_entries','stream=width','-of','csv=p=0',clip])
        if not result.strip():
            raise ValueError('વિડિયો મળ્યો નથી')
        if quality == FULL_HD:
            streams = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-of','json',clip]))['streams']
            if (clip.suffix != '.mp4' or not any(s.get('codec_name') == 'h264' and
                    s.get('height') == 1080 for s in streams) or
                    not any(s.get('codec_name') == 'aac' for s in streams)):
                raise ValueError('1080p AVC + AAC MP4 required')
        ready = Path(tmp) / 'ready'
        ready.mkdir()
        clip.rename(ready / clip.name)
        fp = file_fingerprint(ready / clip.name)
        (ready / '.fasdl.json').write_text(json.dumps(dict(group=group.name, source=fp)))
        ready.rename(group)
        print(group / clip.name, flush=True)


def retire(name, skill):
    if not re.fullmatch(r'fasdl_[0-9a-f]{16}', name):
        raise ValueError('Invalid import ID')
    group = ROOT / 'references' / name
    lib = ROOT / 'style_library' / name
    receipt = group / '.fasdl.json'
    if group.resolve() != group or lib.resolve() != lib or receipt.is_symlink():
        raise ValueError('Linked directory or receipt')
    record = json.loads(receipt.read_text())
    fp = record['source']
    if record['group'] != name or not re.fullmatch(r'clip\.(mp4|mkv|webm|mov|m4v)', fp['name']):
        raise ValueError('Invalid receipt')
    clip = group / fp['name']
    digest = fp['digest']
    if file_fingerprint(clip) != fp:
        raise ValueError('ક્લિપ બદલાઈ છે')
    profile = json.loads((lib / (digest + '.json')).read_text())
    entry = json.loads((lib.parent / 'EDITING_SKILLS.json').read_text())[skill]
    if (profile['source'] != fp or digest not in (lib / 'STYLE.md').read_text()
            or not (lib / (digest + '.md')).read_text().strip()
            or not (lib / (digest + '.timing.md')).read_text().strip()
            or name + '/STYLE.md' not in entry['evidence']
            or not all(k in entry for k in ('requires','avoid','needs','how','when','skip'))):
        raise ValueError('શીખેલી રીતના પુરાવા અધૂરા છે')
    subprocess.run(['gio','trash','--',clip], check=True)
    receipt.unlink()
    if not any(group.iterdir()):
        group.rmdir()
    print('Trash:', name, fp['size'], 'bytes')


def main():
    parser = argparse.ArgumentParser(description='fasdl "URL" "URL" …')
    parser.add_argument('links', nargs='*')
    parser.add_argument('--1080p', action='store_true', dest='full_hd')
    parser.add_argument('--reviewed', nargs=2, metavar=('GROUP','SKILL'))
    args = parser.parse_args()
    if args.reviewed:
        if args.links:
            parser.error('Separate review from download')
        retire(*args.reviewed)
        return 0
    links = list(dict.fromkeys(' '.join(args.links).split()))
    if not links:
        parser.print_help()
        return 1
    count = 0
    for i, url in enumerate(links, 1):
        try:
            if args.full_hd:
                import_clip(url, FULL_HD)
            else:
                import_clip(url)
            count += 1
        except (ValueError, OSError, subprocess.CalledProcessError) as error:
            print(f'લિંક {i} નિષ્ફળ', error, file=sys.stderr)
    print(f'{count}/{len(links)} તૈયાર. હવે ચેટમાં LEARN લખો.')
    return int(count != len(links))


if __name__ == '__main__':
    sys.exit(main())
