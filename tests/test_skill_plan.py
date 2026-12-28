from pathlib import Path
import json
import subprocess
import tempfile
import unittest

from scripts import skill_plan, style


def names(cfg=None, needs=()):
    return [item['skill'] for item in skill_plan.route(cfg, needs)]


class SkillSelection(unittest.TestCase):
    def test_every_guide_is_reachable(self):
        paths = {p.relative_to(skill_plan.ROOT) for p in
                 (skill_plan.ROOT/'.agents/skills').glob('*/SKILL.md')}
        all_rows = skill_plan.route(needs=skill_plan.NEEDS)
        self.assertEqual(paths, {Path(row['path']) for row in all_rows})
        self.assertEqual(len(paths), len(all_rows))

    def test_trim_and_captions(self):
        self.assertEqual(names({'shots':[{'fit':'pad'}]}),
                         ['editing-foundations','story-edit','finish-qc'])
        result = names({'segments':[{'srt':'voice.srt'}]})
        self.assertIn('auto-captions',result)
        self.assertIn('typography-layout',result)
        self.assertNotIn('motion-graphics',result)

    def test_phone_and_mix(self):
        scenes = [{'id':i} for i in ('proof','close','question','demo','payoff')]
        cfg = dict(scenes=scenes, audio={'sfx':[]})
        self.assertIn('capcut-reel',names(cfg))
        self.assertNotIn('sound-design',names(cfg))
        cfg['audio']['sfx'].append({'at':2})
        result = names(cfg,['reference','phone','color'])
        self.assertIn('reference-style',result)
        self.assertIn('sound-design',result)
        self.assertIn('color-design',result)
        self.assertEqual(result.count('motion-graphics'),1)
        self.assertEqual(result[-1],'finish-qc')

    def test_two_cameras_and_legacy(self):
        result = names({'scenes':[{'source2':'b.mp4'}]})
        self.assertTrue({'smart-reframe','sound-design','scene-analysis'} <= set(result))
        self.assertNotIn('capcut-reel',result)
        self.assertIn('sound-design',names({'shots':[[1,3]],'gain_db':-2}))

    def test_course_not_a_pacing_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            group = Path(tmp)/'editing_course_2026'
            group.mkdir()
            (group/('b'*64+'.json')).write_text('{}')
            self.assertEqual(style.profiles(group),[])
            with self.assertRaises(ValueError):
                style.learn(group,Path('missing.mkv'))

    def test_read_only_cli(self):
        command = [str(skill_plan.ROOT/'vengeance'),'skills','--json','--job']
        rows = json.loads(subprocess.check_output(command+['demo_v01.json']))
        self.assertIn('auto-captions',[row['skill'] for row in rows])
        self.assertNotEqual(subprocess.run(command+['../escape'],capture_output=True).returncode,0)

    def test_mobile_course_routes_and_phone_separation(self):
        mobile = names({'style':'capcut_mobile','scenes':[{'duration':2}]})
        self.assertIn('capcut-mobile',mobile)
        self.assertIn('motion-graphics',mobile)
        self.assertNotIn('capcut-reel',mobile)
        self.assertNotIn('capcut-mobile',names(needs=['phone']))
        combined = names(needs=['capcut','phone','text','beats'])
        self.assertTrue({'capcut-mobile','capcut-reel','typography-layout','sound-design'} <= set(combined))
        self.assertEqual(combined.count('motion-graphics'),1)
        self.assertEqual(combined[-1], 'finish-qc')

    def test_mobile_course_is_not_a_cut_profile(self):
        from argparse import Namespace
        group = skill_plan.ROOT/'style_library/capcut_mobile'
        self.assertTrue((group/'STYLE.md').is_file())
        self.assertEqual(style.profiles(group),[])
        with self.assertRaisesRegex(ValueError,'Course techniques'):
            style.learn(group, Path('not-a-clip'))
        with self.assertRaisesRegex(ValueError,'need capcut'):
            style.plan(Namespace(style=group.name))

    def test_mobile_course_examples(self):
        from scripts.timeline import rates, compute_timeline_duration
        from scripts.motion_engine import SUPPORTED_XFADES, _build_camera_filters
        from scripts.presets import load_preset
        cfg = json.loads((skill_plan.ROOT/'style_library/capcut_mobile/examples.json').read_text())
        self.assertAlmostEqual(rates(cfg['action_scene_fields'])[-1][3],3.75)
        for name in ('zoom_hold_scene_fields','ease_out_scene_fields'):
            scene = cfg[name]
            chain = _build_camera_filters('[v]',scene,360,640,1080,1920,load_preset())
            self.assertIn('crop=',chain)
        join = cfg['incoming_scene_fields']
        self.assertIn(join['transition_in']['type'],SUPPORTED_XFADES)
        total = compute_timeline_duration([dict(duration=2),dict(duration=2,**join)])
        self.assertEqual(total,3.75)
        for cue in cfg['comparison_overlays']:
            self.assertTrue(0 <= cue['start'] < cue['end'] <= total)
