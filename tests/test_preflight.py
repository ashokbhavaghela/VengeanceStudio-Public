from contextlib import chdir, redirect_stderr
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.performance import tracked
from scripts.preflight import preflight
from scripts.workflow import Workflow


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        Path('media').mkdir()
        Path('jobs').mkdir()
        self.job = Path('jobs/sample.json')
        self.cfg = {'shots':[{'file':'a.wav'}]}
        self.dialog = self.enterContext(patch('scripts.workflow.ask', side_effect=AssertionError))
        self.enterContext(patch('scripts.preflight.shutil.which', return_value='/bin/tool'))

    def test_missing_before_dialog(self):
        with self.assertRaisesRegex(ValueError, 'a.wav'):
            preflight('basic',self.job,self.cfg)
        self.dialog.assert_not_called()

    def test_empty_link_and_missing_tools(self):
        source = Path('media/a.wav')
        source.touch()
        with patch('scripts.preflight.shutil.which', return_value=None):
            with self.assertRaisesRegex(ValueError,'ffmpeg.*ffprobe.*zenity.*a.wav'):
                preflight('basic',self.job,self.cfg)
        Path('media/link.wav').symlink_to('a.wav')
        with self.assertRaisesRegex(ValueError, 'link.wav'):
            preflight('longform', self.job, {'segments':[{'file':'link.wav'}]})
        self.dialog.assert_not_called()

    def test_all_engines_metadata_only(self):
        Path('media/a.wav').write_bytes(b'metadata only')
        Path('templates/presets').mkdir(parents=True)
        Path('templates/presets/gujarati_social.json').write_text('{}')
        with patch('scripts.workflow.probe', side_effect=AssertionError):
            preflight('basic',self.job,self.cfg)
            preflight('longform',self.job,{'segments':self.cfg['shots']})
            preflight('motion',self.job,{'scenes':[], 'audio':{'sfx':[{'file':'a.wav'}]}})
        self.dialog.assert_not_called()

    def test_wait_excluded_on_cancel(self):
        self.dialog.side_effect = ValueError('stop')
        log = StringIO()
        self.job.write_text('{"shots":[]}')
        from review_fixture import planned
        planned(self.job, {'shots':[]})
        flow = Workflow(self.job,'basic',{'shots':[]},'preview')
        @tracked('sample')
        def cancelled():
            flow.approve_final(Path('preview.mp4'))
        with redirect_stderr(log), patch('scripts.performance.perf_counter',side_effect=[0,1,4,6]):
            with self.assertRaisesRegex(ValueError,'stop'):
                cancelled()
        self.dialog.assert_called_once()
        self.assertIn('મંજૂરીની રાહ 3.000s (1 પ્રયાસ)',log.getvalue())
        self.assertIn('બાકી સમય 3.000s',log.getvalue())
