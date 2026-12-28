"""Exercise thermal transitions without heating the host or opening a render."""
import signal
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

import studio
from scripts import thermal, story_prompt


class AutomaticCooling(unittest.TestCase):
    def setUp(self):
        self.guard = thermal.CoolingGuard()
        self.enterContext(patch.object(thermal, 'guard', self.guard))
        self.sleep = self.enterContext(patch('studio.time.sleep'))
        self.read = self.enterContext(patch('studio._read_cpu_temp'))

    def test_prompt_starts_once_after_98(self):
        self.read.side_effect = [98, 79, 68, 70, 67, 67, 68]
        job = Mock(return_value='complete')
        self.assertEqual(story_prompt.with_cooling(job), 'complete')
        job.assert_called_once()
        self.assertEqual(self.sleep.call_count, 6)

    def test_real_child_resumes_same_pid(self):
        self.read.side_effect = [60, 98, 90, 69, 67, 67, 66] + [60]*30
        command = [sys.executable, '-c',
                   'import os,time; print(os.getpid(),flush=True); time.sleep(.27); print(os.getpid())']
        with patch('studio.subprocess.Popen', wraps=subprocess.Popen) as launch:
            result = studio.run_monitored(command, capture_output=True, text=True, check=True)
        first, last = result.stdout.splitlines()
        self.assertEqual(first, last)
        launch.assert_called_once()
        self.assertTrue(self.guard.peaks)

    def test_escalation_while_paused(self):
        child = MagicMock()
        child.poll.return_value = None
        child.communicate.side_effect = [subprocess.TimeoutExpired('test', .1), ('finished', '')]
        self.read.side_effect = [55, 79, 98, 66, 66, 66]
        with patch('studio.subprocess.Popen') as launch:
            launch.return_value.__enter__.return_value = child
            studio.run_monitored(['test'])
        self.assertEqual([c.args[0] for c in child.send_signal.call_args_list],
                         [signal.SIGSTOP, signal.SIGCONT])
        self.assertEqual(self.sleep.call_count, 4)
        child.kill.assert_not_called()

    def test_abort_while_paused(self):
        for value in (100, None, 0):
            child = MagicMock()
            child.poll.return_value = None
            child.communicate.side_effect = subprocess.TimeoutExpired('test', .1)
            self.read.side_effect = [55, 98, value]
            with patch('studio.subprocess.Popen') as launch:
                launch.return_value.__enter__.return_value = child
                with self.assertRaises(thermal.ThermalStop):
                    studio.run_monitored(['test'])
            child.send_signal.assert_called_once_with(signal.SIGSTOP)
            child.kill.assert_called_once()

    def test_repeat_spikes_stop(self):
        self.read.return_value = 65
        for _ in range(2):
            self.guard.cool(98, self.read, studio.check_open, 'test')
        self.assertGreater(self.guard.rest(60), 0)
        with self.assertRaises(thermal.ThermalStop):
            self.guard.cool(98, self.read, studio.check_open, 'test')

    def test_recheck_resources_after_hot_start(self):
        self.read.return_value = 65
        health = dict(mem_avail_gib=5, disk_free_gib=20, cpu_temp_c=98, swap_free_gib=1)
        with patch('studio.system_health', side_effect=[health,dict(health, cpu_temp_c=65)]):
            self.assertEqual(studio.check_thermal_ram()[1], 1)
        with patch('studio.system_health', side_effect=[health,dict(health, mem_avail_gib=0)]):
            with self.assertRaisesRegex(ValueError, 'Low resources'):
                studio.check_thermal_ram()

    def test_whisper_paced_before_heat_spike(self):
        child = MagicMock()
        child.poll.return_value = None
        child.communicate.side_effect = [subprocess.TimeoutExpired('test', .1), ('finished', '')]
        self.read.return_value = 56
        with patch('studio.subprocess.Popen') as launch:
            launch.return_value.__enter__.return_value = child
            studio.run_monitored(['whisper-cli'])
        self.sleep.assert_called_once_with(.1)
        self.assertEqual([c.args[0] for c in child.send_signal.call_args_list],
                         [signal.SIGSTOP, signal.SIGCONT])

    def test_cancel_during_cooldown_does_not_resume(self):
        child = MagicMock()
        child.poll.return_value = None
        child.communicate.side_effect = subprocess.TimeoutExpired('test', .1)
        self.read.side_effect = [60,98]
        with patch('studio.subprocess.Popen') as launch, patch(
                'studio.check_open', side_effect=[None,None,ValueError('closed')]):
            launch.return_value.__enter__.return_value = child
            with self.assertRaisesRegex(ValueError, 'closed'):
                studio.run_monitored(['test'])
        child.send_signal.assert_called_once_with(signal.SIGSTOP)
        child.kill.assert_called_once()
