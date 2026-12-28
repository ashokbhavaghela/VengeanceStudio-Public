"""LEARN 2.0. Keep reviewed craft separate from detector suggestions."""
import json
from pathlib import Path
import re
from statistics import median

BOOK = Path('style_library/EDITING_SKILLS.json')


def reviewed():
    if BOOK.parent.is_symlink() or BOOK.is_symlink():
        raise ValueError('Linked skill library')
    if not BOOK.exists():
        return {}
    cards = json.loads(BOOK.read_text(encoding='utf8'))
    for key, card in cards.items():
        if not re.fullmatch('[a-z_]+', key) or not all(
                isinstance(card.get(k), str) and card[k].strip()
                for k in ('name', 'when', 'how', 'skip', 'check')) or not card.get('evidence'):
            raise ValueError(f'Incomplete editing skill {key}')
    return cards


def patterns(rows):
    """Count distinct references, never count a repeated file as corroboration."""
    groups = {}
    for row in rows:
        cuts = row['cuts']
        duration = row['duration']
        if duration < 1:
            continue
        edges = [0, *cuts, duration]
        spans = [b-a for a,b in zip(edges, edges[1:])]
        if not cuts:
            key = 'continuous_action'
        elif len(spans) >= 3 and spans[0] >= 2 * median(spans[1:]):
            key = 'hold_then_cut'
        elif len(cuts) >= 3 and median(spans) <= 2:
            key = 'quick_exchange'
        else:
            continue
        groups.setdefault(key, set()).add(row['source']['digest'])
    return {key: len(ids) for key, ids in groups.items()}


def candidates(rows):
    counts = patterns(rows)
    return [dict(skill=key, timing_matches=counts[key], **card)
            for key, card in reviewed().items() if key in counts]


def update_index(rows):
    """Rebuild only the generated timing index from all saved profiles."""
    from uuid import uuid4
    path = BOOK.with_name('LEARN_TIMING.json')
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError('Linked timing index')
    matches = {}
    for row in rows:
        for key in patterns([row]):
            matches.setdefault(key, set()).add(row['source']['digest'])
    data = {k: sorted(v) for k, v in matches.items()}
    content = json.dumps(data, indent=2, sort_keys=True) + '\n'
    if not path.exists() or path.read_text() != content:
        tmp = path.with_suffix('.' + uuid4().hex + '.part')
        with tmp.open('x') as stream:
            stream.write(content)
        tmp.replace(path)
    return {k: len(v) for k, v in data.items()}


def moment_args(parser):
    parser.add_argument('--moment', nargs=4, action='append', default=[],
                        metavar=('FILE', 'START', 'END', 'OBSERVATIONS'),
                        help='Reviewed media/ clip, source seconds, comma-separated scene facts')


def select_cards(cards, tags):
    """Use the same exclusions and priorities for the brief and both edit plans."""
    selected = {}
    for key, card in cards.items():
        required = set(card.get('requires', []))
        if required and required <= tags and not tags.intersection(card.get('avoid', [])):
            selected[key] = card
    # One camera move per interval. Follow the action when it has a visible result.
    if 'impact_zoom_release' in selected:
        selected.pop('reaction_detail', None)
    if 'sound_accent' in selected:
        selected.pop('comic_pause_accent', None)
    return selected


def match_moments(moments, clips=None):
    """Match observed facts in each source interval independently, never infer intent from fps."""
    if not moments:
        return []
    from scripts import style
    cards = reviewed()
    durations = {}
    intervals = {}
    for name, start, end, facts in moments:
        path = Path('media') / name
        if (Path(name).is_absolute() or '..' in path.parts or
                any(p.is_symlink() for p in [path, *path.parents])):
            raise ValueError('Invalid moment source')
        if clips is not None:
            if path not in clips:
                raise ValueError('Moment outside selected clips')
            durations[path] = clips[path]['duration']
        elif path not in durations:
            if not path.is_file() or path.suffix.lower() not in style.EXT:
                raise ValueError('Missing moment source')
            durations[path] = style.describe(path)['duration']
        a, b = float(start), float(end)
        if not 0 <= a < b <= durations[path]:
            raise ValueError('Moment outside source duration')
        intervals.setdefault((path, a, b), set()).update(t.strip() for t in facts.split(','))
    matches = []
    for (path, a, b), tags in intervals.items():
        for key, card in select_cards(cards, tags).items():
            matches.append(dict(source=str(path), start=a, end=b, skill=key,
                                name=card['name'], how=card['how'], check=card['check'],
                                needs=card.get('needs', [])))
    return matches


def instruction(match):
    return (f"{json.dumps(match['source'], ensure_ascii=False)} "
            f"{match['start']:g}–{match['end']:g}s • {match['name']} • "
            f"{match['how']} {match['check']}")
