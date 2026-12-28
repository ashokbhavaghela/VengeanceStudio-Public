import contextlib
import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from scripts import prompt_media as pm, story_prompt as sp, edit_prompt


class AgentReview(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(contextlib.chdir(tmp))

    def test_audio_boundaries(self):
        for duration in (.01, 1, 5, 5.01, 20, 20.25, 3600):
            parts = list(pm.windows(duration))
            self.assertEqual(parts[0]['start'], 0)
            self.assertEqual(parts[-1]['end'], duration)
            self.assertTrue(all(a['end'] == b['start'] for a,b in zip(parts, parts[1:])))
        def decode(args, **kwargs):
            with wave.open(args[-1], 'wb') as out:
                out.setparams((1,2,pm.RATE,0,'NONE',''))
                out.writeframes(b''.join(bytes([v,0])*pm.RATE for v in range(21)))
        with patch.object(pm, 'run_monitored', side_effect=decode) as decoder:
            rows, duration = pm.audio_parts('input.mp4', Path('.'), 21)
        self.assertEqual(decoder.call_count, 1)
        self.assertEqual(duration, 21)
        self.assertEqual([(p['play_from'],p['play_to']) for p in rows], [(0,6),(4,21),(19,21)])
        with wave.open(rows[1]['file']) as f:
            self.assertEqual(f.getnframes(), 17*pm.RATE)
            self.assertEqual(f.readframes(1), bytes([4,0]))

    def test_source_review(self):
        path = Path('media/test.mp4')
        path.parent.mkdir()
        path.write_bytes(b'clip')
        fp = pm.file_fingerprint(path)
        def scan(src, job_name, with_scdet, review_grid):
            params = dict(with_scdet=with_scdet)
            report = dict(source=fp, params=params, duration=1, audio=dict(has_audio=True),
                          video=dict(has_video=True),
                          cache_signature=pm.json_sha256(dict(source=fp,params=params)))
            cache = Path('analysis')/job_name
            if review_grid:
                pm.style.save(cache/'av_analysis.json',report)
                tmp = Path(review_grid[1][-1]).parent
                (tmp/'clock.txt').write_text('frame:0 pts:0\nframe:1 pts:40000\n')
                (tmp/'frames_00000.jpg').write_bytes(b'jpeg')
            return report
        def audio(path, folder, duration):
            (folder/'listen_00000.wav').write_bytes(b'pcm')
            return [dict(next(pm.windows(duration)),file='listen_00000.wav')], duration
        video = dict(audio=True, layout='wide', duration=1)
        with patch.object(pm,'analyze_av',side_effect=scan), patch.object(pm,'check_thermal_ram'), \
             patch.object(pm,'audio_parts',side_effect=audio) as decode:
            row = pm.prepare_source(path,fp,video)
            self.assertEqual(pm.prepare_source(path,fp,video),row)
            self.assertEqual(decode.call_count, 1)
        name = str(path)
        data = {name: row}
        span = dict(first=0,last=1,observation='wave')
        interval = dict(start=0,end=1,kind='speech',heard='greeting',transcript='hello')
        record = dict(source=fp,complete=True,method='agent',kind='speech',dialogue='greeting',
                      sound='room',uncertainty='none',intervals=[interval])
        plan = dict(visual_review={name:dict(second=0,observation='wave',ranges=[span])},
                    audio_review={name:'listened'}, listening={name:record})
        sp.require_evidence(Path('.'),data,plan)
        for target, key, wrong in [(span,'first',1),(span,'last',0),(record,'method','whisper'),
                                   (interval,'transcript',''),(plan['audio_review'],name,'speech')]:
            with self.subTest(key=key), patch.dict(target,{key:wrong}), self.assertRaises(ValueError):
                sp.require_evidence(Path('.'),data,plan)
        (Path(row['review_index']).parent/'listen_00000.wav').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            sp.require_evidence(Path('.'),data,plan)

    def test_no_asr_flags(self):
        for args in [['--story-speech','token'],['--speech','token','media/a.mp4']]:
            with patch('sys.argv',['prompt',*args]), patch('sys.stderr'), self.assertRaises(SystemExit):
                edit_prompt.main()

    def test_bad_clock(self):
        for data in ('frame:0 pts:1', 'frame:0 pts:0\nframe:2 pts:5', 'frame:0 pts:0\nframe:1 pts:0'):
            Path('clock.txt').write_text(data)
            with self.assertRaises(ValueError):
                pm.read_clock(Path('.'))

    def test_example(self):
        guide = (sp.studio.R/'PROMPT.md').read_text()
        plan = json.loads(guide.split('```json')[1].split('```')[0])
        for record in plan['listening'].values():
            sp.check_listening(record,{},1,'guide',False)
            sp.check_agent_intervals(record,list(pm.windows(1)),'guide')
