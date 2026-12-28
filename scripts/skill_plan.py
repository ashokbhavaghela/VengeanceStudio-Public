"""Read-only planning. Recommendations never grant approval or run editing tools."""
import argparse
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
# Stage, skill, applicable needs, purpose, entry point
STEPS = (
    ('આયોજન', 'editing-foundations', 'base', 'મુખ્ય એડિટિંગ સ્કિલ • હેતુ, માપ અને દૃશ્ય પ્રમાણે રીતો પસંદ કરો', 'doctor / inspect'),
    ('આયોજન', 'reference-style', 'reference', 'મંજૂર ઉદાહરણ અને શૈલી સરખાવો', 'style'),
    ('તપાસ', 'scene-analysis', 'analysis reframe multicam', 'દૃશ્યો, વિરામ અને જરૂરી ભાગ તપાસો', 'analyze_av / analyze_video'),
    ('તપાસ', 'smart-reframe', 'reframe multicam', 'ચહેરા અને ક્રિયા ફ્રેમમાં રાખો', 'analyze_video'),
    ('કટ', 'story-edit', 'base', 'મૂળ સમય, કટનું કારણ અને પરિણામ નોંધો', 'story / beats / sync / longform'),
    ('કટ', 'capcut-mobile', 'capcut', 'ગતિ, કીફ્રેમ અને ગ્રાફિકના સ્તર ગોઠવો', 'motion'),
    ('કટ', 'capcut-reel', 'phone', 'ફોનનું પગલું અને પરિણામ સ્પષ્ટ બતાવો', 'capcut_reel'),
    ('અવાજ', 'sound-design', 'audio beats multicam sfx', 'વાણી, સંગીત અને અવાજનો મેળ તપાસો', 'audio_prep / beats / sync'),
    ('દેખાવ', 'color-design', 'color', 'રંગ, કોન્ટ્રાસ્ટ અને શૉટનો મેળ જુઓ', 'motion / grade'),
    ('લખાણ', 'auto-captions', 'captions', 'કટ પછી શબ્દોનો સમય મેળવો', 'transcribe / caption_fx'),
    ('લખાણ', 'typography-layout', 'text captions design', 'અક્ષર, સ્થાન અને વાંચવા માટેનો સમય તપાસો', 'caption_fx / gfx_render'),
    ('દૃશ્ય', 'motion-graphics', 'motion phone capcut multicam beats color text transition pixel', 'સ્તર, ગતિ અને ટ્રાન્ઝિશન તપાસો', 'motion'),
    ('વિતરણ', 'thumbnail-social-pack', 'thumbnail', 'વાર્તા અને સ્ક્રિપ્ટ પરથી શ્રેષ્ઠ મૂળ ફ્રેમ અને એક MASTER_PROMPT.txt બનાવો', 'social_pack'),
    ('નિકાસ', 'finish-qc', 'base', 'પ્રિવ્યૂ તપાસો અને મંજૂરી પછી નિકાસ ચકાસો', 'preview / motion / longform'),
)
NEEDS = sorted({key for _, _, keys, _, _ in STEPS for key in keys.split()})


def infer(cfg):
    needs = set()
    scenes = cfg.get('scenes') or []
    rows = scenes or cfg.get('shots') or cfg.get('segments') or []
    # Earlier custom jobs store shot coordinates as arrays, not motion scenes.
    if any(isinstance(s, list) for s in rows):
        needs.add('reframe')
        rows = [s for s in rows if isinstance(s, dict)]
    if cfg.get('graphics') or cfg.get('edge_flare') or cfg.get('burst'):
        needs.add('motion')
    if any(cfg.get(k) for k in ('header','banner','title')):
        needs.add('text')
    if cfg.get('beat_bpm'):
        needs.add('beats')
    if 'gain_db' in cfg or any('gain' in s for s in rows):
        needs.add('audio')
    if cfg.get('reference') or cfg.get('style_reference'):
        needs.add('reference')
    if cfg.get('style') in ('capcut', 'capcut_mobile', 'capcut-mobile'):
        needs.add('capcut')
    if cfg.get('style') in ('capcut_reel', 'capcut-reel') or [
            s.get('id') for s in scenes] == ['proof', 'close', 'question', 'demo', 'payoff']:
        needs.add('phone')
    if scenes:
        needs.add('motion')
    if any(s.get('fit') == 'crop' or s.get('camera') for s in rows):
        needs.add('reframe')
    if any(s.get('source2') for s in scenes):
        needs.add('multicam')
    if cfg.get('captions') or any(s.get('srt') for s in rows):
        needs.add('captions')
    if any(s.get('type') == 'title_card' for s in scenes) or any(
            o.get('type') != 'progress_bar' for o in cfg.get('overlays', [])):
        needs.add('text')
    if cfg.get('grade') or cfg.get('lut') or any(s.get('grade') for s in rows):
        needs.add('color')
    audio = cfg.get('audio')
    if isinstance(audio, dict) and any(audio.values()):
        needs.add('audio')
    if isinstance(cfg.get('review'), dict) and cfg['review'].get('beats'):
        needs.add('beats')
    if isinstance(audio, dict) and audio.get('sfx'):
        needs.add('sfx')
    if any(s.get('transition_in') for s in scenes):
        needs.add('transition')
    # Only recommend pixel art for an explicit request or an existing PixelFX asset.
    for scene in scenes:
        for key in ('broll', 'pip'):
            asset = scene.get(key)
            if isinstance(asset, dict) and Path(str(asset.get('source'))).name.startswith('pixelfx_'):
                needs.add('pixel')
    return needs


# Optional asset sources, never executed by the planner.
SOURCES = {
    'sound-design': [('sfx', 'Earshot', 'earshot')],
    'typography-layout': [('design text captions', 'Huashu Design', 'huashu')],
    'motion-graphics': [('motion transition phone capcut', 'Video Shotcraft', 'shotcraft'),
                        ('motion transition phone capcut text', 'Remotion', 'remotion'),
                        ('pixel', 'PixelFX', 'pixelfx')],
}


def route(cfg=None, needs=(), catalog=False):
    requested = {'base', *needs} | infer(cfg or {})
    unknown = requested.difference(NEEDS)
    if unknown:
        raise ValueError(f'Unknown needs: {sorted(unknown)}')
    result = []
    for stage, name, keys, purpose, tools in STEPS:
        if catalog or requested.intersection(keys.split()):
            for triggers, label, command in SOURCES.get(name, ()):
                if catalog or requested.intersection(triggers.split()):
                    tools += f' / {label} (integration {command})'
            result.append(dict(stage=stage, skill=name, purpose=purpose, tools=tools,
                               path=f'.agents/skills/{name}/SKILL.md'))
    return result


def evidence(job, cfg, needs, moments):
    """Return reproducible planner output, without writing any files."""
    import hashlib
    edit = dict(cfg)
    if 'segments' in edit:
        edit.pop('quality', None)
    signature = hashlib.sha256(json.dumps(edit, sort_keys=True).encode()).hexdigest()
    return dict(job=job, edit_digest=signature, needs=sorted(set(needs)), moments=moments,
                skills=[item['skill'] for item in route(cfg, needs)])


def main():
    import sys
    sys.path.insert(0, str(ROOT))
    from scripts import techniques
    cli = argparse.ArgumentParser(description=__doc__)
    techniques.moment_args(cli)
    cli.add_argument('--job', help='Existing jobs/ filename or stem')
    cli.add_argument('--need', nargs='+', choices=NEEDS, default=[])
    cli.add_argument('--json', action='store_true')
    cli.add_argument('--evidence', action='store_true', help='Print job-bound planner evidence as JSON')
    args = cli.parse_args()
    cfg = {}
    if args.job is not None:
        stem = args.job.removesuffix('.json')
        if not re.fullmatch('[A-Za-z0-9_-]+', stem):
            cli.error('Use a job stem or filename')
        path = ROOT/'jobs'/(stem+'.json')
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            cli.error('Job missing or linked')
        try:
            cfg = json.loads(path.read_text())
            if not isinstance(cfg, dict):
                raise ValueError('Expected a job object')
        except (OSError, ValueError) as exc:
            cli.error(str(exc))
    try:
        matches = techniques.match_moments(args.moment)
        needs = set(args.need).union(*(m['needs'] for m in matches))
        plan = route(cfg, needs, catalog=not args.job and not needs and not args.moment)
        if matches:
            next(row for row in plan if row['skill'] == 'story-edit')['moments'] = matches
    except (AttributeError, TypeError, ValueError) as exc:
        cli.error(f'Invalid job: {exc}')
    for row in plan:
        if not (ROOT/row['path']).is_file():
            cli.error('Missing skill guide: ' + row['path'])
    if args.evidence:
        print(json.dumps(evidence(stem if args.job else None, cfg, needs, args.moment),
                         ensure_ascii=False, indent=2))
    elif args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        for row in plan:
            print('{stage} | {skill} | {purpose} | {tools}'.format(**row))
            for match in row.get('moments', []):
                print('  ' + techniques.instruction(match))


if __name__ == '__main__':
    main()
