"""Shared timeline math. Scene durations are always output seconds."""
from scripts.presets import load_preset
from studio import check


def overlap(scene, preset):
    tr = scene.get('transition_in')
    return float(tr.get('duration', preset['transitions']['duration_s'])) if tr else 0.0


def compute_timeline_duration(scenes, preset=None):
    preset = preset or load_preset()
    check(bool(scenes), 'Timeline must contain at least 1 scene')
    total = 0.0
    for i, scene in enumerate(scenes):
        duration = float(scene['duration'])
        check(0.4 <= duration < float('inf'), f'Scene {i} needs at least 0.4s')
        cross = overlap(scene, preset) if i else 0
        if i and scene.get('transition_in'):
            check(0.1 <= cross <= .45 * min(duration, float(scenes[i-1]['duration'])),
                  f'Scene {i} transition duration {cross}s out of range')
        total += duration - cross
    return round(total, 6)


def split_ranges(rows, limit):
    """Split a long take without dropping its tail or producing a sub-250ms cut."""
    for row in rows:
        start, end = float(row['start']), float(row['end'])
        while end - start > limit:
            boundary = min(start + limit, end - .25)
            yield dict(row, start=start, end=boundary)
            start = boundary
        yield dict(row, start=start, end=end)


def rates(scene):
    """Intervals (output start/end, source start/end, initial/final speed)."""
    dur = float(scene['duration'])
    speed = float(scene.get('speed',1))
    points = scene.get('speed_ramp',[(0,speed),(dur,speed)])
    check(not ('speed_ramp' in scene and 'speed' in scene),'Choose speed or speed_ramp')
    check(2 <= len(points) <= 16 and points[0][0]==0 and points[-1][0]==dur,
          'Use 2–16 [output_second, speed] pairs from zero to duration')
    src = 0.
    result = []
    for (a,u),(b,v) in zip(points,points[1:]):
        check(b-a >= .09999 and .25 <= u <= 4 and .25 <= v <= 4,
              'Speed range 0.25–4, points must be at least 100ms apart')
        end = src + (b-a)*(u+v)/2
        result.append((a,b,src,end,u,v))
        src = end
    return result


def output_time(parts, seconds):
    """Invert source time = u*t + 0.5*acceleration*t*t."""
    import math
    for a,b,x,y,u,v in parts:
        if seconds <= y:
            delta = max(0,seconds-x)
            return a+2*delta/(u+math.sqrt(max(0,u*u+2*(v-u)*delta/(b-a))))
    return parts[-1][1]


def video_time(parts, fps, smooth):
    expr = str(parts[-1][1])
    for a,b,x,y,u,v in reversed(parts):
        k = 2*(v-u)/(b-a)
        delta = f'max(0,T-{x:.10f})'
        t = f'{a:.10f}+2*{delta}/({u:.10f}+sqrt(max(0,{u*u:.10f}+{k:.10f}*{delta})))'
        expr = f'if(lt(T,{y:.10f}),{t},{expr})'
    filters = f"settb=AVTB,setpts=PTS-STARTPTS,setpts='({expr})/TB'"
    if smooth:
        filters += f',framerate=fps={fps}:interp_start=0:interp_end=255'
    return filters


def audio_time(filters, label, parts, tag):
    """Pitch-preserving tempo changes, bounded to 48 short sections per scene."""
    import math
    pieces = []
    for a,b,x,y,u,v in parts:
        count = min(12,max(1,int((b-a)/.22)),max(1,math.ceil(abs(v-u)/.12)))
        for n in range(count):
            span = (b-a)/count
            t = n*span
            start = x + u*t + .5*(v-u)*t*t/(b-a)
            rate = u+(v-u)*(n+.5)/count
            pieces.append((start,start+span*rate,span,rate))
    check(len(pieces)<=48,'Reduce speed ramp points or split the scene')
    inputs = [f'[{tag}in{i}]' for i in range(len(pieces))]
    outputs = []
    filters.append(f'{label}aresample=48000,asetpts=PTS-STARTPTS,asplit={len(inputs)}'+''.join(inputs))
    for i,(start,end,dur,rate) in enumerate(pieces):
        out = f'[{tag}out{i}]'
        outputs.append(out)
        tempo = f'atempo={math.sqrt(rate):.9f},atempo={math.sqrt(rate):.9f}' if rate<.5 or rate>2 else f'atempo={rate:.9f}'
        filters.append(f'{inputs[i]}atrim=start={start:.9f}:end={end:.9f},asetpts=PTS-STARTPTS,'
                       f'{tempo},apad,atrim=duration={dur:.9f},asetpts=N/SR/TB{out}')
    filters.append(''.join(outputs)+f'concat=n={len(pieces)}:v=0:a=1[{tag}]')
    return f'[{tag}]'


def sync_motion(cfg, by_source):
    """Switch subtitle ownership halfway through a dissolve. Clip words to audible cuts."""
    from pathlib import Path
    preset = load_preset(cfg.get('preset','gujarati_social'),cfg.get('preset_overrides'))
    scenes = cfg['scenes']
    compute_timeline_duration(scenes,preset)
    cursor = 0.
    events = []
    for idx,sc in enumerate(scenes):
        incoming = overlap(sc,preset) if idx else 0
        outgoing = overlap(scenes[idx+1],preset) if idx+1<len(scenes) else 0
        origin = cursor-incoming
        cursor = origin + float(sc['duration'])
        if sc.get('mute_source_audio') or not sc.get('source'):
            continue
        second = sc.get('split_audio')=='second' or sc.get('caption_track')=='second'
        name = Path(sc['source2' if second else 'source']).name
        start = float(sc.get('start2' if second else 'start',0))
        parts = rates(sc)
        def at(value):
            return round(min(cursor-outgoing/2,max(origin+incoming/2,
                             origin+output_time(parts,float(value)-start))),3)
        for seg in by_source.get(name,[]):
            t0,t1 = at(seg['source_start']),at(seg['source_end'])
            if t1-t0 < .10:
                continue
            words = []
            for word in seg.get('words',[]):
                a,b = max(t0,at(word['source_start'])),min(t1,at(word['source_end']))
                if b>a:
                    words.append(dict(word,start=a,end=b))
            if seg.get('words') and not words:
                continue
            partial = len(words)!=len(seg.get('words',[]))
            text = ' '.join(w['word'] for w in words) if partial else seg['text']
            events.append(dict(seg,matched_shot_file=name,text=text,start=t0,end=t1,words=words))
    return sorted(events,key=lambda s:s['start'])
