import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts import fasdl


class Batch(unittest.TestCase):
    def test_batch_and_review(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(fasdl, 'ROOT', Path(tmp)):
            def download(cmd, cwd, check):
                (Path(cwd) / 'clip.mp4').write_bytes(b'test')

            links = ['https://youtu.be/example','https://youtube.com.invalid/a',
                     'https://instagram.com/reel/example','https://x.com/user/status/123']
            with patch.object(sys, 'argv', ['fasdl', *links, links[0]]), \
                    patch.object(subprocess, 'run', side_effect=download), \
                    patch.object(subprocess, 'check_output', return_value=b'720'):
                self.assertEqual(fasdl.main(), 1)
            groups = list((Path(tmp)/'references').iterdir())
            self.assertEqual(len(groups), 3)
            group = groups[0]
            clip = group/'clip.mp4'
            fp = fasdl.file_fingerprint(clip)
            lib = Path(tmp)/'style_library'/group.name
            lib.mkdir(parents=True)
            digest = fp['digest']
            (lib/(digest+'.json')).write_text(json.dumps({'source':fp}))
            (lib/'STYLE.md').write_text(digest)
            (lib/(digest+'.timing.md')).write_text('timing')
            entry = dict.fromkeys(('requires','avoid','needs','how','when','skip'), 'test')
            entry['evidence'] = [group.name+'/STYLE.md']
            (lib.parent/'EDITING_SKILLS.json').write_text(json.dumps({'cut':entry}))
            with patch.object(subprocess,'run') as trash:
                with self.assertRaises(FileNotFoundError):
                    fasdl.retire(group.name,'cut')
                (lib/(digest+'.md')).write_text('review')
                with patch.object(fasdl,'file_fingerprint',return_value={}):
                    with self.assertRaises(ValueError):
                        fasdl.retire(group.name,'cut')
                trash.assert_not_called()
                fasdl.retire(group.name,'cut')
                trash.assert_called_once_with(['gio','trash','--',clip],check=True)
