import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch, call

from scripts import thermal


class WhisperRotationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(thermal, 'guard', thermal.CoolingGuard()))

    def test_physical_cores_with_restricted_affinity(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for cpu in range(8):
                t = root / f'cpu{cpu}' / 'topology'
                t.mkdir(parents=True)
                (t/'physical_package_id').write_text('0')
                (t/'core_id').write_text(str(cpu % 4))
            self.assertEqual(thermal.physical_cpus(range(8), root), (0,1,2,3))
            self.assertEqual(thermal.physical_cpus([1,4,5,6], root), (1,4,6))

    def test_rotate_only_child_threads(self):
        child = Mock(pid=501)
        child.poll.return_value = None
        with patch.object(thermal.os,'sched_getaffinity',return_value={0,1}), \
             patch.object(thermal,'physical_cpus', return_value=(0,1)), \
             patch.object(thermal.time,'monotonic',side_effect=[0,0,.2,1,2,3]), \
             patch.object(Path,'iterdir',return_value=[Path('501'), Path('502')]), \
             patch.object(thermal.os,'sched_setaffinity') as pin:
            rotation = thermal.CoreRotation(child, 1, 'whisper-cli')
            for _ in range(3):
                rotation.rotate()
            child.poll.return_value = 0
            rotation.rotate()
            self.assertEqual(pin.call_args_list,
                             [call(tid,{cpu}) for cpu in (0,1,0) for tid in (501,502)])

    def test_unavailable_affinity_uses_scheduler(self):
        with patch.object(thermal.os,'sched_getaffinity',side_effect=PermissionError):
            rotation = thermal.CoreRotation(Mock(pid=1), 1, 'whisper-cli')
            self.assertFalse(rotation.cpus)
            self.assertEqual(rotation.turn,0)

    def test_spaced_repeated_characters(self):
        from scripts.transcribe import repeated_tokens
        self.assertTrue(repeated_tokens('ḍ ' * 21))
        self.assertTrue(repeated_tokens('ḍ' * 21))
        self.assertFalse(repeated_tokens('पीले पीले दिखते हैं'))

    def test_workflow_coverage(self):
        cases = [
            (['ffmpeg','-threads','1','-i','a','-threads','2'], 2),
            (['ffmpeg','-threads','1','-i','a','-f','image2pipe'], 1),
            (['ffmpeg','-threads','2','-i','a','-f','null','-'], 2),
            (['ffprobe','-show_packets'], 1),
            (['whisper-cli','-t','1'], 1),
            (['whisper-cli','-t','4'], 2),
            (['/bin/python3','scripts/rhythm.py','beats'], 1),
            (['python3','scripts/cleanup.py'], 0),
            (['zenity','--question'], 0),
            (['git','status'], 0),
        ]
        for args, count in cases:
            with self.subTest(args=args):
                self.assertEqual(thermal.worker_width(args), count)

    def test_pairs_and_heat_reduction(self):
        child = Mock(pid=502)
        child.poll.return_value = None
        with patch.object(thermal.os, 'sched_getaffinity', return_value=set(range(8))), \
             patch.object(thermal, 'physical_cpus', return_value=(0,1,2,3)), \
             patch.object(Path, 'iterdir', return_value=[Path('502')]), \
             patch.object(thermal.time, 'monotonic', side_effect=[0,0,1,1.1,1.2,2.3]), \
             patch.object(thermal.os, 'sched_setaffinity') as pin:
            worker = thermal.CoreRotation(child, 2, 'ffmpeg')
            worker.rotate()
            worker.rotate(warm=True)
            thermal.guard.paced_until = 2
            worker.rotate()
            worker.rotate()
            self.assertEqual(pin.call_args_list,
                             [call(502,{0,1}), call(502,{2,3}), call(502,{0}), call(502,{1,2})])

    def test_short_workers_share_cursor_and_restore_on_error(self):
        with patch.object(thermal.os, 'sched_getaffinity', return_value={2,3,6,7}), \
             patch.object(thermal, 'physical_cpus', return_value=(2,3)), \
             patch.object(thermal.os, 'sched_setaffinity') as pin:
            with thermal.rotating_worker('captions'):
                pass
            with self.assertRaisesRegex(ValueError, 'cancel'):
                with thermal.rotating_worker('counter'):
                    raise ValueError('cancel')
            self.assertEqual(pin.call_args_list,
                             [call(0,{2}), call(0,{2,3,6,7}), call(0,{3}), call(0,{2,3,6,7})])

    def test_rotate_during_cool_running_without_pausing(self):
        import studio
        import subprocess
        child = Mock(pid=123)
        child.poll.return_value = None
        child.communicate.side_effect = [subprocess.TimeoutExpired('ffmpeg',.1), ('ok','')]
        with patch('studio._read_cpu_temp', return_value=60), \
             patch('studio.subprocess.Popen') as start, patch.object(thermal, 'CoreRotation') as rot:
            start.return_value.__enter__.return_value = child
            studio.run_monitored(['ffmpeg','-threads','2'])
            rot.assert_called_once_with(child,2,'ffmpeg')
            rot.return_value.rotate.assert_called_once_with()
            child.send_signal.assert_not_called()

    def test_rhythm_cooling_stops_only_owned_group(self):
        import studio
        import subprocess
        import signal
        child = Mock(pid=123)
        child.poll.return_value = None
        child.communicate.side_effect = [subprocess.TimeoutExpired('rhythm',.1), ('ok','')]
        with patch('studio._read_cpu_temp', side_effect=[65,78,65,65]), \
             patch('studio.subprocess.Popen') as start, patch.object(thermal, 'CoreRotation'), \
             patch('studio.time.sleep'), patch('studio.os.killpg') as send:
            start.return_value.__enter__.return_value = child
            studio.run_monitored(['python3','scripts/rhythm.py','beats'])
            self.assertEqual(start.call_args.kwargs['process_group'],0)
            self.assertEqual(send.call_args_list,[call(123,signal.SIGSTOP),call(123,signal.SIGCONT)])
