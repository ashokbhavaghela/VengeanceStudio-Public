"""Destructive cases are confined to this test's temporary directory."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import cleanup
from studio import heavy_lock


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.enterContext(contextlib.chdir(self.tmp.name))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(cleanup, 'probe', return_value={
            'format': {'duration': 1}, 'streams': [{'codec_type': 'video'}, {'codec_type':'audio'}]}))
        for d in ('jobs', 'media', 'previews', 'exports', 'assets/generated'):
            Path(d).mkdir(parents=True)
        self.raw = Path('media/clip.mp4')
        self.raw.write_bytes(b'original')
        self.cache = Path('assets/generated/quote_v1_abc123456789.png')
        self.preview, self.final = self.make('clip')

    def make(self, job):
        Path(f'jobs/{job}.json').write_text('{}')
        preview = Path(f'previews/{job}-preview.mp4')
        final = Path(f'exports/{job}-final1080.mp4')
        cleanup.begin(job)
        preview.write_bytes(b'preview')
        if not self.cache.exists():
            self.cache.write_bytes(b'graphics')
        cleanup.finish(job, 0, 'preview', preview, [self.cache])
        cleanup.begin(job)
        final.write_bytes(b'final')
        cleanup.finish(job, 0, 'final1080', final)
        return preview, final

    def test_changed_preview_and_job_input(self):
        self.preview.write_bytes(b'manually edited')
        Path('jobs/other.json').write_text(json.dumps({'source':str(self.cache)}))
        self.assertEqual(cleanup.clean(), [])
        self.assertTrue(self.preview.exists() and self.cache.exists())

    def test_changed_export(self):
        self.final.write_bytes(b'damaged')
        with self.assertRaises(ValueError):
            cleanup.clean()
        self.assertTrue(self.preview.exists())

    def test_missing_export(self):
        self.final.rename('exports/moved.mp4')
        with self.assertRaises(ValueError):
            cleanup.clean()
        self.assertTrue(self.preview.exists())

    def test_incomplete_render(self):
        cleanup.begin('clip')
        with self.assertRaises(ValueError):
            cleanup.clean()
        self.assertTrue(self.preview.exists())

    def test_links_and_bad_index(self):
        self.preview.rename('previews/edited.mp4')
        self.preview.symlink_to('../media/clip.mp4')
        os.link(self.cache,'media/keep.png')
        state = cleanup.load()
        for p in [self.raw,self.final,Path('jobs/clip.json')]:
            state['jobs']['clip']['files'][str(p)] = cleanup.identity(p)
        cleanup.save(state)
        self.assertEqual(cleanup.clean(), [])
        self.assertTrue(self.preview.is_symlink() and self.cache.exists())
        self.assertEqual(self.raw.read_bytes(), b'original')
        with self.assertRaises(ValueError):
            cleanup.clean('../clip')

    def test_shared_and_last(self):
        other, final = self.make('two')
        self.assertEqual(cleanup.clean(dry_run=True), [str(other)])
        self.assertTrue(other.exists())
        self.assertEqual(cleanup.clean(), [str(other)])
        self.assertTrue(final.exists() and self.cache.exists() and self.preview.exists())
        self.assertEqual(cleanup.clean(), [])
        self.assertCountEqual(cleanup.clean('clip'), [str(self.cache),str(self.preview)])
        self.assertTrue(self.final.exists() and self.raw.exists())

    def test_exclusive(self):
        with heavy_lock(), self.assertRaises(OSError), heavy_lock():
            cleanup.clean()
        self.assertTrue(self.preview.exists())

    def test_offer_is_read_only_and_matches_dry_run(self):
        before = cleanup.INDEX.read_bytes()
        with contextlib.redirect_stdout(io.StringIO()) as buf, patch.object(cleanup, 'clean', side_effect=AssertionError):
            cleanup.offer('clip')
        report = buf.getvalue()
        self.assertIn('CLEAN clip', report)
        self.assertIn('2 (15 બાઇટ)', report)
        self.assertIn(str(self.final), report)
        for name in cleanup.clean('clip', dry_run=True):
            self.assertIn(name, report)
            self.assertTrue(Path(name).exists())
        self.assertEqual(before, cleanup.INDEX.read_bytes())

    def test_offer_only_on_verified_final(self):
        with patch.object(cleanup, 'offer') as offer:
            cleanup.finish('clip', 0, 'preview', self.preview)
            offer.assert_not_called()
            cleanup.finish('clip', 0, 'final1080', self.final)
            offer.assert_called_once_with('clip')

    def test_no_offer_when_invalid_or_empty(self):
        for path in (self.preview, self.cache, self.final):
            path.write_bytes(b'changed')
            if path == self.preview:
                continue
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                cleanup.offer('clip')
            self.assertNotIn('CLEAN clip', buf.getvalue())
            self.assertTrue(self.preview.exists() and self.cache.exists())
