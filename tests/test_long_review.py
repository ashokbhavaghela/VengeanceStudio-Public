import json
import random
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path

from scripts import brief, transcribe
from studio import file_fingerprint, json_sha256


def report(duration, rows=(), origin=0):
    return dict(params=dict(start=origin), audio_duration=duration, segments=list(rows))


class LongReview(unittest.TestCase):
    def test_split_limits_and_coverage(self):
        rng = random.Random(42)
        for length in [.25, 600, 600.1, 1200, 36000, *[rng.uniform(1,36000) for _ in range(200)]]:
            rows = brief.chapters(report(length, origin=10))
            self.assertLessEqual(len(rows), 60)
            cursor = 10
            for row in rows:
                self.assertEqual(row['start'], cursor)
                self.assertTrue(.25 <= row['end']-cursor <= 600)
                cursor = row['end']
            self.assertAlmostEqual(cursor, length+10)
        for bad in [0, 36001, float('nan')]:
            with self.assertRaises(ValueError):
                brief.chapters(report(bad))

    def test_gap_and_filtered(self):
        doc = report(900, [dict(start=0,end=449,text='one'),dict(start=451,end=900,text='two')])
        self.assertEqual(brief.chapters(doc)[0]['end'], 450)
        doc['filtered_hallucinations'] = [dict(start=449,end=451,text='?',reason='noise')]
        self.assertEqual(brief.chapters(doc)[0]['boundary'], 'manual_review')
        self.assertEqual(brief.speech_window(doc,449,451)[0]['filtered'], 'noise')
        self.assertEqual(len(brief.speech_window(doc,448,452)), 3)
        with self.assertRaises(ValueError):
            brief.speech_window(doc,0,float('nan'))

    def test_timeline(self):
        rows = brief.timeline(dict(segments=[dict(file='a', start=120,end=130),
                                             dict(file='b', start=0,end=35)]))
        self.assertEqual(rows[1]['output'], [10,45])
        with self.assertRaises(ValueError):
            brief.timeline(dict(segments=[dict(file='a',start=0,end=601)]))

    def test_segment_captions(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            for name in ['jobs','media','analysis/raw']:
                Path(name).mkdir(parents=True)
            src = Path('media/take.mp4')
            src.write_bytes(b'fingerprint fixture only')
            cfg = dict(segments=[dict(file=src.name,start=i,end=min(i+5,10) if i==6 else i+5) for i in (10,0,6)])
            Path('jobs/show.json').write_text(json.dumps(cfg))
            doc = report(15,[dict(text=t,source_start=i,source_end=i+1,uncertain=i==1)
                             for i,t in [(1,'પહેલું'),(12,'બીજું'),(4.9,'join')]])
            doc['source'] = file_fingerprint(src)
            doc['cache_signature'] = json_sha256(dict(source=doc['source'],params=doc['params']))
            path = Path('analysis/raw/speech.json')
            path.write_text(json.dumps(doc))
            def sync(job):
                return transcribe.transcribe_media(job_name=job, sync_job='show.json',
                    extra_speech=[str(path)],sync_only=True,segment_srt=True,mark_uncertain=True)
            result = sync('show')
            self.assertEqual((result['parts'], result['drafts'],result['uncertain']),(3,2,1))
            index = Path(result['index'])
            rows = json.loads(index.read_text())
            self.assertIn('00:00:02,000', (index.parent/rows[0]['draft']).read_text())
            self.assertIn('00:00:01,000', (index.parent/rows[1]['draft']).read_text())
            self.assertIn('[?] પહેલું', (index.parent/rows[1]['draft']).read_text())
            self.assertEqual(rows[1]['review_edges'], [2])
            self.assertNotIn('draft',rows[2])
            self.assertEqual(list(Path('jobs').glob('*.srt')), [])
            with self.assertRaises(FileExistsError):
                sync('show')
            src.write_bytes(b'changed')
            with self.assertRaises(ValueError):
                sync('other')
