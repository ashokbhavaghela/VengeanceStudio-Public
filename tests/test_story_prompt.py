import contextlib
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path

from scripts import story_prompt as sp


def example():
    return dict(layout='vertical', goal='test', story='setup and resolution',
                visual_review={'media/take.mp4':dict(second=0,observation='face'),
                               'references/example.mp4':dict(second=0,observation='gesture',rhythm='fast')},
                review={'media/take.mp4':'main', 'references/example.mp4':'pace only'},
                shots=[dict(file='media/take.mp4', first=1, last=2, action='action',
                            cut='on gesture', framing='wide', dialogue='none', sound='ambience',
                            facts=['impact','sound_space'],
                            cues=[dict(frame=2,effect='tap',mix='soft')])],
                mix='no music', color='natural', captions='none', analysis_complete=True, gaps='કોઈ બાકી નથી')


class StoryPromptTests(unittest.TestCase):
    def setUp(self):
        self.data = {'media/take.mp4':dict(video=dict(duration=1, audio=True)),
                     'references/example.mp4':dict(reference=dict(audio=False, duration=1, cuts=[], median_shot_s=1))}
        self.pts = {'media/take.mp4':[0, .031, .076, .1]}
        self.plan = example()

    def test_variable_timestamps_and_cue(self):
        self.plan['shots'].append(dict(self.plan['shots'][0],speed=2))
        text = sp.compose(self.data,self.plan,self.pts)
        self.assertTrue(text.startswith('EDIT\n'))
        self.assertIn('0.045000s',text)
        self.assertIn('0.091500s',text)
        self.assertIn('ક્રિયા પર અવાજનો ભાર',text)
        self.assertIn('CHANGE',text)

    def test_bad_shot(self):
        for patch in [dict(first=-1),dict(last=4),dict(file='references/example.mp4'),
                      dict(cues=[dict(frame=0)]),dict(dialogue='')]:
            plan = example()
            plan['shots'][0].update(patch)
            with self.assertRaises(ValueError):
                sp.compose(self.data,plan,self.pts)

    def test_replaced_input(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            Path('media').mkdir()
            src = Path('media/take.mp4')
            src.write_bytes(b'original')
            sp.style.save(sp.directory('test')/'inputs.json',
                          {str(src):dict(fingerprint=sp.file_fingerprint(src))})
            sp.verify('test')
            src.write_bytes(b'replacement')
            with self.assertRaises(ValueError):
                sp.verify('test')

    def test_review_to_paste_without_render(self):
        import io
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            folder = sp.directory('story_test')
            data = self.data
            for name, info in data.items():
                path = Path(name)
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(name.encode())
                info['fingerprint'] = sp.file_fingerprint(path)
            digest = data['media/take.mp4']['fingerprint']['digest']
            cache = Path('analysis')/('prompt_'+digest[:24])
            sp.style.save(cache/'frame_seconds.json', dict(digest=digest,seconds=self.pts['media/take.mp4']))
            fp = data['media/take.mp4']['fingerprint']
            params = dict(with_scdet=True)
            sp.style.save(cache/'av_analysis.json', dict(source=fp, params=params,
                          cache_signature=sp.studio.json_sha256(dict(source=fp, params=params)),
                          audio=dict(has_audio=True), video=dict(has_video=True)))
            sp.style.save(folder/'inputs.json',data)
            self.plan['audio_review'] = {'media/take.mp4':'speech'}
            sp.style.save(folder/'review.json',self.plan)
            with self.assertRaisesRegex(ValueError, 'speech.json'):
                sp.finish('story_test')
            self.assertFalse((folder/'EDIT.txt').exists())
            job = sp.speech_job(data['media/take.mp4'])
            params = dict(start=0, duration=None)
            sp.style.save(Path('analysis')/job/'speech.json', dict(source=fp, params=params,
                          cache_signature=sp.studio.json_sha256(dict(source=fp, params=params)),
                          segments=[dict(text='hello')], segment_count=1))
            with contextlib.redirect_stdout(io.StringIO()) as output:
                sp.finish('story_test')
            self.assertEqual(output.getvalue(),(folder/'EDIT.txt').read_text())
            self.assertTrue(output.getvalue().startswith('EDIT\nયોજના story_test'))
            self.assertFalse(Path('jobs').exists())

    def test_pending_analysis_blocks_prompt(self):
        for changes in [dict(analysis_complete=False), dict(gaps='CPU 99°C Whisper અટક્યું')]:
            with self.assertRaises(ValueError):
                sp.compose(self.data, dict(self.plan, **changes), self.pts)

    @patch.object(sp.studio.time, 'sleep')
    def test_cool_then_resume(self, sleep):
        operation = Mock(side_effect=[sp.studio.CoolingTimeout('Cooling timeout. Retry after CPU temperature falls.'), 'ok'])
        with patch.object(sp.studio, '_read_cpu_temp', side_effect=[85, 74, 68, 67, 62]):
            self.assertEqual(sp.with_cooling(operation), 'ok')
        self.assertEqual(operation.call_count, 2)
        self.assertEqual(sleep.call_count, 3)

    @patch.object(sp.studio.time, 'sleep')
    def test_hot_stop_and_timeout(self, sleep):
        for temp in (99, 83):
            operation = Mock()
            with patch.object(sp.studio, '_read_cpu_temp', return_value=temp):
                with self.assertRaises(ValueError):
                    sp.with_cooling(operation)
            operation.assert_not_called()
        for error in ('CPU reached 99.0°C. Aborting this task, allow cooling before retrying.', 'bad input'):
            operation = Mock(side_effect=ValueError(error))
            with patch.object(sp.studio, '_read_cpu_temp', return_value=69):
                with self.assertRaises(ValueError):
                    sp.with_cooling(operation)
            operation.assert_called_once()

    def test_interrupted_reference_cannot_be_skipped(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            folder = sp.directory('story_test')
            name = 'references/test.mp4'
            path = Path(name)
            path.parent.mkdir()
            path.write_bytes(b'video')
            info = dict(reference=dict(audio=True, duration=1, cuts=[], median_shot_s=1), fingerprint=sp.file_fingerprint(path))
            inputs = {name:info}
            sp.style.save(folder/'inputs.json', inputs)
            plan = dict(audio_review={name:'no_speech'}, no_speech_reason={name:'music'},
                        visual_review={name:dict(second=0,observation='face',rhythm='fast',sound='beat')})
            with self.assertRaisesRegex(ValueError, 'speech.json'):
                sp.require_evidence(folder, inputs, plan)
            with patch.object(sp.studio, '_read_cpu_temp', return_value=60), patch.object(sp, 'check_thermal_ram'), patch('scripts.transcribe.transcribe_media',
                    side_effect=ValueError('CPU reached 99.0°C')) as transcribe:
                with self.assertRaisesRegex(ValueError, '99'):
                    sp.speech('story_test', name)
                self.assertEqual(transcribe.call_args.kwargs['threads'], 1)
            with self.assertRaises(ValueError):
                sp.require_evidence(folder, inputs, plan)

    def test_reviewed_audio_without_asr(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            folder = sp.directory('story_listening')
            name = 'media/take.mp4'
            src = Path(name)
            src.parent.mkdir()
            src.write_bytes(b'take')
            fp = sp.file_fingerprint(src)
            inputs = {name: dict(video=dict(duration=1, audio=True), fingerprint=fp)}
            sp.style.save(folder/'inputs.json', inputs)
            plan = self.plan
            plan['audio_review'] = {name:'listened'}
            record = dict(source=fp, complete=True, kind='speech', dialogue='reply',
                          sound='birds', uncertainty='none',
                          intervals=[dict(start=0, end=.4, heard='call'),
                                     dict(start=.4, end=1, heard='reply')])
            plan['listening'] = {name:record}
            cache = Path('analysis')/('prompt_'+fp['digest'][:24])
            params = dict(with_scdet=True)
            sp.style.save(cache/'av_analysis.json', dict(source=fp, params=params, duration=1,
                          cache_signature=sp.studio.json_sha256(dict(source=fp, params=params)),
                          audio=dict(has_audio=True), video=dict(has_video=True)))
            with self.assertRaisesRegex(ValueError,'frame_seconds'):
                sp.require_evidence(folder,inputs,plan)
            sp.style.save(cache/'frame_seconds.json', dict(digest=fp['digest'],seconds=self.pts[name]))
            for change in [dict(source={}),dict(complete=False),dict(dialogue=''),
                           dict(kind='no_speech'),dict(sound=''),dict(uncertainty=''),
                           dict(intervals=[]),dict(intervals=record['intervals'][:1]),
                           dict(intervals=[dict(start=.1,end=1,heard='partial')]),
                           dict(intervals=[dict(start=0,end=1,heard='')])]:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    sp.require_evidence(folder,inputs,dict(plan,listening={name:dict(record,**change)}))
            sp.require_evidence(folder,inputs,plan)
            with self.assertRaises(ValueError):
                sp.check_listening(record,fp,1,name,True)
            sp.check_listening(dict(record, kind='no_speech', no_speech_reason='birds only'),
                               fp,1,name,False)

    def test_resumes_completed_whisper_windows(self):
        from scripts import transcribe as asr
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp), contextlib.ExitStack() as stack:
            src = Path('media/test.mp4')
            src.parent.mkdir()
            src.write_bytes(b'test')
            info = dict(fingerprint=sp.file_fingerprint(src))
            folder = sp.directory('story_test')
            sp.style.save(folder/'inputs.json', {str(src):info})
            def mock(obj, name, **kw):
                return stack.enter_context(patch.object(obj, name, **kw))
            mock(sp.studio, '_read_cpu_temp', return_value=65)
            mock(sp.studio.time, 'sleep')
            mock(sp, 'check_thermal_ram')
            mock(asr, 'check_thermal_ram', return_value=({}, 1))
            mock(asr, 'WHISPER_CLI', new=src)
            mock(asr, 'WHISPER_MODEL', new=src)
            mock(asr, 'probe', return_value={'streams':[{'codec_type':'audio'}]})
            mock(asr, '_extract_wav', side_effect=lambda src, dest, **kw: dest.touch())
            mock(asr, '_detect_silences', return_value=([], 50))
            mock(asr, '_parse_whisper_segments', return_value=('gu', [], []))
            whisper = mock(asr, '_run_whisper_segment', side_effect=[
                {}, sp.studio.CoolingTimeout('Cooling timeout. Retry after CPU temperature falls.'), {}])
            sp.speech('story_test', str(src), segment_sec=25)
            self.assertEqual([c.args[0].name for c in whisper.call_args_list],
                             ['asr_000.wav', 'asr_001.wav', 'asr_001.wav'])
            self.assertTrue((Path('analysis')/sp.speech_job(info)/'speech.json').exists())
