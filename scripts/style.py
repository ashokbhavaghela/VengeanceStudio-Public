"""Learn local reference styles and suggest edit timing for new footage."""
import argparse
import json
import math
import os
import re
import subprocess
import sys
from bisect import bisect_left
from pathlib import Path
from statistics import median
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import techniques
from studio import (VENV_PYTHON, check, check_thermal_ram, display_size,
                    file_fingerprint, first, heavy_lock, local, probe, run_monitored)

LIB = Path('style_library')
COURSE_GUIDES = {'editing_course_2026': 'base', 'capcut_mobile': 'capcut'}
EXT = {'.mov', '.mp4', '.mkv', '.webm', '.m4v', '.avi', '.mts', '.3gp'}
FILTER = ("fps=15,scale='min(480,iw)':'min(480,ih)':force_original_aspect_ratio=decrease:"
          "force_divisible_by=2,format=yuv420p,scdet=threshold=9,blackdetect=d=0.15,"
          "fps=1,signalstats,metadata=print:key=lavfi.signalstats.YAVG,"
          "metadata=print:key=lavfi.signalstats.SATAVG")


def folder(root, name):
    check(re.fullmatch('[a-zA-Z0-9_-]{1,64}', name), 'Use letters A-Z, digits, _ or -')
    path = root / name
    check(not root.is_symlink() and not path.is_symlink(), 'Linked folders are unsupported')
    return path


def save(path, doc):
    write_new(path, json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def write_new(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / (uuid4().hex + '.part')
    with tmp.open('x', encoding='utf8') as f:
        f.write(data)
    check(not path.exists() and not path.is_symlink(), 'Choose a new version')
    tmp.rename(path)


def describe(path):
    info = probe(path.resolve())
    v = first(info, 'video')
    check(v and not v.get('disposition', {}).get('attached_pic'), 'Missing video')
    w, h, _ = display_size(v)
    duration = round(float(v.get('duration') or info['format']['duration']), 3)
    check(0 < duration < math.inf, 'Invalid video duration')
    return dict(duration=duration, width=w, height=h, fps=v.get('avg_frame_rate'),
                layout='vertical' if h>w else 'wide' if w>h else 'square',
                audio=first(info, 'audio') is not None)


def parse_log(log, duration):
    def values(expr):
        return [float(x) for x in re.findall(expr, log, re.M)]

    def typical(key):
        samples = values(r'^\[Parsed_metadata_.*?\] lavfi.signalstats\.' + key + r'=([\d.]+)')
        return round(median(samples), 2) if samples else None

    cuts = []
    for t in values(r'^\[scdet @ .*?\].*?lavfi\.scd\.time:\s*([\d.]+)'):
        if 0 < t < duration and (not cuts or t-cuts[-1] >= .12):
            cuts.append(round(t, 3))
    bounds = [0, *cuts, duration]
    spans = [round(b-a, 3) for a,b in zip(bounds, bounds[1:])]
    pauses = values(r'^\[silencedetect @ .*?\] silence_start: ([\d.]+)')
    ends = values(r'^\[silencedetect @ .*?\] silence_end: ([\d.]+)')
    loudness = values(r'^\s+I:\s+(-?[\d.]+) LUFS')
    black = re.findall(r'^\[blackdetect @ .*?\] black_start:([\d.]+) black_end:([\d.]+)', log, re.M)
    samples = values(r'^\[Parsed_metadata_.*?\] lavfi.signalstats.YAVG=([\d.]+)')
    check(abs(len(samples)-duration) <= 2, 'Decoded timeline differs from metadata, inspect source')
    return dict(cuts=cuts, median_shot_s=round(median(spans), 3),
                cuts_per_min=round(60*len(cuts)/duration, 2),
                silence_s=list(zip(pauses, ends)), integrated_lufs=loudness[-1] if loudness else None,
                black_s=[[float(a),float(b)] for a,b in black],
                median_luma=typical('YAVG'), median_saturation=typical('SATAVG'))


def measure(path, info):
    _, threads = check_thermal_ram(min_mem_gib=1.5, label='style')
    # Stream a scaled proxy straight through the filters, without writing media.
    cmd = ['ffmpeg','-nostdin','-hide_banner','-nostats','-xerror','-threads',str(threads),
           '-filter_threads','1','-protocol_whitelist','file','-i',str(path.resolve()),
           '-map','0:v:0','-vf',FILTER]
    if info['audio']:
        cmd += ['-map','0:a:0','-af','silencedetect=n=-42dB:d=0.3,ebur128=framelog=verbose']
    result = run_monitored(cmd+['-f','null','-'], capture_output=True, check=True,
                           text=True, errors='replace')
    stats = parse_log(result.stderr, info['duration'])
    check(info['duration'] < 1 or stats['median_luma'] is not None, 'Missing video samples')
    stats['pulse'] = None
    if info['audio'] and info['duration'] >= 3 and VENV_PYTHON.is_file():
        span = min(60, info['duration'])
        res = run_monitored([str(VENV_PYTHON), str(ROOT/'scripts/rhythm.py'), 'beats',
                             str(span), str(path.resolve())], capture_output=True, text=True)
        if res.returncode == 0:
            beat = json.loads(res.stdout)
            hits = [t for t in stats['cuts'] if t < span and
                    any(abs(t-b) <= .09 for b in beat['beats'])]
            stats['pulse'] = dict(sample_s=span, estimated_bpm=beat['bpm'], nearby_cuts=hits)
    return stats


def report(dest, row):
    path = dest.with_suffix('.timing.md')
    if path.exists():
        return
    d, cuts = row['duration'], row['cuts']
    edges = [0, *cuts, d]
    spans = [round(b-a, 3) for a, b in zip(edges, edges[1:])]
    intro = spans[0]
    lines = ['# કટ અને સમયનો અંદાજ', '',
             f"કુલ {d} સેકન્ડમાં {len(cuts)} સંભવિત કટ. શૉટની મધ્યક લંબાઈ {row['median_shot_s']} સેકન્ડ.",
             f"પહેલો શૉટ {intro} અને છેલ્લો {spans[-1]} સેકન્ડ.",
             'શરૂઆતમાં શું ધ્યાન ખેંચે છે અને અંતે શું પૂરું થાય છે તે દૃશ્ય અને અવાજથી તપાસો.', '',
             '| ભાગ (સેકન્ડ) | કટ |', '|---|---|']
    window = 5 if d <= 90 else 30 if d <= 600 else 60
    for start in range(0, math.ceil(d), window):
        end = min(start+window, d)
        count = bisect_left(cuts, end) - bisect_left(cuts, start)
        lines.append(f'| {start}–{end} | {count} |')
    if row['pulse']:
        pulse = row['pulse']
        lines += ['', f"પહેલી {pulse['sample_s']} સેકન્ડમાં અંદાજિત તાલની ૯૦ મિલિસેકન્ડ અંદર {len(pulse['nearby_cuts'])} કટ."]
    lines += ['', '## શૉટ પ્રમાણે સમય', '', '| શરૂઆત | અંત | લંબાઈ (સેકન્ડ) | શરૂઆત પાસે તપાસવું |', '|---|---|---|---|']
    beats = set((row['pulse'] or {}).get('nearby_cuts', []))
    black = sorted(t for pair in row['black_s'] for t in pair)
    quiet = sorted(t for pair in row['silence_s'] for t in pair)
    for a, b, span in zip(edges, edges[1:], spans):
        flags = []
        for times, label in [(black, 'કાળી ફ્રેમ'), (quiet, 'મૌનનો આરંભ કે અંત')]:
            i = bisect_left(times, a-.15)
            if i < len(times) and times[i] <= a+.15:
                flags.append(label)
        if a in beats:
            flags.append('તાલ')
        if span < .35:
            flags.append('ઝડપી કટ કે ફ્લૅશ')
        lines.append(f"| {a} | {b} | {span} | {', '.join(flags)} |")
    write_new(path, '\n'.join(lines) + '\n')


def learn(group, path):
    check(group.name not in COURSE_GUIDES, 'Course techniques are separate from pacing profiles')
    check(path.suffix.lower() in EXT and path.is_file() and not path.is_symlink(),
          'Select a local regular video file')
    fp = file_fingerprint(path)
    dest = group / (fp['digest'] + '.json')
    check(not dest.is_symlink(), 'Linked profile')
    if dest.exists():
        row = json.loads(dest.read_text())
        check(row['source']['digest'] == fp['digest'], 'Invalid cache')
        report(dest, row)
        return 'cached'
    info = describe(path)
    stats = measure(path, info)
    check(file_fingerprint(path) == fp, 'Source changed during analysis')
    row = dict(version=1, source=fp, **info, **stats)
    save(dest, row)
    report(dest, row)
    return 'saved'


def profiles(group):
    if group.name in COURSE_GUIDES:
        return []
    return [json.loads(p.read_text()) for p in sorted(group.glob('*.json'))
            if not p.is_symlink() and re.fullmatch('[0-9a-f]{64}', p.stem)]


def summary(group, rows):
    return dict(style=group.name, references=len(rows),
                layouts=sorted({r['layout'] for r in rows}),
                median_duration_s=median(r['duration'] for r in rows),
                median_shot_s=median(r['median_shot_s'] for r in rows),
                cuts_per_min=median(r['cuts_per_min'] for r in rows))


def timing(ref, seconds):
    """Map pacing across the edit while retaining shot length at different runtimes."""
    d = ref['duration']
    edges = [0, *ref['cuts'], d]
    if not ref['cuts']:
        return []
    if .8 <= seconds/d <= 1.25:
        return [round(t*seconds/d, 3) for t in ref['cuts']]
    cuts = []
    t = 0
    while t < seconds:
        i = bisect_left(edges, t*d/seconds, lo=1)
        t += max(.12, edges[i]-edges[i-1])
        if t <= seconds-.25:
            cuts.append(round(t, 3))
    return cuts


def plan(args):
    if args.style in COURSE_GUIDES:
        raise ValueError(f'Technique guide only. Read style_library/{args.style}/STYLE.md '
                         f'and use ./vengeance skills --need {COURSE_GUIDES[args.style]}')
    dest = folder(Path('analysis'), args.job) / 'style_plan.json'
    check(not dest.exists(), 'Use a new job version')
    check(not Path('media').is_symlink(), 'Linked media folder')
    source = local('media', args.file)
    info = describe(source)
    seconds = args.seconds if args.seconds is not None else info['duration']
    check(.25 <= seconds <= info['duration'], 'Check requested length against source')
    layout = args.layout or info['layout']
    groups = [folder(LIB, args.style)] if args.style else list_groups()
    if args.style == 'capcut_reel' and (groups[0]/'STYLE.md').is_file() and not profiles(groups[0]):
        raise ValueError('Technique guide: use ./vengeance capcut_reel --help for a motion draft')
    options = []
    for group in groups:
        rows = profiles(group)
        if rows:
            stats = summary(group, rows)
            for row in rows:
                score = (int(row['layout'] != layout) + abs(math.log(row['duration']/seconds))
                         + .25*abs(math.log(row['median_shot_s']/stats['median_shot_s'])))
                options.append((score, group, stats, row))
    check(options, 'No learned references for this selection')
    _, group, stats, ref = min(options, key=lambda item:item[0])
    digest = ref['source']['digest']
    notes = [str(p) for p in sorted(group.glob('*.md')) if not p.is_symlink()
             and p.stem in ('STYLE', digest)]
    doc = dict(source=file_fingerprint(source), input_info=info, target_s=seconds,
               layout=layout, library=stats, reference=str(group/(digest+'.json')),
               notes=notes, editing_skills=techniques.reviewed(),
               timing_candidates=techniques.patterns(profiles(group)),
               suggested_output_cuts_s=timing(ref, seconds),
               review='Output timing only. Match to actual story, speech, action and music before rendering.')
    save(dest, doc)
    print(group.name, '->', dest)


def list_groups():
    check(not LIB.is_symlink(), 'Linked library')
    return sorted(p for p in LIB.glob('*') if p.is_dir() and not p.is_symlink())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='action', required=True)
    add = sub.add_parser('learn')
    add.add_argument('style')
    add.add_argument('files', nargs='*', help='Explicit files, default references/<style>/')
    sub.add_parser('list')
    apply = sub.add_parser('plan')
    apply.add_argument('file', help='Filename in media/')
    apply.add_argument('--job', required=True)
    apply.add_argument('--style')
    apply.add_argument('--seconds', type=float)
    apply.add_argument('--layout', choices=['wide','vertical','square'])
    args = cli.parse_args()
    from scripts.approval import tool
    tool('style')
    if args.action == 'list':
        for group in list_groups():
            rows = profiles(group)
            if rows:
                print(json.dumps(summary(group, rows)))
            elif (group/'STYLE.md').is_file() and not (group/'STYLE.md').is_symlink():
                print(json.dumps(dict(style=group.name, guide=str(group/'STYLE.md'),
                                      type='technique_guide')))
    elif args.action == 'plan':
        plan(args)
    else:
        group = folder(LIB, args.style)
        paths = [Path(s) for s in args.files] or sorted(
            p for p in folder(Path('references'), args.style).glob('*') if p.suffix.lower() in EXT)
        check(paths, 'No reference files selected')
        with heavy_lock():
            os.nice(10)
            for path in paths:
                print(path.name, flush=True)
                print(learn(group, path), flush=True)
            counts = techniques.update_index(row for g in list_groups()
                                             if g.name != 'capcut_reel' for row in profiles(g))
        print(json.dumps(summary(group, profiles(group))))
        print(json.dumps(dict(timing_hypotheses=counts, reviewed_skills=len(techniques.reviewed()))))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as e:
        sys.exit(f'Stopped: {e}')
