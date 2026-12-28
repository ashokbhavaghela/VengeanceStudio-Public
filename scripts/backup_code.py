"""Build a reviewed code-only delta for the private GitHub connector. No network access."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / 'backups' / 'github-state.json'
PATTERNS = (
    'AGENTS.md','GEMINI.md','Master-Prompt.md','PROMPT.md','README.md','SOCIAL.md',
    'START.md','SUGGEST.md','UPGRADE.md','studio.py','scout.py','vengeance','restore.sh',
    '.gitignore','scripts/*.py','scripts/*.tsx','tests/*.py','templates/*.json',
    'templates/presets/*.json','templates/job/*.md','templates/job/*.json','templates/job/ERROR_LOG.txt',
    '.agents/skills/*/SKILL.md','style_library/EDITING_SKILLS.json','style_library/LEARN_TIMING.json',
    'style_library/*/STYLE.md','style_library/*/*.json','style_library/*/*.timing.md',
    'tools/VERSIONS.json','jobs/demo_v01.json','jobs/demo_v01.srt',
    'jobs/showcase_v01_mg.json','jobs/showcase_v01_mg.srt')
SECRET = re.compile(r'gh[pousr]_[A-Za-z0-9]{25}|github_pat_[A-Za-z0-9_]{20}|BEGIN [\w ]*PRIVATE KEY|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9]{20}|://[^/\s]+:[^/\s]+@|(?:password|api_key|access_token)\s*[:=]\s*["\x27][^"\x27]{8}', re.I)


def content(path):
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 512000:
        raise ValueError(f'Check file type or size: {path.name}')
    data = path.read_bytes().decode('utf8')
    if '\x00' in data or SECRET.search(data):
        raise ValueError(f'Manual privacy review required: {path.name}')
    return data


def snapshot():
    paths = sorted({p for pattern in PATTERNS for p in ROOT.glob(pattern)})
    entries = {}
    with tempfile.TemporaryDirectory(prefix='vs-snapshot-') as tmp:
        def git(*args):
            return subprocess.check_output(['git', *args], cwd=tmp, text=True).strip()
        git('init','-q')
        for p in paths:
            name = p.relative_to(ROOT).as_posix()
            if not re.fullmatch(r'[a-zA-Z0-9_./-]+', name):
                raise ValueError('Review unsupported file name')
            data = content(p)
            target = Path(tmp)/name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_text(data, encoding='utf8')
            mode = '100755' if name in ('vengeance','restore.sh') else '100644'
            target.chmod(int(mode[-3:],8))
            entries[name] = dict(path=name,mode=mode,type='blob',content=data)
        git('add','-f','--',*entries)
        tree = git('write-tree')
        ids = {line.split('\t')[1]:line.split()[1] for line in git('ls-files','-s').splitlines()}
    return tree, ids, entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payload',action='store_true')
    parser.add_argument('--record',nargs=2,metavar=('VERIFIED_COMMIT','VERIFIED_TREE'))
    args = parser.parse_args()
    if STATE.is_symlink() or STATE.parent.is_symlink():
        raise ValueError('Invalid state path')
    old = json.loads(STATE.read_text())
    tree, ids, entries = snapshot()
    missing = sorted(set(old['files'])-set(ids))
    if missing:
        raise ValueError('Review missing paths before backup: '+str(missing))
    changed = [k for k in ids if ids[k] != old['files'].get(k)]
    if args.record:
        head, verified = args.record
        if tree != verified or not re.fullmatch('[0-9a-f]{40}',head):
            raise ValueError('Verified tree does not match local data')
        with tempfile.NamedTemporaryFile('w',dir=STATE.parent,delete=False) as f:
            json.dump(dict(head=head,tree=tree,files=ids),f,indent=2)
        os.replace(f.name,STATE)
    result = dict(parent=old['head'],base=old['tree'],tree=tree,count=len(ids),changed=changed)
    if args.payload:
        result['entries'] = [entries[k] for k in changed]
    print(json.dumps(result,ensure_ascii=False))


if __name__ == '__main__':
    main()
