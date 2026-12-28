"""Only synthetic planner and review records for isolated unit tests."""
import json
from pathlib import Path
from scripts.skill_plan import evidence


def planned(job, cfg):
    folder = Path('analysis') / job.stem
    folder.mkdir(parents=True, exist_ok=True)
    for stage, name, edit in [('before', None, {}), ('after', job.stem, cfg)]:
        record = evidence(name, edit, ['thumbnail'], [])
        (folder / f'skills_{stage}.json').write_text(json.dumps(record))
    (folder/'EDITING_PLAN.md').write_text('\n'.join(record['skills']))
    return folder


def reviewed(folder, digest):
    qc = {k: dict(status='passed', evidence='synthetic test observation')
          for k in ('story', 'framing', 'audio', 'captions', 'skills')}
    (folder/'preview_qc.json').write_text(json.dumps(dict(qc, preview_digest=digest)))
    (folder/'social.json').write_text(json.dumps(dict(preview_digest=digest, story='test', script='silent')))
