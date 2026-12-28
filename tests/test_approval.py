"""Approval checks run only on temporary, synthetic jobs. Never approve a final."""
from contextlib import chdir
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import studio
from review_fixture import planned, reviewed
from scripts import approval, workflow


class StepReview(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        Path('jobs').mkdir()
        self.job = Path('jobs/review.json')
        self.cfg = dict(layout='square', fps=30, shots=[])
        self.job.write_text(json.dumps(self.cfg))

    def test_dialog_failure_and_cancel(self):
        with patch('scripts.approval.subprocess.run') as run:
            run.side_effect = [subprocess.CompletedProcess([], 1), FileNotFoundError()]
            for _ in range(2):
                with self.assertRaises(ValueError):
                    approval.ask('ફાઇનલ નિકાસ', 'review', 'preview')
            self.assertIn('--default-cancel', run.call_args.args[0])
            self.assertEqual(run.call_count, 2)

    def test_local_tools_do_not_open_dialogs(self):
        with patch.object(approval,'ask',side_effect=AssertionError):
            for name in approval.TOOLS:
                approval.tool(name)
        with self.assertRaises(KeyError):
            approval.tool('final720')

    def test_preview_and_final_cancellation_all_engines(self):
        Path('templates/presets').mkdir(parents=True)
        Path('templates/presets/gujarati_social.json').write_text('{}')
        cfg = dict(self.cfg, scenes=[], segments=[])
        self.job.write_text(json.dumps(cfg))
        streams = dict(streams=[dict(codec_type='video'),dict(codec_type='audio')],
                       format=dict(duration='1'))
        for engine in ('basic','motion','longform'):
            folder = planned(self.job, cfg)
            with patch('scripts.social_pack.precheck'), patch('scripts.workflow.ask',side_effect=ValueError('stop')) as dialog, \
                 patch('scripts.workflow.probe',return_value=streams):
                flow = workflow.Workflow(self.job,engine,cfg,'preview')
                dest = Path(engine+'-preview.mp4')
                flow.encode(dest)
                flow.qc(dest)
                flow.commit(dest)
                dest.write_bytes(b'synthetic preview')
                flow.verified(dest)
                dialog.assert_not_called()
                with self.assertRaisesRegex(ValueError, 'Invalid render mode'):
                    workflow.Workflow(self.job,engine,cfg,'final720')
                reviewed(folder, studio.file_fingerprint(dest, True)['digest'])
                for count, mode in enumerate(('final1080','final1080'),1):
                    with self.assertRaisesRegex(ValueError,'stop'):
                        workflow.Workflow(self.job,engine,cfg,mode)
                    self.assertEqual(dialog.call_count,count)
                    self.assertIn(mode,dialog.call_args.args[-1])
                    self.assertIn(str(dest),dialog.call_args.args[-1])
                dest.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError,'Preview changed'):
                    workflow.Workflow(self.job,engine,cfg,'final1080')
                self.assertEqual(dialog.call_count,2)

    def test_no_skipping_and_no_reuse(self):
        with patch('scripts.workflow.ask') as dialog:
            planned(self.job, self.cfg)
            flow = workflow.Workflow(self.job, 'basic', self.cfg, 'preview')
            dest = Path('preview.mp4')
            with self.assertRaises(ValueError):
                flow.commit(dest)
            with self.assertRaises(ValueError):
                flow.verified(dest)
            flow.encode(dest)
            with self.assertRaises(ValueError):
                flow.commit(dest)
            with self.assertRaises(ValueError):
                flow.qc(Path('other.mp4'))
            flow.qc(dest)
            self.job.write_text('{}')
            with self.assertRaisesRegex(ValueError,'Job changed'):
                flow.commit(dest)
            dialog.assert_not_called()
            self.assertFalse(flow.record.exists())

    def test_missing_preview_never_prompts_for_final(self):
        with patch('scripts.workflow.ask') as dialog:
            with self.assertRaisesRegex(ValueError,'review a preview'):
                workflow.Workflow(self.job, 'basic', self.cfg, 'final1080')
            dialog.assert_not_called()
