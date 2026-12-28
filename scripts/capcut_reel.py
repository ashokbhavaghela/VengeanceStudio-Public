"""Prepare a vertical motion job from a reviewed presenter take and local inserts."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import check, detect_source_fps, display_size, first, local, parse_fps, probe
from scripts.timeline import compute_timeline_duration


def media(name, kind, end=0):
    check(not Path('media').is_symlink(), 'No linked media folder')
    path = local('media', name)
    info = probe(path)
    stream = first(info, kind)
    check(stream and not stream.get('disposition', {}).get('attached_pic'),
          f'Expected {kind} in {name}')
    if end:
        check(float(stream.get('duration') or info['format']['duration']) + .001 >= end,
              f'{name} needs at least {end:.3f}s of {kind}')
    return str(path), stream


def draft(a):
    check(a.start >= 0 and 4 <= a.seconds <= 180, 'Choose 4–180 seconds and a nonnegative start')
    src, video = media(a.presenter, 'video', a.start+a.seconds)
    media(a.presenter, 'audio', a.start+a.seconds)
    fps = detect_source_fps(video)
    parse_fps(fps)
    marks = a.beats or [round(a.seconds*f, 3) for f in (.23, .35, .46, .91)]
    bounds = [0, *marks, a.seconds]
    scenes = []
    for name, left, right in zip(('proof','close','question','demo','payoff'), bounds, bounds[1:]):
        dur = round(right-left, 6)
        check(dur >= .4, 'Use increasing beats with at least 0.4s per part')
        scene = dict(id=name, source=src, start=round(a.start+left, 6), duration=dur, fit=a.fit)
        if name == 'close' and a.fit == 'crop':
            scene['camera'] = dict(zoom_start=1.06, zoom_end=1.12, easing='ease_out')
        scenes.append(scene)
    for index, item in ((0,a.proof), (3,a.screen), (4,a.result)):
        if not item:
            continue
        name, offset = item
        offset = float(offset)
        check(offset >= 0, 'Insert start must be nonnegative')
        sc = scenes[index]
        path, stream = media(name, 'video', offset+sc['duration'])
        w, h, _ = display_size(stream)
        aspect = h/w
        # Keep the entire insert visible. PiP aspect is height / width.
        height_limit = .73 if index == 3 else .26
        width = min(.78, height_limit*16/9/aspect)
        check(min(width, width*aspect)*360 >= 80, 'Reframe insert before using PiP')
        sc['pip'] = dict(source=path, start=offset, rel_start=0, rel_end=sc['duration'],
                         aspect=aspect, w_frac=width, x=(1-width)/2, y=.09, radius=22)
    overlays = []
    for start, end, text in a.label:
        start, end = float(start), float(end)
        check(0 <= start < end <= a.seconds and end-start >= .4 and text.strip(),
              'Use a nonempty label visible for at least 0.4s within the edit')
        overlays.append(dict(type='callout', start=start, end=end, text=text, y=.72, width=720))
    audio = {'sfx': []}
    for at, name, db in a.sfx:
        at, db = float(at), float(db)
        check(0 <= at < a.seconds and -90 <= db <= 0, 'Check effect time and gain')
        audio['sfx'].append(dict(file=media(name,'audio')[0], at=at, volume_db=db))
    if a.music:
        audio['music'] = dict(file=media(a.music,'audio',a.seconds)[0], loop=False,
                              volume_db=-24, fade_in=.3, fade_out=.6)
    return dict(preset='gujarati_social', layout='vertical', fps=fps, scenes=scenes,
                duration=compute_timeline_duration(scenes), overlays=overlays, audio=audio)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('presenter', help='Single reviewed talking take in media/ with audio')
    p.add_argument('--job', required=True)
    p.add_argument('--seconds', type=float, required=True)
    p.add_argument('--start', type=float, default=0)
    p.add_argument('--fit', choices=['crop','pad'], default='pad')
    p.add_argument('--beats', type=float, nargs=4, metavar=('CLOSE','QUESTION','DEMO','PAYOFF'))
    for role in ['proof','screen','result']:
        p.add_argument('--'+role, nargs=2, metavar=('VIDEO','SOURCE_START'))
    p.add_argument('--label', action='append', nargs=3, default=[], metavar=('IN','OUT','TEXT'))
    p.add_argument('--sfx', action='append', nargs=3, default=[], metavar=('AT','FILE','DB'))
    p.add_argument('--music')
    a = p.parse_args()
    from scripts.approval import tool
    tool('capcut_reel')
    check(re.fullmatch('[A-Za-z0-9_-]{1,64}',a.job), 'Use a simple job stem')
    dest = Path('jobs')/(a.job+'.json')
    check(not dest.parent.is_symlink(), 'No linked job directory')
    dest.parent.mkdir(exist_ok=True)
    data = json.dumps(draft(a), indent=2, ensure_ascii=False, allow_nan=False)
    with dest.open('x', encoding='utf8') as f:
        f.write(data+'\n')
    print(f'Review {dest} before preview. Check speech, framing, label position and sound.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f'Stopped: {exc}')
