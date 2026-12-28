"""Small local integration suite. Never update the real jobs, assets or exports."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from studio import heavy_lock, check_thermal_ram


def smoke(root):
    for name in ('studio.py','scout.py','vengeance'):
        shutil.copy2(ROOT/name,root/name)
    for name in ('scripts','templates','assets/showcase','assets/luts'):
        shutil.copytree(ROOT/name,root/name,ignore=shutil.ignore_patterns('__pycache__'))
    for name in ('media/demo.mp4','jobs/demo_v01.json','jobs/demo_v01.srt','jobs/showcase_v01_mg.json'):
        (root/name).parent.mkdir(exist_ok=True)
        shutil.copy2(ROOT/name,root/name)
    (root/'.venv').symlink_to(ROOT/'.venv',target_is_directory=True)

    def run(*args):
        if args[0] in ('preview', 'motion'):
            from contextlib import chdir
            from review_fixture import planned
            job = root/'jobs'/args[1]
            with chdir(root):
                planned(job, json.loads(job.read_text()))
        subprocess.run([str(root/'vengeance'),*args],cwd=root,check=True)

    def verify(path,duration):
        data = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams',
                          '-of','json',str(root/path)]))['streams']
        assert [s['codec_name'] for s in data]==['h264','aac'],path
        assert all(abs(float(s['duration'])-duration)<.04 for s in data), path

    run('preview','demo_v01.json')
    verify('out/demo_v01-preview.mp4',4)
    run('story','demo.mp4','--srt','jobs/demo_v01.srt','--job','story')
    run('motion','story.json')
    verify('previews/story-preview.mp4',3.6)
    run('beats','assets/showcase/showcase_music.wav','demo.mp4','--every','2','--seconds','4','--job','beat')
    run('motion','beat.json')
    verify('previews/beat-preview.mp4',4)

    cfg = dict(layout='vertical',grade=dict(look='film',lut='amber.cube'),
               scenes=[dict(source='demo.mp4',duration=2,speed_ramp=[[0,.5],[1,1.5],[2,1]],smooth=True),
                       dict(source='demo.mp4',duration=1,speed=.5),
                       dict(source='demo.mp4',duration=1,transition_in=dict(type='fade'))],
               overlays=[dict(type='metric',value=75,title='પ્રગતિ',detail='ગુજરાતી',start=0,end=2)])
    (root/'jobs/grade.json').write_text(json.dumps(cfg))
    run('motion','grade.json')
    verify('previews/grade-preview.mp4',3.65)
    # Two otherwise identical cameras with a known offset and shared recorded sound.
    for lag in (0,320):
        subprocess.run(['ffmpeg','-nostdin','-v','error','-threads','1','-i','media/demo.mp4',
                        '-i',str(ROOT/'tools/whisper.cpp/samples/jfk.wav'),'-map','0:v','-map','1:a',
                        '-af',f'adelay={lag}:all=1','-c:v','copy','-c:a','aac','-t','4',
                        f'media/cam{lag}.mp4'],cwd=root,check=True)
    run('sync','cam0.mp4','cam320.mp4','--audio','mix','--job','dual')
    assert abs(json.loads((root/'jobs/dual.json').read_text())['review']['lag']-.32)<.005
    run('motion','dual.json')
    verify('previews/dual-preview.mp4',3.68)
    print('Five isolated projects passed.')


if __name__=='__main__':
    with heavy_lock(), tempfile.TemporaryDirectory(prefix='vengeance-smoke-') as d:
        check_thermal_ram(min_mem_gib=1.5,out_dir=d,label='smoke')
        smoke(Path(d))
