"""Read-only, paginated summaries of local studio JSON reports."""
import argparse
import json
import math
from itertools import islice
from pathlib import Path


def compact(value):
    if isinstance(value, (dict, list)):
        return {"count": len(value)}
    if isinstance(value, str) and len(value) > 160:
        return {"preview": value[:160], "characters": len(value)}
    return value


def media_info(info):
    streams = info["streams"]
    return {
        "duration": info.get("format", {}).get("duration"),
        "video": [[s.get(k) for k in ("width", "height", "avg_frame_rate")]
                  for s in streams if s.get("codec_type") == "video"],
        "audio_tracks": sum(s.get("codec_type") == "audio" for s in streams),
    }


def page(data, key=None, start=0, limit=20, prepared=False):
    value = data if key is None else data[key]
    if not isinstance(value, (dict, list)):
        return {"value": compact(value)}
    stop = min(start + limit, len(value))
    if isinstance(value, dict):
        rows = {}
        for name, item in islice(value.items(), start, stop):
            if key is None and isinstance(item, dict) and isinstance(item.get("streams"), list):
                rows[name] = media_info(item)
            else:
                rows[name] = compact(item)
    else:
        rows = value[start:stop]
        if prepared:
            pass
        elif key == "segments":
            fields = ("start", "end", "text", "confidence", "uncertain")
            rows = [{k: compact(s[k]) for k in fields if k in s}
                    if isinstance(s, dict) and "text" in s else compact(s) for s in rows]
        else:
            rows = [{k: compact(v) for k, v in s.items()} if isinstance(s, dict)
                    else compact(s) for s in rows]
    return {"total": len(value), "start": start,
            "next": stop if stop < len(value) else None, "summary": rows}


def changes(old, new, path=""):
    """Compare JSON structurally, including booleans and missing values."""
    if isinstance(old, dict) and isinstance(new, dict):
        keys = sorted(old.keys() | new.keys())
    elif isinstance(old, list) and isinstance(new, list):
        keys = range(max(len(old), len(new)))
    else:
        if type(old) is not type(new) or old != new:
            yield dict(path=path, before=compact(old), after=compact(new))
        return
    for key in keys:
        child = path + "/" + str(key).replace("~", "~0").replace("/", "~1")
        if (key not in old if isinstance(old, dict) else key >= len(old)):
            yield dict(path=child, added=compact(new[key]))
        elif (key not in new if isinstance(new, dict) else key >= len(new)):
            yield dict(path=child, removed=compact(old[key]))
        else:
            yield from changes(old[key], new[key], child)


def issues(data):
    for key in ('segments', 'filtered_hallucinations'):
        for i, segment in enumerate(data.get(key, [])):
            if key == 'segments' and segment.get('uncertain') is False:
                continue
            yield dict(group=key, index=i, **{
                k: compact(segment[k]) for k in ('start', 'end', 'text', 'confidence', 'reason')
                if k in segment})


def read_report(path):
    path = path.resolve(strict=True)
    roots = (Path.cwd() / name for name in ('analysis', 'jobs'))
    if (not path.is_file() or path.suffix != '.json' or
            not any(not root.is_symlink() and path.is_relative_to(root) for root in roots)):
        raise ValueError("Expected a local JSON file in analysis/ or jobs/")
    return json.loads(path.read_text(encoding="utf-8"))


def seconds(value):
    if isinstance(value, bool) or not math.isfinite(float(value)) or float(value) < 0:
        raise ValueError('Expected finite nonnegative seconds')
    return float(value)


def speech_rows(data):
    """Keep original indices, including filtered items, without word arrays."""
    if not isinstance(data.get('segments'), list):
        raise ValueError('Expected speech.json')
    for group in ('segments', 'filtered_hallucinations'):
        for i, row in enumerate(data.get(group, [])):
            a, b = seconds(row['start']), seconds(row['end'])
            if b < a or not isinstance(row.get('text'), str):
                raise ValueError('Invalid speech interval')
            yield a, b, group, i, row


def speech_window(data, start, end):
    if seconds(start) >= seconds(end):
        raise ValueError('Use an increasing source time range')
    rows = []
    for a, b, group, i, row in speech_rows(data):
        if a < end and (b > start or a == b == start):
            item = dict(index=i, start=a, end=b, text=row['text'])
            if group != 'segments':
                item['filtered'] = row.get('reason') or True
            elif row.get('uncertain') is not False:
                item['uncertain'] = True
            if 'confidence' in row:
                item['confidence'] = row['confidence']
            rows.append(item)
    return sorted(rows, key=lambda r: (r['start'], r['end']))


def chapters(data):
    """Propose review windows, never assume ASR gaps are silence or story breaks."""
    origin = seconds(data['params']['start'])
    duration = seconds(data['audio_duration'])
    if not .25 <= duration <= 60 * 600:
        raise ValueError('Outside a single 1–60 part longform plan')
    finish = origin + duration
    gaps = []
    last = origin
    spans = sorted((a, b) for a, b, *_ in speech_rows(data))
    for a, b in spans:
        if a < origin - .001 or b > finish + .001:
            raise ValueError('Check speech timestamps against the source window')
        if a - last >= .3:
            gaps.append((last + .15, a - .15))
        last = max(last, b)
    if finish - last >= .3:
        gaps.append((last + .15, finish - .15))
    rows = []
    cursor = origin
    while finish - cursor > 600:
        remaining = finish - cursor
        target = cursor + remaining / math.ceil(remaining / 480)
        low = max(cursor + 240, finish - (59 - len(rows)) * 600)
        high = min(cursor + 600, finish - 60)
        options = [min(right, max(left, target)) for left, right in gaps
                   if left <= high and right >= low]
        options = [min(high, max(low, x)) for x in options]
        cut = min(options, key=lambda x: abs(x-target)) if options else min(high, max(low,target))
        rows.append(dict(start=cursor, end=cut, boundary='review_gap' if options and spans else 'manual_review'))
        cursor = cut
    rows.append(dict(start=cursor, end=finish, boundary='audio_end'))
    return rows


def timeline(data):
    """Map retained source ranges to planned output, independent of page bounds."""
    segments = data['segments']
    if not isinstance(segments, list) or not 1 <= len(segments) <= 60:
        raise ValueError('Expected 1–60 longform segments')
    rows = []
    elapsed = 0
    for i, seg in enumerate(segments):
        a, b = seconds(seg['start']), seconds(seg['end'])
        if not .25 <= b-a <= 600 or not isinstance(seg['file'], str):
            raise ValueError(f'Invalid longform segment {i}')
        stop = elapsed + (b-a)
        item = dict(index=i, file=seg['file'], source=[a,b],
                    output=[round(elapsed,6),round(stop,6)])
        if seg.get('srt'):
            item['srt'] = seg['srt']
        rows.append(item)
        elapsed = stop
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--compare", type=Path, metavar="OLD", help="Changes from OLD to report")
    mode.add_argument("--issues", action="store_true", help="Uncertain and filtered speech only")
    mode.add_argument("--window", nargs=2, type=float, metavar=("FROM", "TO"),
                      help="Speech and flagged items overlapping source seconds")
    mode.add_argument("--chapters", action="store_true", help="Suggest source windows for longform review")
    mode.add_argument("--timeline", action="store_true", help="Longform source and output times")
    mode.add_argument("--key", help="Top-level field, e.g. segments or shots")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    if args.start < 0 or not 1 <= args.limit <= 50:
        parser.error("Use start >= 0 and limit 1..50")
    try:
        data = read_report(args.report)
        if args.window:
            data = speech_window(data, *args.window)
        elif args.chapters:
            data = chapters(data)
        elif args.timeline:
            data = timeline(data)
        elif args.compare:
            data = list(changes(read_report(args.compare), data))
        elif args.issues:
            if not isinstance(data, dict) or not isinstance(data.get('segments'), list):
                parser.error("--issues requires a speech report")
            data = list(issues(data))
        result = page(data, args.key, args.start, args.limit, bool(
            args.compare or args.issues or args.window or args.chapters or args.timeline))
        if args.chapters:
            result['review'] = 'Verify every boundary against picture and sound before cutting'
        elif args.timeline:
            result['planned_seconds'] = data[-1]['output'][1]
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
