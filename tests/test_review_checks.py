import json
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import studio
from scripts import longform, review_checks, social_pack, story_prompt, workflow
from review_fixture import planned, reviewed


class ReviewChecks(TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.cfg = dict(layout='square', shots=[])
        self.job = Path('jobs/sample.json')
        self.job.parent.mkdir()
        self.job.write_text(json.dumps(self.cfg))
        self.dialog = self.enterContext(patch('scripts.workflow.ask', side_effect=AssertionError))

    def test_missing_and_stale_plans(self):
        with self.assertRaisesRegex(ValueError, 'skills_before'):
            workflow.Workflow(self.job, 'basic', self.cfg, 'preview')
        folder = planned(self.job, self.cfg)
        with self.assertRaisesRegex(ValueError, 'stale skill'):
            review_checks.planning(folder, dict(self.cfg, layout='feed'), [])
        (folder/'EDITING_PLAN.md').write_text('story-edit')
        with self.assertRaisesRegex(ValueError, 'skill decision'):
            review_checks.planning(folder, self.cfg, [])
        self.dialog.assert_not_called()

    def test_preview_binding_and_incomplete_pack(self):
        folder = planned(self.job, self.cfg)
        reviewed(folder, 'old')
        with self.assertRaisesRegex(ValueError, 'current preview'):
            review_checks.final_review(folder, 'new', self.cfg, [])
        reviewed(folder, 'new')
        with self.assertRaisesRegex(ValueError, 'moments'):
            review_checks.final_review(folder, 'new', self.cfg, [])
        path = folder/'preview_qc.json'
        qc = json.loads(path.read_text())
        qc['audio']['status'] = 'unverified'
        path.write_text(json.dumps(qc))
        with self.assertRaisesRegex(ValueError, 'audio'):
            review_checks.final_review(folder, 'new', self.cfg, [])
        self.dialog.assert_not_called()

    def test_bad_dimensions_stop_delivery(self):
        dest = Path('synthetic.mp4')
        from types import SimpleNamespace
        for layout, (w,h) in studio.LAYOUT_DIMS.items():
            result = SimpleNamespace(stage='saving', target=dest, preview=False,
                                     plan=dict(edit=dict(layout=layout)))
            info = dict(streams=[dict(codec_type='video', codec_name='h264', width=w, height=h-1),
                                 dict(codec_type='audio', codec_name='aac')])
            with patch('scripts.workflow.probe', return_value=info):
                with self.assertRaisesRegex(ValueError, 'layout'):
                    workflow.Workflow.verified(result, dest)
                self.assertEqual(result.stage, 'saving')
                info['streams'][0]['height'] = h
                workflow.Workflow.verified(result, dest)
                self.assertEqual(result.stage, 'done')

    def test_overheated_chunk_is_not_invalidated(self):
        clip = Path('clip.mkv')
        clip.write_bytes(b'synthetic')
        spec = dict(job_sig='abc', seg_hash='def', segment=dict(start=0, end=1))
        fp = studio.file_fingerprint(clip, True)
        record = dict(spec, chunk_size=fp['size'], chunk_sha256=fp['digest'])
        info = dict(streams=[dict(codec_type='video', codec_name='h264', width=400, height=400,
                                  pix_fmt='yuv420p', duration=1),
                             dict(codec_type='audio', codec_name='pcm_s16le')])
        with patch.object(longform, 'probe', return_value=info), patch.object(
                longform, 'run_monitored', side_effect=studio.ThermalStop('hot')):
            with self.assertRaises(studio.ThermalStop):
                longform._verify_cached_chunk(clip, spec, record, 400, 400, 30)

    def test_overheat_does_not_skip_frame_or_start_command(self):
        with patch.object(studio, '_read_cpu_temp', return_value=100), patch.object(
                studio.subprocess, 'Popen') as run:
            with self.assertRaises(studio.ThermalStop):
                social_pack.sample(Path('x.mp4'), 0, None)
            with self.assertRaises(studio.ThermalStop):
                studio.run_monitored(['synthetic'])
            run.assert_not_called()

    def test_visual_review_and_reference_rhythm_required(self):
        name = 'references/a.mp4'
        inputs = {name:dict(fingerprint={}, reference=dict(duration=2, audio=False,
                                                            cuts=[], median_shot_s=2))}
        with self.assertRaisesRegex(ValueError, 'visual review'):
            story_prompt.require_evidence(Path('.'), inputs, {})
        note = dict(second=1, observation='hand gesture')
        with self.assertRaisesRegex(ValueError, 'rhythm'):
            story_prompt.require_evidence(Path('.'), inputs, dict(visual_review={name:note}))
