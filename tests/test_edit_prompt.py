import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from scripts import edit_prompt as ep


class PromptTests(unittest.TestCase):
    def test_inputs(self):
        with TemporaryDirectory(dir='.') as tmp:
            root = Path(tmp)
            for name in ['take.mp4', 'demo.mp4', 'notes.txt']:
                (root/name).touch()
            (root/'alias.mp4').symlink_to('take.mp4')
            self.assertEqual(ep.select(root, None, ep.EXT), [root/'take.mp4'])
            for bad in ['../take.mp4', '/etc/passwd', 'alias.mp4', 'missing.mp4']:
                with self.assertRaises(ValueError):
                    ep.select(root, [bad], ep.EXT)

    def test_brief(self):
        clip = dict(duration=4, width=640, height=360, layout='wide', audio=False)
        result = ep.brief({'take.mp4': clip}, [], {})
        self.assertTrue(result.startswith('EDIT'))
        self.assertNotIn('કૅપ્શન', result)
        ref = dict(duration=3, layout='vertical', cuts=[1], median_shot_s=1.5)
        result = ep.brief({'take.mp4': clip}, [], {'sample.mp4': ref})
        self.assertIn('vertical', result)
        self.assertIn('1.5s', result)
        self.assertIn('ફક્ત શૈલી', result)
