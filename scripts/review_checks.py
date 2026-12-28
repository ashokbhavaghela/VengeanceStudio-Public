"""Local evidence required before preview and before the single final dialog."""
import json
from pathlib import Path

from scripts.skill_plan import evidence, route
from studio import check, file_fingerprint


def read(folder, name):
    path = folder / name
    check(path.is_file() and path.resolve() == path.absolute(), f'Missing or linked review file: {path}')
    return path.read_text(encoding='utf-8')


def planning(folder, cfg, needs):
    before = json.loads(read(folder, 'skills_before.json'))
    after = json.loads(read(folder, 'skills_after.json'))
    for record, job, edit in ((before, None, {}), (after, folder.name, cfg)):
        requested = record['needs']
        check('thumbnail' in requested and record == evidence(job, edit, requested, record['moments']),
              'Missing thumbnail or stale skill plan. Repeat the planner for this version.')
    check(set(before['needs']) | set(needs) <= set(after['needs']) and
          before['moments'] == after['moments'], 'Review skills and moments in both plans')
    notes = read(folder, 'EDITING_PLAN.md')
    for row in route(cfg, after['needs']):
        check(row['skill'] in notes, 'Record skill decision in EDITING_PLAN.md: ' + row['skill'])
    return {key: file_fingerprint(folder / key, True)['digest']
            for key in ('skills_before.json', 'skills_after.json')}


def final_review(folder, preview_digest, cfg, paths):
    from scripts.social_pack import precheck
    qc = json.loads(read(folder, 'preview_qc.json'))
    check(qc.get('preview_digest') == preview_digest, 'Review the current preview')
    for key in ('story', 'framing', 'audio', 'captions', 'skills'):
        item = qc.get(key, {})
        check(item.get('status') == 'passed' and isinstance(item.get('evidence'), str)
              and item['evidence'].strip(), f'Incomplete preview review: {key}')
    brief = json.loads(read(folder, 'social.json'))
    check(brief.get('preview_digest') == preview_digest, 'Update social.json for this preview')
    precheck(brief, cfg, paths)
    return review_snapshot(folder)


def review_snapshot(folder):
    return {name: file_fingerprint(folder / name, True)
            for name in ('preview_qc.json', 'social.json', 'EDITING_PLAN.md')}
