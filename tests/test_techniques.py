import contextlib
import tempfile
import unittest
from pathlib import Path
from scripts import techniques as t


class TechniqueTests(unittest.TestCase):
    def test_patterns(self):
        def row(name, cuts):
            return dict(source=dict(digest=name), cuts=cuts, duration=6)
        rows = [row('a', []), row('b', [4, 5]), row('c', [1, 2, 3, 4, 5])]
        expected = dict(continuous_action=1, hold_then_cut=1, quick_exchange=1)
        self.assertEqual(t.patterns(rows * 2), expected)
        with tempfile.TemporaryDirectory() as directory, contextlib.chdir(directory):
            t.BOOK.parent.mkdir()
            t.BOOK.write_text('{}')
            self.assertEqual(t.update_index(rows * 2), expected)
            self.assertEqual(t.update_index(rows), expected)
            self.assertEqual(t.reviewed(), {})
            t.BOOK.write_text('{"test":{}}')
            with self.assertRaises(ValueError):
                t.reviewed()

    def test_book(self):
        cards = t.reviewed()
        self.assertTrue(cards)
        for card in cards.values():
            for note in card['evidence']:
                self.assertTrue((t.BOOK.parent / note).is_file())


class MomentTests(unittest.TestCase):
    clips = {Path('media/take.mp4'): dict(duration=8)}

    def test_source_only_and_overrides(self):
        matches = t.match_moments([
            ('take.mp4', 0, 2, 'expression_change,detail_visible,no_zoom'),
            ('take.mp4', 2, 4, 'exchange,response'),
            ('take.mp4', 4, 6, 'impact,sound_space,speech_overlap'),
            ('take.mp4', 6, 8, 'expression_change,detail_visible')
        ], self.clips)
        self.assertEqual([(m['start'], m['skill']) for m in matches],
                         [(2, 'quick_exchange'), (6, 'reaction_detail')])
        self.assertIn('6–8s', t.instruction(matches[-1]))

    def test_insufficient_and_invalid(self):
        self.assertEqual(t.match_moments([('take.mp4', 0, 3, 'exchange')], self.clips), [])
        for name, end in [('take.mp4', 9), ('other.mp4', 3), ('../take.mp4', 3)]:
            with self.assertRaises(ValueError):
                t.match_moments([(name, 0, end, 'exchange,response')], self.clips)

    def test_comic_glance_and_contact_are_separate(self):
        glance = 'comic_context,reaction_pause,sound_space,expression_change,detail_visible'
        contact = 'comic_context,impact,follow_through,clear_view,sound_space'
        matches = t.match_moments([
            ('take.mp4', 0, 2, glance),
            ('take.mp4', 2, 4, contact + ',expression_change,detail_visible'),
            ('take.mp4', 4, 6, contact + ',no_sfx'),
            ('take.mp4', 6, 8, contact + ',no_zoom'),
        ], self.clips)
        self.assertEqual({(m['start'],m['skill']) for m in matches}, {
            (0,'reaction_detail'), (0,'comic_pause_accent'),
            (2,'impact_zoom_release'), (2,'sound_accent'),
            (4,'impact_zoom_release'), (6,'sound_accent')})

    def test_duplicate_interval_respects_exclusions(self):
        row = ('take.mp4', 0, 2, 'impact,sound_space,exchange,response')
        result = t.match_moments([row, row, ('take.mp4',0,2,' silence_required')], self.clips)
        self.assertEqual([m['skill'] for m in result], ['quick_exchange'])

    def test_serious_and_uninterrupted(self):
        rows = [('take.mp4',0,3,'serious,comic_context,reaction_pause,sound_space,reveal,reaction_insert_available'),
                ('take.mp4',3,8,'continuous_required,continuous_motion,clear_view,setup,reveal')]
        self.assertEqual([m['skill'] for m in t.match_moments(rows,self.clips)], ['continuous_action'])
