"""Local draft creation from transcripts, approved assets or music."""
import argparse
import json
import os
import re
import sys
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import check, local, file_fingerprint, heavy_lock, check_thermal_ram, probe, first
from scripts.presets import load_preset


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def terms(text):
    # Preserve vowel signs and conjuncts in Indic scripts.
    return set(re.findall(r'[\w\u0900-\u0963\u0a80-\u0aff]+', text.casefold()))


def story(doc, budget, topic='', choice=1, reframing=None):
    """Rank complete cues and retain source order after the chosen opener."""
    source = doc['source']['name']
    rows = []
    for seg in doc['segments']:
        a, b = float(seg['source_start']), float(seg['source_end'])
        text = seg['text'].strip()
        if not text or a < 0 or not .4 <= b-a <= budget:
            continue
        tags = terms(text)
        reasons = []
        score = float(seg.get('confidence', .7))
        if tags & {'કેવી','કેવીરીતે','કેમ','શા','કઈ','कैसे','क्यों','why','how','what'} or '?' in text:
            score += 3
            reasons.append('question')
        if any(c.isdigit() for c in text):
            score += 2
            reasons.append('number')
        if tags & terms(topic):
            score += 4
            reasons.append('topic')
        if 1 <= b-a <= 6:
            score += 1
            reasons.append('short')
        if seg.get('uncertain'):
            score -= 5
            reasons.append('review')
        rows.append(dict(start=a,end=b,text=text,score=round(score,3),reasons=reasons))
    rows.sort(key=lambda r:r['start'])
    check(rows and 1 <= choice <= len(rows), 'No matching hook. Check transcript, budget and --hook')
    ranked = sorted(rows,key=lambda r:-r['score'])
    opener = ranked[choice-1]
    selected = [opener]
    remaining = budget - (opener['end']-opener['start'])
    # Reserve a conclusion, then choose related supporting cues.
    later = [r for r in rows if r['start'] >= opener['end']]
    endings = [r for r in later if r['text'].endswith(('.', '!', '।', '॥')) and r['end']-r['start'] <= remaining]
    if endings:
        last = endings[-1]
        selected.append(last)
        remaining -= last['end']-last['start']
        later = [r for r in later if r['end'] <= last['start']]
    for r in sorted(later,key=lambda r:-r['score']):
        if r['end']-r['start'] <= remaining and not any(r['start']<s['end'] and r['end']>s['start'] for s in selected):
            selected.append(r)
            remaining -= r['end']-r['start']
    scenes = []
    for row in sorted(selected,key=lambda r:r['start']):
        scene = dict(source=source,start=row['start'],duration=round(row['end']-row['start'],6),
                     fit='pad',transcript=row['text'])
        for crop in (reframing or {}).get('recommended_shots',[]):
            if (crop['file']==source and not crop.get('uncertain') and crop['fit']=='crop'
                    and crop['start']<=row['start'] and crop['end']>=row['end']):
                scene.update(fit='crop',x=crop['x'],y=crop.get('y',.5))
                break
        scenes.append(scene)
    return dict(layout='vertical',fps=30,preset='gujarati_social',scenes=scenes,
                review={'hook_candidates':ranked[:max(3,choice)],'selected_hook':choice,
                        'note':'Verify meaning, framing and timing against the source.'})


def save(job, cfg):
    check(re.fullmatch('[A-Za-z0-9_-]+',job) and not Path('jobs').is_symlink(),'Use a simple job name')
    from scripts.timeline import compute_timeline_duration
    cfg['duration'] = compute_timeline_duration(cfg['scenes'],load_preset(cfg.get('preset','gujarati_social')))
    target = Path('jobs')/(job+'.json')
    with target.open('x',encoding='utf-8') as f:
        json.dump(cfg,f,ensure_ascii=False,indent=2,allow_nan=False)
        f.write('\n')
    print(f'Review draft {target} ({cfg["duration"]}s)')



def analyze(mode,seconds,*args):
    from studio import VENV_PYTHON, run_monitored
    check(.5 <= seconds <= 180, 'Analysis window must be 0.5–180 seconds')
    with heavy_lock():
        os.nice(10)
        check_thermal_ram(label=mode)
        proc = run_monitored([str(VENV_PYTHON),str(Path(__file__).with_name('rhythm.py')),
                               mode,str(seconds),*map(str,args)],capture_output=True,text=True,
                              env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1'))
        check(proc.returncode==0,proc.stderr.strip())
        return json.loads(proc.stdout)


def asset(name):
    p = Path(name)
    if p.parent==Path('.'):
        p = local('media',name)
    check(p.is_file() and not p.is_symlink(),'Missing or linked asset')
    check(any(p.resolve().is_relative_to(Path(d).resolve()) for d in ('media','assets')),
          'Use a file in media/ or assets/')
    return p


def montage(args):
    music = asset(args.music)
    info = analyze('beats',args.seconds,music)
    check(args.every>=1,'--every must be positive')
    bounds = [0.]
    for t in info['beats'][::args.every]:
        if t-bounds[-1]>=.4 and args.seconds-t>=.4:
            bounds.append(t)
    check(len(bounds)>1,'No usable beats in window')
    bounds.append(args.seconds)
    check(len(bounds)<=41,'Increase --every or shorten montage (max 40 shots)')
    check(float(probe(music)['format']['duration'])+.01>=args.seconds,'Music too short')
    clips, scenes = {},[]
    for i,(a,b) in enumerate(zip(bounds,bounds[1:])):
        path = asset(args.clips[i%len(args.clips)])
        dur = round(b-a,6)
        shot = dict(source=str(path),duration=dur,fit='crop',mute_source_audio=True)
        if path.suffix.lower() in {'.jpg','.jpeg','.png','.bmp','.webp'}:
            shot['camera'] = dict(zoom_start=1,zoom_end=1.06)
        else:
            if path not in clips:
                clips[path] = [0,float(probe(path)['format']['duration'])]
            start,total = clips[path]
            check(total>=dur,'A clip is shorter than its beat window')
            shot['start'] = start if start+dur<=total else 0
            clips[path][0] = shot['start']+dur
        scenes.append(shot)
    return dict(scenes=scenes,preset='high_energy_short',review=info,
                audio=dict(music=dict(file=str(music),volume_db=-3,loop=False)))


def multicam(args):
    paths = [asset(name) for name in (args.camera_a,args.camera_b)]
    check(0<args.max_lag<=30,'Use a lag between 0 and 30 seconds')
    result = analyze('sync',min(60,args.window),*paths,args.max_lag)
    check(not (args.audio=='mix' and result['inverted']),
          'Opposite microphone polarity. Select one camera for sound.')
    lag = result['lag']
    starts = [max(0,-lag),max(0,lag)]
    spans = []
    for path,start in zip(paths,starts):
        doc = probe(path)
        v,a = first(doc,'video'),first(doc,'audio')
        check(v and a and abs(float(a.get('start_time',0))-float(v.get('start_time',0)))<.04,
              'Use camera videos with aligned local sound')
        spans.append(float(v.get('duration',doc['format']['duration']))-start)
    duration = round(min(args.seconds,*spans),6)
    check(duration>=.4,'No usable camera overlap')
    scene = dict(source=str(paths[0]),source2=str(paths[1]),start=starts[0],start2=starts[1],
                 duration=duration,fit='split_v',split1_fit='blur_pad',split2_fit='blur_pad',
                 split_audio=args.audio)
    return dict(preset='podcast',scenes=[scene],review=result)


def add_broll(cfg, catalog):
    """Use only explicitly catalogued clips. Skip short, unmatched or already layered scenes."""
    used = set()
    for scene in cfg['scenes']:
        duration = scene['duration']
        if scene.get('broll') or duration<1.25 or not scene.get('transcript'):
            continue
        words = terms(scene['transcript'])
        ranked = []
        for item in catalog:
            tags = terms(' '.join(item['tags']))
            matches = words & tags
            if matches and item['source'] not in used:
                ranked.append((len(matches),sorted(matches),item))
        for _,matches,item in sorted(ranked,key=lambda x:-x[0]):
            path = asset(item['source'])
            start = float(item.get('start',0))
            check(start>=0,'Negative B-roll start')
            length = min(duration-.55,3.0)
            if path.suffix.lower() not in {'.jpg','.jpeg','.png','.webp','.bmp'}:
                info = probe(path)
                check(first(info,'video'),'B-roll needs a visual stream')
                length = min(length,float(info['format']['duration'])-start)
            if length<.6:
                continue
            scene['broll'] = dict(source=str(path),start=start,rel_start=.3,
                                  rel_end=round(.3+length,4),matched_tags=matches)
            used.add(item['source'])
            break
    return cfg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action',required=True)
    p = sub.add_parser('story')
    p.add_argument('speech',help='Source speech.json or filename in media/ when using --transcribe')
    p.add_argument('--srt',help='Use reviewed source-time SRT with a filename from media/')
    p.add_argument('--transcribe', choices=['auto','gu','hi','en'],help='Run or reuse local Whisper')
    p.add_argument('--fast',action='store_true',help='Use greedy Whisper decoding for drafts')
    p.add_argument('--preview',action='store_true',help='Render draft after planning')
    p.add_argument('--seconds',type=float,default=30)
    p.add_argument('--topic',default='')
    p.add_argument('--hook',type=int,default=1)
    p.add_argument('--reframe')
    p.add_argument('--catalog',help='Approved local B-roll list with matching tags')
    p.add_argument('--job',required=True)
    p = sub.add_parser('beats')
    p.add_argument('music')
    p.add_argument('clips',nargs='+')
    p.add_argument('--every',type=int,default=4)
    p.add_argument('--seconds',type=float,default=15)
    p.add_argument('--job',required=True)
    p = sub.add_parser('sync')
    p.add_argument('camera_a')
    p.add_argument('camera_b')
    p.add_argument('--window',type=float,default=30)
    p.add_argument('--seconds',type=float,default=30)
    p.add_argument('--max-lag',type=float,default=5)
    p.add_argument('--audio',choices=['first','second','mix'],default='first')
    p.add_argument('--job',required=True)
    args = parser.parse_args()
    from scripts.approval import tool
    tool(args.action)
    if args.action=='beats':
        cfg = montage(args)
    elif args.action=='sync':
        cfg = multicam(args)
    if args.action=='story':
        check(not (args.transcribe and args.srt),'Choose speech recognition or reviewed SRT')
        if args.transcribe:
            check(re.fullmatch('[A-Za-z0-9_-]+',args.job),'Use a simple job name')
            check(not (Path('jobs')/(args.job+'.json')).exists(),'Draft already exists')
            local('media',args.speech)
            name = args.job+'_source'
            subprocess.run([sys.executable,'scripts/transcribe.py',args.speech,'--job',name,
                            '--threads','1','--language',args.transcribe]+(['--fast'] if args.fast else []),check=True)
            args.speech = str(Path('analysis')/name/'speech.json')
        if args.srt:
            from scripts.caption_fx import parse_srt_events
            source = local('media',args.speech)
            doc = dict(source=file_fingerprint(source),segments=[
                dict(ev,source_start=ev['start'],source_end=ev['end'])
                for ev in parse_srt_events(args.srt)])
        else:
            doc = read_json(args.speech)
        check(any(not seg.get('uncertain') for seg in doc['segments']),
              'No reliable speech. Check uncertain_review.txt or supply a reviewed source SRT with --srt.')

        src = local('media',doc['source']['name'])
        if doc['source'].get('digest'):
            check(doc['source']['digest']==file_fingerprint(src)['digest'],'Transcript source changed')
        framing = read_json(args.reframe) if args.reframe else None
        if framing:
            check(framing.get('source')==doc['source'] and framing['target_layout']=='vertical',
                  'Framing draft must match source and vertical layout')
        cfg = story(doc,args.seconds,args.topic,args.hook,framing)
        if args.srt:
            from scripts.timeline import sync_motion
            events = sync_motion(cfg,{src.name:doc['segments']})
            cfg['captions'] = dict(events=events,animation='word_highlight')
        else:
            cfg['captions'] = {'transcripts':[args.speech],'animation':'word_highlight'}
        if args.catalog:
            add_broll(cfg,read_json(args.catalog))
    save(args.job,cfg)
    if getattr(args,'preview',False):
        subprocess.run([sys.executable,'scripts/motion_engine.py',args.job+'.json','--mode','preview'],check=True)


if __name__ == '__main__':
    try:
        main()
    except (ValueError,OSError,KeyError,TypeError,subprocess.CalledProcessError) as exc:
        sys.exit(f'Stopped: {exc}')
