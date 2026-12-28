"""Local evidence index for creative review. Never writes a plan or marks a review done."""
from bisect import bisect_right
import json
import math
from pathlib import Path

from scripts import story_prompt as story, style, prompt_media
from studio import check, json_sha256


def cached(folder, filename, fp):
    report = story.load(folder, filename)
    check(report['source'] == fp and report['cache_signature'] ==
          json_sha256(dict(source=fp, params=report['params'])), 'Stale ' + filename)
    return report


def frame_times(cache, fp):
    clock = story.load(cache, 'frame_seconds.json')
    pts = clock['seconds']
    check(clock['digest'] == fp['digest'] and pts and pts[0] == 0 and
          all(math.isfinite(t) and t >= 0 for t in pts) and
          all(a < b for a, b in zip(pts, pts[1:])), 'Invalid frame index')
    return pts


def frame_at(pts, duration, second):
    check(0 <= second < duration, 'Time outside source')
    index = bisect_right(pts, second) - 1
    return [index, pts[index], pts[index+1] if index+1 < len(pts) else duration]


def events(row, key, items):
    if items:
        row[key] = {'total': len(items), 'first': items[:3]}


def describe(info, times=()):
    fp = info['fingerprint']
    ref = info.get('reference')
    video = info.get('video')
    check(not times or video, 'Frame lookup requires original video')
    row = {}
    if ref:
        row.update(role='reference', seconds=ref['duration'], audio=ref['audio'],
                   median_shot_s=ref['median_shot_s'])
        events(row, 'cuts', ref['cuts'])
    elif video or info.get('analysis'):
        cache = style.folder(Path('analysis'), 'prompt_' + fp['digest'][:24])
        av = cached(cache, 'av_analysis.json', fp)
        check(av['params']['with_scdet'] is True, 'Missing scene analysis')
        audio, vision = av['audio'], av['video']
        row.update(role='video' if video else 'audio', seconds=av['duration'],
                   audio=audio['has_audio'], report=str(cache/'av_analysis.json'))
        if video:
            pts = frame_times(cache, fp)
            row.update(seconds=video['duration'], frames=len(pts), layout=video['layout'])
            if times:
                row['frame_start_end'] = {str(t): frame_at(pts, video['duration'], t) for t in times}
            for key in ('black_frames', 'frozen_frames', 'scdet_cuts'):
                events(row, key, vision.get(key, []))
        if row['audio']:
            row.update(lufs=audio.get('integrated_lufs'), peak_dbfs=audio.get('true_peak_dbfs'))
            for key in ('silences', 'unwanted_pauses'):
                events(row, key, audio.get(key, []))
    else:
        return {'role': 'image'}
    if 'review_index' in info:
        folder = prompt_media.review_folder(fp, ref)
        index = story.load(folder, 'index.json')
        row.update(review_index=str(folder/'index.json'),
                   grids=math.ceil(index['frames']/prompt_media.TILES),
                   listening_parts=len(index['audio']))
        if row['audio']:
            row['speech'] = 'agent_listening_required'
        return row
    if row['audio']:
        folder = style.folder(Path('analysis'), story.speech_job(info))
        row['speech'] = 'uncached'
        if (folder/'speech.json').exists():
            try:
                speech = cached(folder, 'speech.json', fp)
                params = speech['params']
                check(params['start'] == 0 and params['duration'] is None and
                      len(speech['segments']) == speech['segment_count'], 'Partial speech')
                row['speech'] = dict(path=str(folder/'speech.json'), language=params['language'],
                                     segments=len(speech['segments']),
                                     uncertain=sum(bool(s.get('uncertain')) for s in speech['segments']),
                                     filtered=len(speech.get('filtered_hallucinations', [])))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                row['speech'] = 'invalid cache, recheck'
    return row


def show(inputs, name=None, times=(), start=0, limit=12):
    check(name is None or name in inputs, 'Unknown prepared input')
    sources = [name] if name else list(inputs)
    check(0 <= start < len(sources), 'Source index outside prepared inputs')
    for source in sources[start:start + limit]:
        print(json.dumps({source: describe(inputs[source], times)}, ensure_ascii=False, separators=(',', ':')))
    if start + limit < len(sources):
        print(f'More inputs ({len(sources)} total), continue --summary TOKEN --start {start + limit}')
