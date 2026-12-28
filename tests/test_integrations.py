import subprocess
import unittest

from scripts.skill_plan import ROOT, route


class IntegrationTests(unittest.TestCase):
    def test_sources(self):
        def tools(cfg):
            return ' '.join(row['tools'] for row in route(cfg))
        self.assertNotIn('integration', tools({'shots':[{'fit':'pad'}]}))
        self.assertNotIn('Earshot', tools({'gain_db':-2}))
        self.assertIn('Earshot', tools({'audio':{'sfx':[{'at':1}]}}))
        self.assertIn('Huashu', tools({'title':'Test'}))
        motion = tools({'scenes':[{'transition_in':{'type':'fade'}}]})
        self.assertIn('Shotcraft', motion)
        self.assertIn('Remotion', motion)
        self.assertNotIn('PixelFX', motion)
        self.assertIn('PixelFX',tools({'scenes':[{'broll':{'source':'assets/generated/pixelfx_pop.png'}}]}))

    def test_sample_is_fixed(self):
        for args in (['--check','--text','custom'], ['--asset','../unsafe','--text','test'],
                     ['--check','--asset','test']):
            result = subprocess.run([ROOT/'vengeance','integration','earshot',*args], capture_output=True)
            self.assertEqual(result.returncode,2)
