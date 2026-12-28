"""Use only disposable local copies for end-to-end cleanup checks."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def verify(root):
    def run(*args):
        subprocess.run([str(root/'vengeance'), *args], cwd=root, check=True)

    for name in ('studio.py','scout.py','vengeance','media/demo.mp4'):
        (root/name).parent.mkdir(exist_ok=True)
        shutil.copy2(ROOT/name,root/name)
    for name in ('scripts','templates'):
        shutil.copytree(ROOT/name,root/name,ignore=shutil.ignore_patterns('__pycache__'))
    (root/'jobs').mkdir()
    for job in ['basic','motion','long']:
        spec = dict(layout='square',fps=30)
        cut = dict(file='demo.mp4',start=0,end=.8)
        if job=='basic':
            spec['shots'] = [cut]
        elif job=='motion':
            spec['scenes'] = [dict(source='demo.mp4',duration=.8)]
            spec['overlays'] = [dict(type='counter',start=0,end=.7,count_duration=.4)]
        else:
            spec.update(quality='final720',segments=[cut])
        filename = job+'.json'
        (root/'jobs'/filename).write_text(json.dumps(spec))
        if job=='basic':
            run('scout','proxy','demo.mp4','basic_proxy', '0','1')
            run('preview',filename)
            run('final720',filename)
        elif job=='motion':
            run('motion',filename)
            run('motion',filename,'--mode','final720')
        else:
            (root/'jobs'/filename).write_text(json.dumps(dict(spec, quality='preview')))
            run('longform',filename)
            (root/'jobs'/filename).write_text(json.dumps(spec))
            run('longform',filename)
        output = root/('out' if job=='basic' else 'exports')/(job+'-final720.mp4')
        preview = root/('out' if job=='basic' else 'previews')/(job+'-preview.mp4')
        assert output.is_file()
        run('clean','--dry-run')
        if job!='long':
            assert preview.is_file()
        run('CLEAN')
        assert output.is_file() and not preview.exists()
        assert (root/'jobs'/filename).is_file() and (root/'media/demo.mp4').is_file()
        assert not (root/'out/basic_proxy.mp4').exists()
        assert not list((root/'assets/generated').glob('counter_*'))
        assert not (root/'temp/long').exists()
        run('clean')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='vs-clean-') as directory:
        verify(Path(directory))
