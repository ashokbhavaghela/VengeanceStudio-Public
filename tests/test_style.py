import argparse
import contextlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import style


class ReferenceStyle(unittest.TestCase):
    def test_audio_and_boundaries(self):
        result = subprocess.run([
            'ffmpeg', '-nostdin', '-hide_banner', '-nostats', '-filter_threads', '1',
            '-f', 'lavfi', '-i', 'color=black:s=64x64:r=15:d=1[b];'
            'color=white:s=64x64:r=15:d=1[w];[b][w]concat=n=2:v=1:a=0',
            '-f', 'lavfi', '-i', 'anullsrc=d=2', '-vf', style.FILTER,
            '-af', 'silencedetect=n=-42dB:d=0.3,ebur128=framelog=verbose',
            '-f', 'null', '-'], capture_output=True, text=True, check=True)
        stats = style.parse_log(result.stderr, 2)
        self.assertEqual(stats['cuts'], [1])
        self.assertEqual(stats['black_s'], [[0, 1]])
        self.assertEqual(stats['silence_s'], [(0, 2)])
        self.assertIsNotNone(stats['integrated_lufs'])
        self.assertEqual(stats['median_luma'], 125.5)

    def test_timing(self):
        self.assertEqual(style.timing(dict(duration=5, cuts=[]), 30), [])
        ref = dict(duration=10, cuts=[1, 2, 6])
        self.assertEqual(style.timing(ref, 10), [1, 2, 6])
        for seconds in [3, 25, 3600]:
            cuts = style.timing(ref, seconds)
            self.assertEqual(cuts, sorted(set(cuts)))
            self.assertTrue(all(0 < t < seconds for t in cuts))

    def test_local_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            Path('media').mkdir()
            # Small raw test pattern with a known change. No user footage.
            src = Path('media/input.avi')
            subprocess.check_call([
                'ffmpeg', '-v', 'error', '-threads', '1', '-filter_threads', '1',
                '-f', 'lavfi', '-i', 'color=black:s=32x64:r=15:d=1[b];'
                'color=white:s=32x64:r=15:d=1[w];[b][w]concat=n=2:v=1:a=0',
                '-c:v', 'rawvideo', '-threads', '1', '-f', 'avi', str(src)])
            data = src.read_bytes()
            Path('out').mkdir()
            group = style.folder(style.LIB, 'fast')
            with patch.object(style, 'check_thermal_ram', return_value=({}, 1)):
                self.assertEqual(style.learn(group, src), 'saved')
            with patch.object(style, 'measure', side_effect=AssertionError):
                self.assertEqual(style.learn(group, src), 'cached')
            row, = style.profiles(group)
            self.assertFalse(row['audio'])
            self.assertEqual(row['cuts'], [1])
            self.assertEqual(row['duration'], 2)
            self.assertTrue(list(group.glob('*.timing.md')))
            (group/'STYLE.md').write_text('test')
            args = argparse.Namespace(job='new_v01', file=src.name, layout=None,
                                      seconds=2, style=None)
            alt = style.folder(style.LIB, 'interview')
            style.save(alt/('a'*64+'.json'), dict(row, layout='wide', cuts=[], median_shot_s=2))
            style.plan(args)
            doc = json.loads(Path('analysis/new_v01/style_plan.json').read_text())
            self.assertEqual(doc['suggested_output_cuts_s'], [1])
            self.assertEqual(doc['notes'], ['style_library/fast/STYLE.md'])
            self.assertEqual(doc['layout'], 'vertical')
            with self.assertRaises(ValueError):
                style.plan(args)
            args.job = 'new_v02'
            args.style = 'interview'
            style.plan(args)
            override = json.loads(Path('analysis/new_v02/style_plan.json').read_text())
            self.assertEqual(override['suggested_output_cuts_s'], [])
            self.assertEqual(src.read_bytes(), data)

    def test_bad_paths(self):
        for name in ['..', '../file', '/tmp', 'a/b', '']:
            with self.assertRaises(ValueError):
                style.folder(style.LIB, name)
