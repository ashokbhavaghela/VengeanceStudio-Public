import contextlib
import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from scripts import speech_audio as audio, transcribe as asr


def pcm(path, seconds):
    with wave.open(str(path), 'wb') as out:
        out.setparams((1, 2, audio.RATE, 0, 'NONE', ''))
        out.writeframes(bytes(seconds * audio.RATE * 2))


def recognition():
    return dict(result=dict(language='hi'), transcription=[
        dict(text='नमस्ते', offsets={'from': 500, 'to': 1500},
             tokens=[dict(text=' नमस्ते', p=.88, offsets={'from': 600, 'to': 1400})])])


class FastSpeech(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(contextlib.chdir(tmp))
        self.enterContext(patch.object(audio, 'processing_loop',
                                       side_effect=lambda _: contextlib.nullcontext(lambda: None)))

    def test_pack_and_restore(self):
        path = Path('audio.wav')
        pcm(path, 20)
        packed, duration, jumps, gaps = audio.pack_pauses(path, [(2, 10), (12, 15)], Path('.'))
        self.assertNotEqual(path, packed)
        self.assertAlmostEqual(duration, 10.2)
        self.assertEqual(len(gaps), 2)
        self.assertEqual(jumps, [(2.3, 7.4), (4.9, 9.8)])
        doc = recognition()
        audio.restore_times(doc, 4, 8, jumps)
        seg = doc['transcription'][0]
        self.assertEqual(seg['offsets'], {'from': 11900, 'to': 15300})
        self.assertEqual(seg['tokens'][0]['offsets'], {'from': 12000, 'to': 15200})
        doc = recognition()
        audio.restore_times(doc, .8, 3, jumps)
        self.assertEqual(doc['transcription'][0]['offsets']['to'], 2300)

    def test_hour_continuous(self):
        windows = audio.fast_windows(3600, [(25, 26)], 90)
        self.assertEqual(windows[0], (0, 25.5))
        self.assertEqual(windows[-1][-1], 3600)
        self.assertTrue(all(left[1] == right[0] for left, right in zip(windows, windows[1:])))
        self.assertLess(len(windows), 45)

    def test_story_cut_and_speed(self):
        name = 'media/take.mp4'
        data = {name: dict(video=dict(duration=4, audio=True))}
        plan = dict(shots=[dict(file=name, first=2, last=3, speed=2),
                           dict(file=name, first=0, last=0)])
        clocks = {name: [0, .9, 2, 3.1]}
        rows = audio.story_map(data, plan, clocks)
        item = dict(start=.5, end=1.5, source_file='', words=[dict(start=.6, end=.9)])
        audio.annotate(rows, [item], 0, 1.9)
        self.assertTrue(item['uncertain'])
        self.assertEqual([(s['start'], s['end']) for s in item['sources']], [(3, 4), (0, .5)])
        self.assertEqual(item['words'][0]['sources'][0]['start'], 3.2)
        self.assertNotIn('source_file', item)
        plan['shots'][0]['last'] = 4
        with self.assertRaises(ValueError):
            audio.story_map(data, plan, clocks)

    def test_sample_resume_cache_and_origin(self):
        src = Path('test.wav')
        src.write_bytes(b'fake input')
        def stub(name, **kwargs):
            return self.enterContext(patch.object(asr, name, **kwargs))
        stub('WHISPER_CLI', new=src)
        stub('WHISPER_MODEL', new=src)
        stub('probe', return_value=dict(streams=[dict(codec_type='audio')]))
        stub('check_thermal_ram', return_value=({}, 1))
        stub('_detect_silences', return_value=([(2, 10)], 75))
        stub('_extract_wav', side_effect=lambda src, dest, **kw: pcm(dest, 75))
        whisper = stub('_run_whisper_segment', side_effect=lambda *a, **kw: recognition())
        args = dict(file_arg=str(src), job_name='take', fast=True, segment_sec=90, language='hi', start=10)
        sample = asr.transcribe_media(**args, sample=True)
        self.assertTrue(sample['partial'])
        self.assertFalse(Path('analysis/take/speech.json').exists())
        self.assertEqual(whisper.call_count, 1)
        result = asr.transcribe_media(**args)
        self.assertEqual(whisper.call_count, 2)
        doc = json.loads(Path(result['speech_json']).read_text())
        self.assertEqual([s['source_start'] for s in doc['segments']], [10.5, 45.9])
        self.assertEqual(doc['segments'][1]['words'][0]['source_start'], 46)
        asr.transcribe_media(**args)
        self.assertEqual(whisper.call_count, 2)
        src.write_bytes(b'changed fake input')
        asr.transcribe_media(**args, sample=True)
        self.assertEqual(whisper.call_count, 3)

    def test_exact_seconds_and_silence(self):
        windows = asr._plan_segments(60, [(12., 34.)], 1)
        self.assertEqual(windows, [(i, i+1) for i in range(60)])
        active = [s for batch in audio.second_batches(60.1, [(1, 4.9)]) for s in batch]
        self.assertEqual(active[:2], [(0, 1), (4, 5)])
        self.assertEqual(active[-1], (60, 60.1))
        self.assertEqual(len(active), 58)
        self.assertEqual(audio.second_batches(60, [(0, 60)]), [])
        self.assertEqual(sum(map(len, audio.second_batches(3600, []))), 3600)

    def test_minute_single_thread_no_reloading_every_second(self):
        src = Path('sample.wav')
        pcm(src, 60)
        self.enterContext(patch.object(asr, 'WHISPER_CLI', src))
        self.enterContext(patch.object(asr, 'WHISPER_MODEL', src))
        self.enterContext(patch.object(asr, 'probe', return_value=dict(streams=[dict(codec_type='audio')])))
        self.enterContext(patch.object(asr, 'check_thermal_ram', return_value=({}, 2)))
        self.enterContext(patch.object(audio, 'check_thermal_ram', return_value=({}, 2)))
        self.enterContext(patch.object(asr, '_detect_silences', return_value=([], 60)))
        extract = self.enterContext(patch.object(asr, '_extract_wav',
                                                 side_effect=lambda src, dest, **kw: pcm(dest, 60)))
        seen = []
        def decode(cmd, **options):
            self.assertEqual(cmd[cmd.index('-t')+1], '1')
            self.assertEqual(cmd[cmd.index('-ac')+1], '128')
            self.assertIn('-nt', cmd)
            self.assertLessEqual(options['interval'], .05)
            for i, arg in enumerate(cmd):
                if arg == '-f':
                    with wave.open(cmd[i+1], 'rb') as wav:
                        self.assertEqual(wav.getnframes(), 16000)
                    seen.append(Path(cmd[i+1]).stem)
                if arg == '-of':
                    Path(cmd[i+1]+'.json').write_text(json.dumps(recognition()))
        process = self.enterContext(patch.object(asr, 'run_monitored', side_effect=decode))
        args = dict(file_arg=str(src), job_name='seconds', language='hi', start=4)
        asr.transcribe_media(**args, sample=True)
        self.assertEqual(len(seen), 5)
        result = asr.transcribe_media(**args)
        self.assertEqual(seen, [f'second_{i}' for i in range(60)])
        self.assertEqual(process.call_count, 5)
        self.assertEqual(extract.call_count, 2)
        doc = json.loads(Path(result['speech_json']).read_text())
        self.assertEqual(len(doc['segments']), 60)
        self.assertEqual(doc['segments'][-1]['end'], 64)
        self.assertEqual(doc['segments'][0]['source_start'], 4)
        self.assertEqual(doc['segments'][0]['words'], [])
        asr.transcribe_media(**args)
        self.assertEqual(process.call_count, 5)
