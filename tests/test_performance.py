from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from scripts.performance import source_probe, timed, tracked


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / 'sample'
        self.path.write_bytes(b'a')
        self.log = self.enterContext(redirect_stderr(StringIO()))

    def test_independent_results_and_runs(self):
        probe = Mock(side_effect=lambda p: {'streams':[1]})

        @tracked('sample')
        def read():
            source_probe(self.path, probe)['streams'].clear()
            self.assertEqual(source_probe(self.path, probe)['streams'], [1])

        read()
        read()
        self.assertEqual(probe.call_count, 2)
        self.assertEqual(self.log.getvalue().count('ફરી ઉપયોગ 1'), 2)
        self.assertNotIn(str(self.path), self.log.getvalue())

    def test_change_replace_and_delete(self):
        @tracked('sample')
        def read():
            self.assertEqual(source_probe(self.path, Path.read_bytes), b'a')
            self.path.write_bytes(b'longer')
            self.assertEqual(source_probe(self.path, Path.read_bytes), b'longer')
            other = self.path.with_name('other')
            other.write_bytes(b'change')
            other.replace(self.path)
            self.assertEqual(source_probe(self.path, Path.read_bytes), b'change')
            self.path.unlink()
            with self.assertRaises(FileNotFoundError):
                source_probe(self.path, Path.read_bytes)
        read()

    def test_failure_and_mid_read_change(self):
        def changing(path):
            path.write_bytes(b'new data')
            return b'old'

        @tracked('sample')
        def read():
            with self.assertRaises(ValueError):
                source_probe(self.path, Mock(side_effect=ValueError))
            source_probe(self.path, changing)
            self.assertEqual(source_probe(self.path, Path.read_bytes), b'new data')
            raise RuntimeError('stop')

        with self.assertRaisesRegex(RuntimeError, 'stop'):
            read()
        self.assertEqual(source_probe(self.path, lambda p: 7), 7)

    def test_timing(self):
        @timed('રેન્ડર')
        def stage(args):
            return args[-1]

        @tracked('sample')
        def run():
            stage(['ffmpeg','output'])
            return stage(['ffmpeg','-f','null','-'])

        self.assertEqual(run(), '-')
        for key in ('રેન્ડર', 'ડિકોડ તપાસ', 'કુલ'):
            self.assertIn(key, self.log.getvalue())


class PreviewPerformance(unittest.TestCase):
    def test_layouts(self):
        from scripts.performance import preview_size, x264_settings
        from studio import LAYOUT_DIMS
        for w,h in LAYOUT_DIMS.values():
            for graphics in [False, True]:
                x,y = preview_size(w,h,graphics=graphics)
                self.assertEqual(x*h, y*w)
                self.assertEqual((x%2,y%2),(0,0))
                self.assertLess(x*y,w*h/9)
        self.assertEqual(preview_size(1080,1920),(216,384))
        for crf in [18,19]:
            self.assertEqual(x264_settings(False,crf),['-preset','veryfast','-crf',str(crf)])
            self.assertIn('ultrafast',x264_settings(True,crf))

    def test_packet_order_and_fallback(self):
        from scripts.story_prompt import packet_times
        report = ('packet|pts_time=0.0|flags=K__\npacket|pts_time=0.1|flags=___\n'
                  'packet|pts_time=0.04|flags=___\n'
                  'stream|codec_name=h264|field_order=progressive|nb_frames=3')
        self.assertEqual(packet_times(report), [0, .04, .1])
        for old,new in [('nb_frames=3','nb_frames=2'),('0.1','0.04'),('___','_D_'),
                        ('0.04','N/A'),('progressive','tt'),('h264','vp9')]:
            self.assertIsNone(packet_times(report.replace(old,new)))
