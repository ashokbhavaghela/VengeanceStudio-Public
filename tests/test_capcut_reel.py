from contextlib import chdir
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from scripts import capcut_reel as reel
from scripts.timeline import compute_timeline_duration


class CapcutReel(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(chdir(tmp.name))
        Path('media').mkdir()
        for name in ['talk.mp4','phone.mp4','click.wav','proof.mp4']:
            Path('media',name).touch()
        info = {'format':{'duration':'30'},'streams':[
            {'codec_type':'video','width':1080,'height':1920,'avg_frame_rate':'30000/1001'},
            {'codec_type':'audio'}]}
        self.enterContext(patch.object(reel,'probe',return_value=info))

    def run_job(self,*args):
        argv = ['capcut_reel','talk.mp4','--job','test_v01','--seconds','18','--start','2',*args]
        with patch('sys.argv',argv), patch('scripts.approval.tool') as dialog:
            reel.main()
            dialog.assert_called_once_with('capcut_reel')
        return json.loads(Path('jobs/test_v01.json').read_text())

    def test_adapt(self):
        doc = self.run_job('--beats','4','6','8','16','--fit','crop','--screen','phone.mp4','3',
                           '--proof','proof.mp4','1','--label','6','7','શું?','--sfx','6','click.wav','-16')
        scenes = doc['scenes']
        self.assertEqual([s['start'] for s in scenes], [2,6,8,10,18])
        self.assertEqual(compute_timeline_duration(scenes),18)
        self.assertEqual(doc['fps'],'30000/1001')
        self.assertEqual(scenes[3]['pip']['rel_end'],8)
        self.assertEqual(scenes[3]['pip']['start'],3)
        self.assertEqual(doc['overlays'][0]['text'],'શું?')
        self.assertEqual(doc['audio']['sfx'][0]['at'],6)
        with self.assertRaises(FileExistsError):
            self.run_job()
        self.assertEqual(json.loads(Path('jobs/test_v01.json').read_text()), doc)

    def test_boundaries(self):
        for args in (['--beats','5','3','7','12'], ['--screen','phone.mp4','27'],
                     ['--label','1','22','X'], ['--proof','../bad.mp4','0'],
                     ['--sfx','19','click.wav','-10'], ['--job','../unsafe']):
            with self.assertRaises(ValueError):
                self.run_job(*args)
        self.assertFalse(Path('jobs/test_v01.json').exists())

    def test_plain(self):
        doc = self.run_job()
        self.assertEqual(doc['duration'],18)
        self.assertTrue(all(s['fit']=='pad' and 'pip' not in s for s in doc['scenes']))
