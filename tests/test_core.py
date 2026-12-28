import json
from pathlib import Path
import tempfile
import unittest

import studio
from scripts.presets import list_presets, load_preset
from scripts.timeline import compute_timeline_duration, split_ranges


class Compatibility(unittest.TestCase):
    def test_presets(self):
        for name in list_presets():
            p = load_preset(name)
            scenes = [dict(duration=4), dict(duration=4, transition_in={'type':'fade'})]
            self.assertAlmostEqual(compute_timeline_duration(scenes,p),8-p['transitions']['duration_s'])
        with self.assertRaises(ValueError):
            compute_timeline_duration([dict(duration=1), dict(duration=1, transition_in={'duration':.7})])

    def test_existing_timeline(self):
        self.assertEqual(compute_timeline_duration(json.loads(Path('jobs/showcase_v01_mg.json').read_text())['scenes']),20)
        self.assertEqual(studio.parse_fps('30000/1001')[1],'30000/1001')

    def test_long_takes(self):
        rows = list(split_ranges([dict(start=2,end=1202.1)],600))
        self.assertTrue(all(.25 <= r['end']-r['start'] <= 600 for r in rows))
        self.assertEqual(rows[-1]['end'],1202.1)
        self.assertTrue(all(a['end']==b['start'] for a,b in zip(rows,rows[1:])))

    def test_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d)/'test.partial.mp4'
            f.write_bytes(b'preserve')
            studio.cleanup_stale_partial(f)
            self.assertEqual(next(Path(d).glob('*.recovered-*')).read_bytes(),b'preserve')


class Story(unittest.TestCase):
    def test_opener_and_payoff(self):
        from scripts.director import story
        doc = {'source':{'name':'demo.mp4'},'segments':[
            dict(source_start=i,source_end=i+1,text=t)
            for i,t in enumerate(['નમસ્તે','કેમ ૩ રંગ?','વચ્ચેનું દૃશ્ય','જવાબ અહીં છે.'])]}
        cfg = story(doc,2,'રંગ')
        self.assertEqual([s['start'] for s in cfg['scenes']],[1,3])
        self.assertIn('topic',cfg['review']['hook_candidates'][0]['reasons'])
        self.assertNotEqual(story(doc,2,choice=2)['scenes'][0]['start'],1)
        with self.assertRaises(ValueError):
            story(doc,.1)


class Timing(unittest.TestCase):
    def test_curve(self):
        from scripts.timeline import rates, output_time
        parts = rates(dict(duration=2,speed_ramp=[[0,.5],[1,1.5],[2,1]]))
        self.assertAlmostEqual(parts[-1][3],2.25)
        self.assertAlmostEqual(output_time(parts,.375),.5)
        self.assertAlmostEqual(output_time(parts,1),1)
        self.assertAlmostEqual(output_time(parts,2.25),2)
        with self.assertRaises(ValueError):
            rates(dict(duration=1,speed=0))


class Grade(unittest.TestCase):
    def test_looks(self):
        from scripts.grade import grade_chain, LOOKS
        for name in LOOKS:
            grade_chain({'look':name},[])
        for bad in [{'gamma':0},{'lut':'../test.cube'},{'shadows':[0,0,2]}]:
            with self.assertRaises(ValueError):
                grade_chain(bad,[])
        self.assertIn('lut3d',grade_chain(dict(lut='amber.cube'),[]))


class Captions(unittest.TestCase):
    def test_slow_and_dissolve(self):
        from scripts.timeline import sync_motion
        cfg = {'scenes':[dict(type='title_card',duration=1),
                         dict(source='a.mp4',start=2,duration=2,speed=.5),
                         dict(source='b.mp4',duration=2,transition_in={'duration':.4}),
                         dict(source='a.mp4',duration=4,mute_source_audio=True)]}
        word = dict(word='ખબર',source_start=2.25,source_end=2.8)
        docs = {'a.mp4':[dict(source_start=2,source_end=3,text='ખબર',words=[word])],
                'b.mp4':[dict(source_start=0,source_end=2,text='પછી')]}
        a,b = sync_motion(cfg,docs)
        self.assertEqual((a['start'],a['end'],b['start'],b['end']),(1,2.8,2.8,4.6))
        self.assertEqual(a['words'][0]['start'],1.5)


class Cutaways(unittest.TestCase):
    def test_catalog(self):
        from scripts.director import add_broll
        scenes = [dict(duration=2,transcript=t) for t in ['મારું લેપટોપ','લેપટોપ','ખબર']]
        add_broll(dict(scenes=scenes),json.loads(Path('templates/broll_catalog.json').read_text()))
        self.assertEqual(scenes[0]['broll']['matched_tags'],['લેપટોપ'])
        self.assertFalse(any('broll' in s for s in scenes[1:]))


class Thermal(unittest.TestCase):
    def test_cooling_and_capture(self):
        from unittest.mock import patch, MagicMock
        import subprocess
        proc = MagicMock()
        proc.poll.return_value = None
        proc.returncode = 0
        proc.communicate.side_effect = [subprocess.TimeoutExpired('fake',2),('done','')]
        with patch('studio.subprocess.Popen') as p, patch('studio._read_cpu_temp',side_effect=[65,82,74,68,67]), patch('studio.time.sleep'):
            p.return_value.__enter__.return_value = proc
            self.assertEqual(studio.run_monitored(['fake'],capture_output=True).stdout,'done')
            self.assertEqual([s.args[0] for s in proc.send_signal.call_args_list],
                             [studio.signal.SIGSTOP,studio.signal.SIGCONT])

    def test_failure(self):
        import subprocess,sys
        with self.assertRaises(subprocess.CalledProcessError):
            studio.run_monitored([sys.executable,'-c','raise SystemExit(3)'],check=True)


class Guards(unittest.TestCase):
    def test_asr_loop(self):
        from scripts.transcribe import _parse_whisper_segments
        doc = {'result':{'language':'gu'},'transcription':[
            {'offsets':{'from':0,'to':3000},'text':'ని'*40}]}
        _,kept,rejected = _parse_whisper_segments(doc,0,[],'demo.mp4')
        self.assertFalse(kept)
        self.assertEqual(rejected[0]['reason'],'repeated_token_loop')

    def test_excess_heat(self):
        from unittest.mock import patch, MagicMock
        import subprocess
        proc = MagicMock()
        proc.poll.return_value = None
        proc.communicate.side_effect = subprocess.TimeoutExpired('fake',1)
        with patch('studio.subprocess.Popen') as p, patch('studio._read_cpu_temp',side_effect=[65,100]):
            p.return_value.__enter__.return_value = proc
            with self.assertRaises(ValueError):
                studio.run_monitored(['fake'])
            proc.kill.assert_called_once()

    def test_partial_unicode(self):
        from scripts.transcribe import read_whisper_json, _parse_whisper_segments
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'asr.json'
            p.write_bytes(b'{"transcription":[{"text":"a\\u0ab0","tokens":[{"text":"\xe0\xaa"}]},'
                          b'{"text":"\xe0\xaa","offsets":{"from":100,"to":500}}]}')
            doc = read_whisper_json(p)
            a,b = doc['transcription']
            self.assertEqual((a['text'],a['tokens']),('aર',[]))
            doc['transcription']=[b]
            _,kept,rejected = _parse_whisper_segments(doc,0,[],'test.mp4')
            self.assertFalse(kept)
            self.assertEqual(rejected[0]['reason'],'incomplete_unicode')
