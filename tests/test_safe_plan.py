from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import safe_plan as safe


class SafePlanTests(unittest.TestCase):
    def test_no_extra_commands(self):
        for args in ([], ['codex','--help'], ['final720'], ['preview'], ['check','job']):
            with self.assertRaises(ValueError):
                safe.main(args)

    def test_planner_is_fixed_and_has_no_host_writes(self):
        with patch.object(safe.subprocess, 'run') as run:
            safe.main(['skills', '--need', 'base'])
        argv = run.call_args.args[0]
        self.assertEqual(argv[0], '/usr/bin/bwrap')
        self.assertEqual(argv[-3:], ['scripts/skill_plan.py','--need','base'])
        self.assertNotIn('--bind', argv)
        for arg in ('--unshare-all','--disable-userns','--clearenv','--new-session'):
            self.assertIn(arg,argv)
        for name in safe.HIDDEN:
            self.assertNotIn(str(safe.ROOT/name), argv)
        self.assertTrue(run.call_args.kwargs['check'])

    def test_no_unrestricted_retry(self):
        with patch.object(safe.subprocess,'run',side_effect=subprocess.CalledProcessError(1, 'test')) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                safe.main(['skills'])
            run.assert_called_once()

    def test_refuse_linked_mount(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/'AGENTS.md').symlink_to(root)
            with self.assertRaises(ValueError):
                safe.sandbox(root, [])

    def test_failed_policy_prevents_start(self):
        with patch.object(safe,'codex_check',side_effect=OSError), patch.object(safe.os,'execve') as start:
            with self.assertRaises(OSError):
                safe.main(['codex'])
            start.assert_not_called()
