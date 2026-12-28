import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw
from scripts import cleanup, social_pack as social
from scripts.motion_engine import _resolve_asset


class SocialDelivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(contextlib.chdir(tmp.name))
        for name in ('media','jobs','analysis/clip','out'):
            Path(name).mkdir(parents=True)
        self.source = Path('media/raw.mp4')
        self.source.touch()
        self.dest = Path('out/clip-final1080.mp4')
        self.folder = Path('out/clip-final1080_Social_Pack')
        self.cfg = dict(shots=[dict(file='raw.mp4', start=4, end=10)])
        self.flow = SimpleNamespace(unchanged=lambda: None, preview=False, mode='final1080', job=Path('jobs/clip.json'),
                                    plan=dict(edit=self.cfg), paths=[self.source])

    def test_pack(self):
        def still(path, sec, size):
            self.assertEqual(path, self.source)
            self.assertTrue(4 <= sec < 10)
            image = Image.new('RGB',(160,90),'black')
            x = int((sec-4)*20)
            ImageDraw.Draw(image).rectangle((x,10,x+30,70),fill='white')
            return image
        moments = [dict(file='raw.mp4',second=t,role=role,reason='ચહેરો')
                   for t,role in zip([8,4,5,6,7],social.ROLES)]
        brief = dict(moments=moments, topic='પતંગની સ્પર્ધા', hook='પેચ કોણ જીત્યું?',
                     story='Two friends fly kites',script='A: Look up!', tags=['પતંગ'])
        Path('analysis/clip/social.json').write_text(json.dumps(brief))
        with patch.object(social,'sample',still):
            social.after_export(self.flow,self.dest)
        self.assertEqual({p.name for p in self.folder.iterdir()}, {'Best_Frames','MASTER_PROMPT.txt'})
        names = sorted(p.name for p in (self.folder/'Best_Frames').iterdir())
        self.assertEqual(names, ['01_BEST_PICK.png','02_Expression.png','03_Twist.png',
                                 '04_Reaction.png','05_Curiosity.png'])
        prompt = (self.folder/'MASTER_PROMPT.txt').read_text()
        payload = json.loads(prompt.split('VIDEO BRIEF (JSON)\n')[1])
        self.assertEqual(payload['frames'][0]['source_time'],'8.000s')
        self.assertEqual(payload['brief']['script'],brief['script'])
        self.assertNotIn('raw.mp4',prompt)
        self.assertEqual([frame['image'] for frame in payload['frames']], names)
        for word in ('16:9','9:16','YouTube','Instagram', brief['story'],brief['topic'],*names):
            self.assertIn(word,prompt)
        for path in self.folder.rglob('*'):
            self.assertFalse(cleanup.allowed(str(path),'clip'))

    def test_preview_existing_and_failure(self):
        self.flow.preview = True
        social.after_export(self.flow,self.dest)
        self.assertFalse(self.folder.exists())
        self.flow.preview = False
        self.folder.mkdir()
        with self.assertRaisesRegex(ValueError, 'અધૂરો'):
            social.after_export(self.flow,self.dest)
        self.assertFalse(list(self.folder.iterdir()))

    def test_srt_no_usable_frame(self):
        self.cfg['captions'] = True
        Path('jobs/clip.srt').write_text('1\n00:00:00,000 --> 00:00:01,000\nचाय कैसे बनाएँ?\n')
        with patch.object(social,'sample',side_effect=OSError()), self.assertRaisesRegex(ValueError, 'અધૂરો'):
            social.after_export(self.flow,self.dest)
        self.assertIn('चाय कैसे बनाएँ?',(self.folder/'MASTER_PROMPT.txt').read_text())
        self.assertIn('No usable reviewed',(self.folder/'MASTER_PROMPT.txt').read_text())

    def test_motion_and_longform(self):
        self.assertEqual(list(social.ranges(dict(segments=self.cfg['shots']))),
                         [(self.source,4,10)])
        self.assertEqual(list(social.ranges(dict(scenes=[dict(source='raw.mp4',start=2,
                                                               duration=3,speed=2)]))),
                         [(self.source,2,8)])

    def test_missing_context_is_explicit(self):
        social.build('clip','final1080',self.dest,dict(scenes=[]),[])
        self.assertIn('Full story not supplied',(self.folder/'MASTER_PROMPT.txt').read_text())

    def test_real_still_decoder(self):
        path = Path('media/test.png')
        Image.new('RGB',(400,200),'blue').save(path)
        self.assertEqual(social.sample(path,0,320).size,(320,160))

        self.assertEqual(social.sample(path,0,None).size,(400,200))

    def test_only_reviewed_distinct_moments(self):
        image = Image.new('RGB',(160,90),'black')
        ImageDraw.Draw(image).rectangle((30,10,80,70),fill='white')
        moments = [dict(file='raw.mp4',second=t,reason='face') for t in (3,4,5,7,10)]
        moments[1]['usable'] = False
        Path('analysis/clip/social.json').write_text(json.dumps(dict(moments=moments, story='test', script='silent')))
        with patch.object(social,'sample',return_value=image) as read:
            social.after_export(self.flow,self.dest)
        self.assertEqual([c.args[1:] for c in read.call_args_list],[(5,320),(5,None),(7,320)])
        self.assertEqual(len(list(self.folder.glob('Best_Frames/*'))),1)

    def test_output_metadata_and_no_random_filler(self):
        self.dest.touch()
        info = dict(streams=[dict(codec_type='video',width=1080,height=1920,
                                   avg_frame_rate='30/1',duration='15.933')])
        with patch('studio.probe',return_value=info), patch.object(social,'sample') as read:
            with self.assertRaisesRegex(ValueError, 'અધૂરો'):
                social.after_export(self.flow,self.dest)
        read.assert_not_called()
        self.assertIn('15.933',(self.folder/'MASTER_PROMPT.txt').read_text())

    def test_compact_publishing_kit(self):
        extras = dict(caption_angles='એક ઈંટ', music_direction='મૌન', search_intent='ગુજરાતી કોમેડી')
        Path('analysis/clip/social.json').write_text(json.dumps(dict(
            **extras, tags=[' comedy ', 'comedy', '', None])))
        social.build('clip','final1080',self.dest,self.cfg,[self.source])
        prompt = (self.folder/'MASTER_PROMPT.txt').read_text()
        instructions, raw = prompt.split('VIDEO BRIEF (JSON)\n')
        for phrase in ('exactly 4 distinct titles', '★ Best', '3 alternatives',
                       'YouTube description — 1', 'Instagram caption — 1', '35–50 unique',
                       '15–25 relevant', 'Pinned comment — 1', 'Music — 1',
                       'Use every listed PNG'):
            self.assertIn(phrase, instructions)
        for obsolete in ('Facebook', 'Snapchat', 'WhatsApp', 'Moj', 'Josh', 'ShareChat',
                         '12 distinct captions', 'six standalone', 'exactly ONE video title'):
            self.assertNotIn(obsolete, instructions)
        brief = json.loads(raw)['brief']
        self.assertEqual(brief['tags'], ['comedy'])
        for key, value in extras.items():
            self.assertEqual(brief[key],value)

    def test_two_chat_thumbnail_prompts(self):
        instructions = social.INSTRUCTIONS
        for phrase in ('exactly 4 standalone English', 'Never generate images',
                       'separate copyable code block', 'without the earlier chat or JSON',
                       'Generate one finished thumbnail now from the attached images.',
                       'Name each exact filename', '01_BEST_PICK.png'):
            self.assertIn(phrase, instructions)
        self.assertEqual(instructions.count('YouTube 16:9 (1280×720)'), 2)
        self.assertEqual(instructions.count('Reels/Shorts 9:16 (1080×1920)'), 2)
        self.assertNotIn('return two separate finished images', instructions)
