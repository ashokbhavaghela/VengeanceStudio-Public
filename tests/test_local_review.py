import contextlib
import io
import unittest
from unittest.mock import patch

from scripts import brief, local_review as review
from studio import json_sha256


class LocalReviewTests(unittest.TestCase):
    def test_frames(self):
        pts = [0, .03, .076]
        self.assertEqual(review.frame_at(pts, .12, .075), [1, .03, .076])
        self.assertEqual(review.frame_at(pts, .12, .076), [2, .076, .12])
        for t in (-1, .12, float('nan')):
            with self.assertRaises(ValueError):
                review.frame_at(pts, .12, t)

    def test_bad_clock(self):
        with patch.object(review.story, 'load', return_value=dict(digest='x', seconds=[0, 1, 1])):
            with self.assertRaises(ValueError):
                review.frame_times(None, dict(digest='x'))

    def test_cache(self):
        fp = dict(digest='x')
        data = dict(source=fp, params={'language': 'gu'})
        data['cache_signature'] = json_sha256(data)
        with patch.object(review.story, 'load', return_value=data):
            self.assertIs(review.cached(None, 'speech.json', fp), data)
            with self.assertRaises(ValueError):
                review.cached(None, 'speech.json', dict(digest='y'))
            data['params']['language'] = 'hi'
            with self.assertRaises(ValueError):
                review.cached(None, 'speech.json', fp)

    def test_paging(self):
        inputs = {str(i): dict(fingerprint={}) for i in range(14)}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            review.show(inputs)
        self.assertEqual(out.getvalue().count('image'), 12)
        self.assertIn('--start 12', out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            review.show(inputs, start=12)
        self.assertEqual(out.getvalue().count('image'), 2)

    def test_issues(self):
        speech = dict(segments=[dict(uncertain=False), dict(text='કેમ', uncertain=True)],
                      filtered_hallucinations=[dict(reason='noise')])
        result = list(brief.issues(speech))
        self.assertEqual(result[0]['text'], 'કેમ')
        self.assertEqual(result[1]['reason'], 'noise')
        self.assertEqual(brief.page(result, limit=1, prepared=True)['next'], 1)

    def test_diff(self):
        old = {'a/b': [1, 2], 'same': 5, 'removed': None}
        new = {'a/b': [True, 2, 3], 'same': 5}
        self.assertEqual(list(brief.changes(old, new)), [
            dict(path='/a~1b/0', before=1, after=True),
            dict(path='/a~1b/2', added=3), dict(path='/removed', removed=None)])

    def test_report_scope(self):
        with self.assertRaises(ValueError):
            brief.read_report(review.Path('style_library/EDITING_SKILLS.json'))
