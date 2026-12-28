"""Exercise real preview engines on synthetic footage, never approve an export."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def exercise(root):
    import sys
    sys.path.insert(0, str(ROOT))
    from review_fixture import planned
    for name in ('studio.py', 'vengeance'):
        shutil.copy2(ROOT/name, root/name)
    shutil.copytree(ROOT/'scripts', root/'scripts')
    shutil.copytree(ROOT/'templates', root/'templates')
    for name in ('media','jobs'):
        (root/name).mkdir()
    video = root/'media/source.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=blue:s=320x320:r=30',
                    '-f','lavfi','-i','sine=frequency=440','-t','1','-c:v','libx264',
                    '-threads','1','-c:a','aac',str(video)], check=True)
    def run(*args, error=None):
        result = subprocess.run([root/'vengeance',*args],cwd=root,capture_output=True,text=True)
        if error:
            assert result.returncode and error in result.stderr, result.stderr
        else:
            assert not result.returncode, result.stderr
    shot = dict(file=video.name,start=0,end=.8)
    for engine in ('basic','motion','longform'):
        name = engine+'.json'
        job = root/'jobs'/name
        cfg = dict(layout='square',fps=30)
        if engine == 'basic':
            cfg['shots'] = [shot]
            preview, final = ['preview',name], ['final1080',name]
        elif engine == 'motion':
            cfg['scenes'] = [dict(source=video.name,duration=.8)]
            preview, final = ['motion',name], ['motion',name,'--mode','final1080']
        else:
            cfg.update(segments=[shot],quality='final1080')
            preview = final = ['longform',name]
        job.write_text(json.dumps(cfg))
        run(*final,error='review a preview')
        if engine=='longform':
            cfg['quality']='preview'
        job.write_text(json.dumps(cfg))
        from contextlib import chdir
        with chdir(root):
            planned(job, cfg)
        run(*preview)
        if engine=='longform':
            cfg['quality']='final1080'
        job.write_text(json.dumps(dict(cfg,layout='vertical')))
        run(*final,error='stale skill plan')
        job.write_text(json.dumps(cfg))
        stat = video.stat()
        original = video.read_bytes()
        video.write_bytes(original + b'changed')
        run(*final,error='Edit changed')
        video.write_bytes(original)
        os.utime(video, ns=(stat.st_atime_ns,stat.st_mtime_ns))
        record = json.loads((root/'analysis'/engine/'verified_preview.json').read_text())
        with (root/record['path']).open('ab') as fh:
            fh.write(b'changed')
        run(*final,error='Preview changed')
        assert not list(root.rglob('*-final1080.mp4'))
        print(engine, 'passed')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        exercise(Path(folder))
