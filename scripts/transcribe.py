"""Offline multilingual ASR (Gujarati, Hindi, English) via whisper.cpp with SRT/VTT/JSON & sync."""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import speech_audio
from studio import run_monitored
from studio import (
    WHISPER_CLI,
    WHISPER_MODEL,
    check,
    check_thermal_ram,
    file_fingerprint,
    first,
    heavy_lock,
    json_sha256,
    local,
    probe,
)

HALLUCINATION_PHRASES = {
    'thank you.', 'thank you', 'thanks for watching.', 'thanks for watching!',
    'subtitles by', 'amara.org', '[blank_audio]', '(silence)', '[music]', '[applause]',
}


def _resolve_media(file_arg):
    """Resolve media/<name> or a direct regular non-symlink local file."""
    p = Path(file_arg)
    if p.parent == Path('.') and (Path('media') / file_arg).exists():
        return local('media', file_arg)
    resolved = p.resolve()
    check(resolved.is_file() and not resolved.is_symlink(), f'Input must be a regular non-symlink file: {file_arg}')
    return resolved


def _fmt_srt_time(seconds):
    """Format seconds as HH:MM:SS,mmm for SRT subtitles."""
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def _fmt_vtt_time(seconds):
    """Format seconds as HH:MM:SS.mmm for WebVTT subtitles."""
    return _fmt_srt_time(seconds).replace(',', '.')


def _detect_silences(wav_path, silence_db=-45.0, min_dur=0.5):
    """Detect silence intervals in a 16kHz WAV file via FFmpeg silencedetect."""
    res = run_monitored([
        'ffmpeg', '-nostdin', '-hide_banner', '-threads', '1', '-filter_threads', '1',
        '-i', str(wav_path), '-af', f'silencedetect=n={silence_db}dB:d={min_dur}',
        '-f', 'null', '-',
    ], capture_output=True, text=True, check=True)
    dur = float(probe(wav_path)['format']['duration'])
    silences = []
    cur_start = None
    for line in res.stderr.splitlines():
        ms = re.search(r'silence_start:\s*([0-9.-]+)', line)
        if ms:
            cur_start = max(0.0, float(ms.group(1)))
        me = re.search(r'silence_end:\s*([0-9.-]+)', line)
        if me:
            s0 = cur_start if cur_start is not None else 0.0
            s1 = float(me.group(1))
            silences.append((s0, s1))
            cur_start = None
    if cur_start is not None and dur > cur_start:
        silences.append((cur_start, dur))
    return silences, dur


def _plan_segments(total_dur, silences, target_sec=90.0):
    """Split long audio into manageable segments preferring silent gap boundaries."""
    if target_sec == 1:
        return list(speech_audio.seconds(total_dur))
    if total_dur <= target_sec * 1.35:
        return [(0.0, total_dur)]
    cuts = [0.0]
    cursor = 0.0
    while total_dur - cursor > target_sec * 1.25:
        ideal = cursor + target_sec
        best_cut = None
        best_dist = 25.0
        for s0, s1 in silences:
            mid = (s0 + s1) / 2.0
            if cursor + 20.0 <= mid <= total_dur - 15.0:
                dist = abs(mid - ideal)
                if dist < best_dist:
                    best_dist = dist
                    best_cut = mid
        nxt = best_cut if best_cut is not None else ideal
        cuts.append(round(nxt, 3))
        cursor = nxt
    cuts.append(round(total_dur, 3))
    return [(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1) if cuts[i + 1] - cuts[i] >= 0.25]


def _overlap_ratio(a0, a1, intervals):
    """Return fraction of [a0, a1] overlapped by silence intervals."""
    span = max(1e-6, a1 - a0)
    ov = 0.0
    for b0, b1 in intervals:
        lo = max(a0, b0)
        hi = min(a1, b1)
        if hi > lo:
            ov += (hi - lo)
    return min(1.0, ov / span)


def _extract_wav(src, wav_out, start=0.0, duration=None):
    """Extract 16kHz mono 16-bit PCM WAV required by whisper-cli."""
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-threads', '1', '-filter_threads', '1', '-protocol_whitelist', 'file']
    if start > 0:
        cmd += ['-ss', str(start)]
    if duration is not None:
        cmd += ['-t', str(duration)]
    cmd += ['-i', str(src), '-vn', '-ar', '16000', '-ac', '1', '-c:a', 'pcm_s16le', str(wav_out)]
    run_monitored(cmd, check=True)


def _run_whisper_segment(wav_path, prefix, model_path, language, threads, prompt, fast=False):
    return _whisper_files([(wav_path, prefix)], model_path, language, threads, prompt, fast)[0]


def _whisper_files(files, model_path, language, threads, prompt, fast, seconds=False):
    """whisper-cli loads once and processes its inputs sequentially."""

    cmd = [
        str(WHISPER_CLI),
        '-m', str(model_path),
        '-t', str(threads),
        '-l', language,
        '-nth', '0.65',
        '-sns',
        '-ml', '42',
        '-sow',
        '-ojf',
        '--print-confidence',
    ]
    for wav_path, prefix in files:
        cmd.extend(['-f', str(wav_path), '-of', str(prefix)])
    if seconds:
        # Use a short padded encoder context. The input already provides exact bounds.
        cmd.extend(['-ac', '128', '-nt', '-mc', '0'])
    if fast:
        cmd.extend(['-bs','1','-bo','1','-nf'])
    if prompt:
        cmd += ['--prompt', prompt]
    env = {
        **os.environ,
        'OPENBLAS_NUM_THREADS': str(threads),
        'OMP_NUM_THREADS': str(threads),
    }
    # Shorter monitored bursts in one-second mode, same cooling rules.
    run_monitored(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                  check=True, **({'interval': .05} if seconds else {}))
    results = []
    for _, prefix in files:
        json_out = Path(f'{prefix}.json')
        check(json_out.is_file(), f'whisper-cli did not create {json_out}')
        results.append(read_whisper_json(json_out))
    return results


def _decode_seconds(audio, batch, workdir, language, prompt, origin, silences, source, shots):
    import tempfile
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        files = speech_audio.second_wavs(audio, batch, Path(tmp))
        docs = _whisper_files(files, WHISPER_MODEL, language, 1, prompt, True, seconds=True)
    kept, dropped, detected = [], [], []
    for (a, b), doc in zip(batch, docs, strict=True):
        # With -nt there are no reliable sub-second word timings. Keep one line per slice.
        parts = doc.get('transcription', [])
        if parts:
            text = ' '.join(p['text'].strip() for p in parts).strip()
            tokens = [dict(p, offsets=None) for part in parts for p in part.get('tokens', [])]
            doc['transcription'] = [dict(text=text, tokens=tokens,
                                         offsets={'from': 0, 'to': max(1, round((b-a)*1000))})]
        lang, rows, rejected = _parse_whisper_segments(doc, origin + a, silences, source)
        if rows and len(rows[0]['text'].split()) > 12:
            rejected.append(dict(start=origin+a, end=origin+b, text=rows.pop()['text'],
                                 reason='excessive_words_in_second'))
        speech_audio.annotate(shots, rows + rejected, origin + a, origin + b)
        for row in rows:
            row['timing_source'] = 'one_second'
            row['review_boundary'] = True
            if lang not in ('gu', 'hi', 'en'):
                row['uncertain'] = True
        if lang:
            detected.append(lang)
        kept.extend(rows)
        dropped.extend(rejected)
    return detected[0] if detected else language, kept, dropped


def read_whisper_json(path):
    # Some builds split a UTF-8 character between token strings. Keep intact
    # segment text, falling back to estimated word times for that segment.
    doc = json.loads(path.read_text(encoding='utf-8',errors='replace'))
    for seg in doc.get('transcription',[]):
        if any('\ufffd' in token.get('text','') for token in seg.get('tokens',[])):
            seg['tokens'] = []
    return doc


def _extract_word_timestamps(tokens, offset_sec):
    """Build genuine word-level items from Whisper tokens when token offsets exist."""
    words = []
    cur_text = ''
    cur_start = None
    cur_end = None
    cur_probs = []
    has_any_offset = False

    def _flush():
        if cur_text.strip() and cur_start is not None and cur_end is not None:
            words.append({
                'word': cur_text.strip(),
                'start': round(cur_start, 3),
                'end': round(max(cur_start + 0.02, cur_end), 3),
                'source_start': round(cur_start, 3),
                'source_end': round(max(cur_start + 0.02, cur_end), 3),
                'confidence': round(sum(cur_probs) / len(cur_probs), 3) if cur_probs else 0.5,
                'timing_source': 'whisper_token',
            })

    for tok in tokens:
        t_str = str(tok.get('text', ''))
        if t_str.startswith('[_'):
            continue
        offsets = tok.get('offsets')
        if not offsets or offsets.get('from') is None or offsets.get('to') is None:
            continue
        has_any_offset = True
        w0 = offset_sec + offsets['from'] / 1000.0
        w1 = offset_sec + offsets['to'] / 1000.0
        prob = float(tok['p']) if tok.get('p') is not None else 0.5
        if cur_text and t_str.startswith(' '):
            _flush()
            cur_text = t_str.lstrip()
            cur_start = w0
            cur_end = w1
            cur_probs = [prob]
        else:
            if cur_start is None:
                cur_start = w0
            cur_text += t_str
            cur_end = max(cur_end or w1, w1)
            cur_probs.append(prob)
    _flush()
    return words, ('whisper_token' if (has_any_offset and words) else 'segment_only')


def repeated_tokens(text):
    return bool(re.search(r'([^\s]{1,12})\1{7,}', text) or
                re.search(r'(?<!\S)(\S{1,12})(?:\s+\1){7,}(?!\S)', text))


def _parse_whisper_segments(wjson, offset_sec, silences, source_file):
    """Extract timestamped segments, genuine word timings, confidence, and anti-hallucination."""
    detected_lang = wjson.get('result', {}).get('language')
    kept = []
    dropped = []
    last_norm = None
    repeat_count = 0

    for seg in wjson.get('transcription', []):
        text = re.sub(r'\s+', ' ', seg.get('text', '')).strip()
        if not text:
            continue
        t0 = offset_sec + seg['offsets']['from'] / 1000.0
        t1 = offset_sec + seg['offsets']['to'] / 1000.0
        if t1 <= t0:
            t1 = t0 + 0.4

        tokens = seg.get('tokens', [])
        probs = [
            float(tok['p']) for tok in tokens
            if not str(tok.get('text', '')).startswith('[_') and tok.get('p') is not None
        ]
        avg_p = sum(probs) / len(probs) if probs else 0.5
        min_p = min(probs) if probs else 0.5

        norm = re.sub(r'[^\w\u0900-\u097F\u0A80-\u0AFF]+', '', text.lower())
        silence_cov = _overlap_ratio(t0, t1, silences)

        if '\ufffd' in text:
            dropped.append(dict(start=round(t0,3),end=round(t1,3),text=text,reason='incomplete_unicode'))
            continue
        if repeated_tokens(text):
            dropped.append(dict(start=round(t0,3),end=round(t1,3),text=text,reason='repeated_token_loop'))
            continue
        if text.lower() in HALLUCINATION_PHRASES or not norm:
            dropped.append({'start': round(t0, 3), 'end': round(t1, 3), 'text': text, 'reason': 'non_speech_marker'})
            continue
        if silence_cov >= 0.85 and avg_p < 0.58:
            dropped.append({'start': round(t0, 3), 'end': round(t1, 3), 'text': text, 'reason': 'silence_hallucination'})
            continue

        if norm == last_norm:
            repeat_count += 1
        else:
            last_norm = norm
            repeat_count = 1
        if repeat_count >= 3:
            dropped.append({'start': round(t0, 3), 'end': round(t1, 3), 'text': text, 'reason': 'repetition_loop'})
            continue

        words, timing_src = _extract_word_timestamps(tokens, offset_sec)
        unexpected_script = detected_lang == 'gu' and not re.search(r'[\u0A80-\u0AFF]',text)
        uncertain = unexpected_script or (avg_p < 0.60) or (min_p < 0.22)
        kept.append({
            'source_file': source_file,
            'start': round(t0, 3),
            'end': round(t1, 3),
            'source_start': round(t0, 3),
            'source_end': round(t1, 3),
            'text': text,
            'confidence': round(avg_p, 3),
            'min_token_p': round(min_p, 3),
            'silence_overlap': round(silence_cov, 3),
            'uncertain': uncertain,
            'timing_source': timing_src,
            'words': words,
        })
    return detected_lang, kept, dropped


def _load_speech_map(primary_doc, extra_speech_paths, edit_shots, auto_discover=True):
    """Build {source_filename: segments} map from primary, extra, and cached transcripts."""
    by_source = {}

    def _register(doc):
        src_name = doc.get('source', {}).get('name')
        if not src_name:
            return
        segs = []
        for s in doc.get('segments', []):
            segs.append({**s, 'source_file': s.get('source_file') or src_name})
        by_source[src_name] = segs

    if primary_doc:
        _register(primary_doc)
    for sp in (extra_speech_paths or []):
        p = Path(sp)
        check(p.is_file() and not p.is_symlink(), f'Extra speech JSON must be a regular file: {sp}')
        _register(json.loads(p.read_text(encoding='utf-8')))

    if auto_discover:
        needed = {Path(sh['file']).name for sh in edit_shots} - set(by_source.keys())
        if needed and Path('analysis').is_dir():
            for cand in sorted(Path('analysis').glob('*/speech.json'), key=lambda p: p.stat().st_mtime, reverse=True):
                try:
                    doc = json.loads(cand.read_text(encoding='utf-8'))
                except (json.JSONDecodeError, OSError):
                    continue
                sname = doc.get('source', {}).get('name')
                if sname in needed and sname not in by_source:
                    _register(doc)
                    print(f'Auto-matched transcript for {sname}: {cand}', flush=True)
    return by_source


def sync_segments_to_job(primary_doc, edit_job_name, extra_speech_paths=None, auto_discover=True):
    """Re-time captions onto an edited shot sequence matching both source_file and timestamps."""
    cfg = json.loads(local('jobs', edit_job_name).read_text(encoding='utf-8'))
    if cfg.get('scenes'):
        from scripts.timeline import sync_motion
        sources = [dict(file=sc[key]) for sc in cfg['scenes'] for key in ('source','source2') if key in sc]
        transcripts = _load_speech_map(primary_doc,extra_speech_paths,sources,auto_discover)
        synced = sync_motion(cfg,transcripts)
        check(synced, 'No speech matched the motion timeline')
        return synced
    shots = cfg.get('shots') or cfg.get('segments') or []
    by_source = _load_speech_map(primary_doc, extra_speech_paths, shots, auto_discover=auto_discover)

    return _sync_shots(shots, by_source)


def _sync_shots(shots, by_source):
    synced = []
    dest_cursor = 0.0
    warned_missing = set()

    for shot in shots:
        shot_file = Path(shot['file']).name
        s_in = float(shot['start'])
        s_out = float(shot['end'])
        shot_dur = s_out - s_in

        src_segs = by_source.get(shot_file)
        if src_segs is None:
            if shot_file not in warned_missing:
                print(f'Warning: no transcript available for source {shot_file}; leaving uncaptioned.', file=sys.stderr, flush=True)
                warned_missing.add(shot_file)
            dest_cursor += shot_dur
            continue

        for seg in src_segs:
            if Path(seg.get('source_file', shot_file)).name != shot_file:
                continue
            ov_start = max(s_in, float(seg['source_start']))
            ov_end = min(s_out, float(seg['source_end']))
            if ov_end - ov_start >= 0.25:
                re_words = []
                for w in seg.get('words', []):
                    w0 = float(w['source_start'])
                    w1 = float(w['source_end'])
                    if w1 > ov_start and w0 < ov_end:
                        cw0 = max(ov_start, w0)
                        cw1 = min(ov_end, w1)
                        re_words.append({
                            **w,
                            'start': round(dest_cursor + (cw0 - s_in), 3),
                            'end': round(dest_cursor + (cw1 - s_in), 3),
                        })
                text_out = ' '.join(w['word'] for w in re_words) if (re_words and (ov_start > float(seg['source_start']) + 0.2 or ov_end < float(seg['source_end']) - 0.2)) else seg['text']
                synced.append({
                    **seg,
                    'matched_shot_file': shot_file,
                    'text': text_out,
                    'start': round(dest_cursor + (ov_start - s_in), 3),
                    'end': round(dest_cursor + (ov_end - s_in), 3),
                    'words': re_words,
                })
        dest_cursor += shot_dur
    return synced


def write_caption_files(segments, srt_path, vtt_path, mark_uncertain=False):
    """Write UTF-8 (no BOM) SRT and WebVTT files from segment dicts."""
    srt_lines = []
    vtt_lines = ['WEBVTT', '']
    for idx, seg in enumerate(segments, 1):
        prefix = '[?] ' if (mark_uncertain and seg.get('uncertain')) else ''
        line = prefix + seg['text']
        srt_lines.extend([str(idx), f"{_fmt_srt_time(seg['start'])} --> {_fmt_srt_time(seg['end'])}", line, ''])
        vtt_lines.extend([f"{_fmt_vtt_time(seg['start'])} --> {_fmt_vtt_time(seg['end'])}", line, ''])

    Path(srt_path).write_text('\n'.join(srt_lines), encoding='utf-8')
    Path(vtt_path).write_text('\n'.join(vtt_lines), encoding='utf-8')


def segment_captions(job, sync_job, reports, mark_uncertain=False):
    """Prepare separate zero-based caption drafts without changing the job or originals."""
    from scripts.brief import read_report, timeline

    check(re.fullmatch('[A-Za-z0-9_-]+', job), 'Use a simple job name')
    cfg = json.loads(local('jobs', sync_job).read_text(encoding='utf-8'))
    plan = timeline(cfg)
    sources = {row['file'] for row in plan}
    by_source = {}
    for report in reports:
        path = Path(report)
        check(path.name == 'speech.json' and not path.is_symlink()
              and path.absolute() == path.resolve()
              and path.parent.parent == Path('analysis'), 'Use analysis/NAME/speech.json')
        doc = read_report(path)
        name = doc['source']['name']
        check(name in sources and name not in by_source, 'Unexpected or duplicate source')
        fp = file_fingerprint(local('media', name))
        check(doc['source'] == fp and doc['cache_signature'] == json_sha256(
            dict(source=fp, params=doc['params'])), 'Stale transcript or changed input')
        for row in plan:
            if row['file'] == name:
                start, end = row['source']
                offset = float(doc['params']['start'])
                check(offset <= start and end <= offset + float(doc['audio_duration']) + .025,
                      'Transcript does not cover retained interval')
        by_source[name] = doc['segments']
    check(sources == by_source.keys(), 'Supply one verified speech report per source')
    folder = Path('analysis') / job / 'segment_captions'
    check(folder.resolve() == folder.absolute(), 'Linked caption folder')
    folder.mkdir(parents=True, exist_ok=False)
    for row, shot in zip(plan, cfg['segments']):
        cues = _sync_shots([shot], by_source)
        # A clipped utterance may have no reliable word timings or be too short to retain.
        a, b = row['source']
        row['review_edges'] = [i for i, cue in enumerate(by_source[row['file']])
                               if any(float(cue['source_start']) < edge < float(cue['source_end'])
                                      for edge in (a, b))]
        row['cues'] = len(cues)
        row['uncertain'] = sum(bool(c.get('uncertain')) for c in cues)
        if cues:
            stem = f"{job}_{row['index']:03d}"
            row['draft'] = stem + '.srt'
            write_caption_files(cues, folder/row['draft'], folder/(stem+'.vtt'), mark_uncertain)
    index = folder / 'index.json'
    index.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    return dict(index=str(index), parts=len(plan), drafts=sum('draft' in r for r in plan),
                uncertain=sum(r['uncertain'] for r in plan),
                edge_reviews=sum(len(r['review_edges']) for r in plan))


def sample_summary(path, doc):
    elapsed = doc['sample_elapsed_seconds']
    duration = doc['sample_seconds']
    return dict(sample_json=str(path), partial=True, segments=doc['segment_count'],
                review_audio_first=not doc['segment_count'] or doc['uncertain_count'] == doc['segment_count'],
                uncertain=doc['uncertain_count'], filtered=doc['filtered_hallucination_count'],
                detected_language=doc['detected_language'],
                sample_seconds=duration, elapsed_seconds=elapsed,
                estimated_total_minutes=round(elapsed * doc['decode_seconds'] / duration / 60, 1))


def transcribe_media(
    file_arg=None,
    job_name=None,
    language='auto',
    prompt='',
    threads=2,
    start=0.0,
    duration=None,
    segment_sec=1.0,
    sync_job=None,
    extra_speech=None,
    sync_only=False,
    mark_uncertain=False,
    write_jobs=False,
    overwrite=False,
    force=False,
    fast=False,
    segment_srt=False,
    story=None,
    track=None,
    sample=False,
):
    """Run resumable offline Whisper transcription with silence anti-hallucination & multi-source sync."""
    if job_name:
        check(re.fullmatch('[A-Za-z0-9_-]+',job_name),'Use a simple job name')
    one_second = segment_sec == 1
    if one_second:
        fast = True
    check(not sample or (fast and not sync_job and not sync_only and not write_jobs),
          'Sample needs --fast without sync or jobs')
    if segment_srt:
        check(sync_only and sync_job and extra_speech and not (file_arg or write_jobs or overwrite),
              'Use --segment-srt --sync-only --sync-job NAME.json --extra-speech analysis/NAME/speech.json')
        return segment_captions(job_name or Path(sync_job).stem, sync_job, extra_speech, mark_uncertain)
    if sync_only:
        check(bool(sync_job), '--sync-only requires --sync-job')
        job = job_name or Path(sync_job).stem
        out_dir = Path('analysis') / job
        out_dir.mkdir(parents=True, exist_ok=True)
        primary_doc = None
        if file_arg:
            src = _resolve_media(file_arg)
            p_json = Path('analysis') / (job_name or re.sub(r'[^A-Za-z0-9_-]+', '_', src.stem)) / 'speech.json'
            if p_json.is_file():
                primary_doc = json.loads(p_json.read_text(encoding='utf-8'))
        final_segments = sync_segments_to_job(primary_doc, sync_job, extra_speech_paths=extra_speech, auto_discover=True)
        srt_out = out_dir / f'{job}.srt'
        vtt_out = out_dir / f'{job}.vtt'
        (out_dir/'synced.json').write_text(json.dumps({'segments':final_segments},ensure_ascii=False,indent=2))
        write_caption_files(final_segments, srt_out, vtt_out, mark_uncertain=mark_uncertain)
        uncertain_note = out_dir / 'uncertain_review.txt'
        u_lines = [
            f"{s['start']:.2f}s -> {s['end']:.2f}s (conf={s.get('confidence',0):.2f}): {s['text']}"
            for s in final_segments if s.get('uncertain')
        ]
        uncertain_note.write_text('\n'.join(u_lines) + ('\n' if u_lines else ''), encoding='utf-8')
        if write_jobs:
            job_srt = Path('jobs') / f'{Path(sync_job).stem}.srt'
            if job_srt.exists() and not overwrite:
                raise ValueError(f'{job_srt} already exists; use --overwrite or a new job name')
            shutil.copy2(srt_out, job_srt)
            print(f'Synced editable SRT copied to {job_srt}', flush=True)
        return {
            'speech_json': str(out_dir / 'speech.json') if (out_dir / 'speech.json').is_file() else None,
            'srt': str(srt_out),
            'vtt': str(vtt_out),
            'detected_language': 'multi_source',
            'segments': len(final_segments),
            'uncertain': len(u_lines),
            'filtered_hallucinations': 0,
        }

    check(not story or (track and fast and job_name and not file_arg and not start and duration is None and not sync_job),
          'Invalid speech timeline')
    check(bool(file_arg or story), 'Provide a media file or pass --sync-only --sync-job')
    check(WHISPER_CLI.is_file(), f'whisper-cli not found at {WHISPER_CLI}')
    check(WHISPER_MODEL.is_file(), f'Whisper model not found at {WHISPER_MODEL}')
    check(language in ('auto', 'gu', 'hi', 'en'), 'language must be auto, gu, hi, or en')
    check(1 <= threads <= 4, 'Use 1-4 threads (2 recommended)')

    check(segment_sec >= 1 and start >= 0 and (duration is None or duration>0), 'Invalid transcription window')
    if story:
        fp = dict(timeline=story['shots'], inputs=story['inputs'])
        job = job_name
    else:
        src = _resolve_media(file_arg)
        info = probe(src)
        check(first(info, 'audio') is not None, 'Input media has no audio stream')
        fp = file_fingerprint(src)
        job = job_name or re.sub(r'[^A-Za-z0-9_-]+', '_', src.stem)
    check(not Path('temp').is_symlink() and not Path('analysis').is_symlink(), 'No linked ASR roots')
    out_dir = Path('analysis') / job
    temp_asr = Path('temp') / f'{job}_asr'
    out_dir.mkdir(parents=True, exist_ok=True)
    check(not temp_asr.is_symlink() and not out_dir.is_symlink(),'No linked job directories')

    speech_json = out_dir / 'speech.json'
    sample_json = out_dir / 'sample.json'
    for name in ('sample.json', 'sample.json.tmp', 'speech.json', 'speech.json.tmp',
                 'ASR_CHECKPOINT.json', 'ASR_CHECKPOINT.json.tmp', 'uncertain_review.txt',
                 f'{job}.srt', f'{job}.vtt'):
        check(not (out_dir / name).is_symlink(), 'Linked ASR output')
    params = {
        'model': WHISPER_MODEL.name,
        'language': language,
        'prompt': prompt,
        'start': start,
        'duration': duration,
        'segment_sec': segment_sec,
    }
    if fast:
        params['fast'] = True
        params['audio_version'] = 2 if one_second else 1
    params['parser_version'] = 3
    sig = json_sha256({'source': fp, 'params': params})

    cached_result = None
    if not force and speech_json.is_file():
        try:
            prev = json.loads(speech_json.read_text(encoding='utf-8'))
            if prev.get('cache_signature') == sig:
                cached_result = prev
                print(f'Reusing cached ASR transcript: {speech_json}', flush=True)
        except (json.JSONDecodeError, OSError):
            pass

    if cached_result is None and sample and not force and sample_json.is_file():
        try:
            prev = json.loads(sample_json.read_text(encoding='utf-8'))
            if prev.get('partial') and prev.get('cache_signature') == sig:
                if prev.get('sample_elapsed_seconds'):
                    return sample_summary(sample_json, prev)
        except (json.JSONDecodeError, OSError):
            pass

    if cached_result is None:
        import tempfile
        temp_asr.mkdir(parents=True,exist_ok=True)
        temp_asr = Path(tempfile.mkdtemp(dir=temp_asr,prefix='work_'))
        full_wav = track if story else temp_asr / 'full_16k.wav'
        if not story:
            _extract_wav(src, full_wav, start=start, duration=duration)
        silences, total_dur = _detect_silences(full_wav)
        silence_total = sum(s1 - s0 for s0, s1 in silences)
        speech_est = max(0.0, total_dur - silence_total)

        ckpt_path = out_dir / 'ASR_CHECKPOINT.json'
        ckpt = {}
        if not force and ckpt_path.is_file():
            try:
                loaded = json.loads(ckpt_path.read_text(encoding='utf-8'))
                if loaded.get('cache_signature') == sig:
                    ckpt = loaded
            except (json.JSONDecodeError, OSError):
                pass
        ckpt.setdefault('cache_signature', sig)
        ckpt.setdefault('segments', {})

        all_kept = []
        all_dropped = []
        detected_langs = []

        audio, decode_sec, jumps, gaps = full_wav, total_dur, [], silences
        batches = None
        if one_second:
            batches = speech_audio.second_batches(total_dur, silences)
            decode_sec = sum(b-a for batch in batches for a, b in batch)
        elif fast and speech_est >= .25:
            audio, decode_sec, jumps, gaps = speech_audio.pack_pauses(full_wav, silences, temp_asr)
        skip_asr = not batches if one_second else speech_est < .25
        if skip_asr:
            print('Silence-only audio detected; skipping Whisper to prevent hallucinations.', flush=True)
        else:
            if one_second:
                windows = []
                cursor = 0.
                for batch in batches:
                    stop = cursor + sum(b-a for a, b in batch)
                    windows.append((cursor, stop))
                    cursor = stop
                print(f'ASR • 1s × {sum(map(len, batches))} • 1 thread', flush=True)
            elif fast:
                windows = speech_audio.fast_windows(decode_sec, gaps, segment_sec)
            else:
                windows = _plan_segments(total_dur, silences, target_sec=segment_sec)
            absolute_silences = [(start + a, start + b) for a, b in silences]
            if fast:
                print(f'ASR • {total_dur:.1f}s → {decode_sec:.1f}s • {len(windows)} ભાગ', flush=True)
            elapsed = completed = 0.
            for idx, (w0, w1) in enumerate(windows[:1] if sample else windows):
                seg_key = f'asr_{idx:03d}'
                if seg_key in ckpt['segments']:
                    rec = ckpt['segments'][seg_key]
                    if rec.get('language'):
                        detected_langs.append(rec['language'])
                    all_kept.extend(rec['kept'])
                    all_dropped.extend(rec['dropped'])
                    continue

                _, safe_threads = check_thermal_ram(min_mem_gib=1.8, min_disk_gib=12.0, out_dir='out', label=f'ASR {seg_key}')
                use_threads = min(threads, safe_threads) if safe_threads == 1 else threads

                seg_wav = temp_asr / f'{seg_key}.wav'
                seg_prefix = temp_asr / f'{seg_key}_out'
                source = '' if story else src.name
                shots = story['shots'] if story else []
                began = time.monotonic()
                if one_second:
                    d_lang, kept, dropped = _decode_seconds(
                        audio, batches[idx], temp_asr, language, prompt, start, absolute_silences, source, shots)
                else:
                    target_wav = audio
                    if len(windows) > 1:
                        _extract_wav(audio, seg_wav, start=w0, duration=(w1 - w0))
                        target_wav = seg_wav
                    wjson = _run_whisper_segment(target_wav, seg_prefix, WHISPER_MODEL, language,
                                                 use_threads, prompt, fast=fast)
                    if fast:
                        speech_audio.restore_times(wjson, w0, w1, jumps)
                    d_lang, kept, dropped = _parse_whisper_segments(
                        wjson, start if fast else start + w0, absolute_silences, source)
                    if fast:
                        speech_audio.annotate(shots, kept + dropped, start, start + total_dur)
                        if d_lang not in ('gu', 'hi', 'en'):
                            for item in kept:
                                item['uncertain'] = True
                seconds = time.monotonic() - began
                if fast:
                    elapsed += seconds
                    completed += w1 - w0
                    eta = elapsed * (decode_sec - w1) / completed
                    print(f'ASR {idx+1}/{len(windows)} • {seconds:.1f}s • અંદાજે બાકી {eta/60:.1f} મિનિટ', flush=True)
                if d_lang:
                    detected_langs.append(d_lang)
                all_kept.extend(kept)
                all_dropped.extend(dropped)

                ckpt['segments'][seg_key] = {'language': d_lang, 'kept': kept, 'dropped': dropped,
                                                'seconds': round(seconds, 3)}
                ckpt['updated_at'] = datetime.datetime.now().isoformat(timespec='seconds')
                ckpt_tmp = ckpt_path.with_suffix('.json.tmp')
                ckpt_tmp.write_text(json.dumps(ckpt, ensure_ascii=False) + '\n', encoding='utf-8')
                ckpt_tmp.replace(ckpt_path)

                for cleanup_p in (seg_wav, Path(f'{seg_prefix}.json')):
                    if cleanup_p.exists():
                        cleanup_p.unlink()

        if audio != full_wav:
            audio.unlink()
        if not story and full_wav.exists():
            full_wav.unlink()
        temp_asr.rmdir()

        uncertain_list = [s for s in all_kept if s.get('uncertain')]
        cached_result = {
            'cache_signature': sig,
            'source': fp,
            'params': params,
            'detected_language': detected_langs[0] if detected_langs else ('silence' if skip_asr else language),
            'audio_duration': round(total_dur, 3),
            'estimated_speech_duration': round(speech_est, 3),
            'segment_count': len(all_kept),
            'uncertain_count': len(uncertain_list),
            'filtered_hallucination_count': len(all_dropped),
            'segments': all_kept,
            'filtered_hallucinations': all_dropped,
        }
        if one_second:
            cached_result['active_seconds_count'] = sum(map(len, batches))
        if fast:
            cached_result['decode_seconds'] = round(0 if skip_asr else decode_sec, 3)
            if sample and not skip_asr and len(windows) > 1:
                first_seconds = ckpt['segments']['asr_000']['seconds']
                cached_result.update(partial=True, sample_seconds=windows[0][1],
                                     sample_elapsed_seconds=first_seconds)
                tmp_sample = sample_json.with_suffix('.json.tmp')
                tmp_sample.write_text(json.dumps(cached_result, ensure_ascii=False), encoding='utf-8')
                tmp_sample.replace(sample_json)
                return sample_summary(sample_json, cached_result)
        tmp_js = speech_json.with_suffix('.json.tmp')
        tmp_js.write_text(json.dumps(cached_result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        tmp_js.replace(speech_json)

    final_segments = cached_result['segments']
    if sync_job:
        final_segments = sync_segments_to_job(cached_result, sync_job, extra_speech_paths=extra_speech, auto_discover=True)

    srt_out = out_dir / f'{job}.srt'
    vtt_out = out_dir / f'{job}.vtt'
    write_caption_files(final_segments, srt_out, vtt_out, mark_uncertain=mark_uncertain)

    uncertain_note = out_dir / 'uncertain_review.txt'
    u_lines = [
        f"{s['start']:.2f}s -> {s['end']:.2f}s (conf={s.get('confidence',0):.2f}): {s['text']}"
        for s in final_segments if s.get('uncertain')
    ]
    for item in cached_result.get('filtered_hallucinations',[]):
        if item['reason'] in ('repeated_token_loop','incomplete_unicode','excessive_words_in_second'):
            u_lines.append(f"{item['start']:.2f}s -> {item['end']:.2f}s omitted ({item['reason']}). Review source audio.")
    uncertain_note.write_text('\n'.join(u_lines) + ('\n' if u_lines else ''), encoding='utf-8')

    if write_jobs:
        target_name = Path(sync_job).stem if sync_job else job
        job_srt = Path('jobs') / f'{target_name}.srt'
        if job_srt.exists() and not overwrite:
            raise ValueError(f'{job_srt} already exists; use --overwrite or a new job name')
        shutil.copy2(srt_out, job_srt)
        print(f'Synced editable SRT copied to {job_srt}', flush=True)

    return {
        'speech_json': str(speech_json),
        'srt': str(srt_out),
        'vtt': str(vtt_out),
        'detected_language': cached_result['detected_language'],
        'segments': len(final_segments),
        'uncertain': len(u_lines),
        'filtered_hallucinations': cached_result['filtered_hallucination_count'],
    }


def main():
    """CLI entrypoint for offline Whisper ASR transcription and caption generation."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('file', nargs='?', help='Filename in media/ or local path')
    ap.add_argument('--job', help='Job folder name under analysis/')
    ap.add_argument('--language', choices=['auto', 'gu', 'hi', 'en'], default='auto')
    ap.add_argument('--prompt', default='', help='Optional initial prompt for mixed Gujarati/Hindi/English terms')
    ap.add_argument('--threads', type=int, default=2, help='Longer windows only. One-second mode always uses one thread.')
    ap.add_argument('--start', type=float, default=0.0)
    ap.add_argument('--duration', type=float, default=None)
    ap.add_argument('--segment-sec', type=float, default=1.0,
                    help='Seconds per input (default 1, use 90 for conventional context)')
    ap.add_argument('--sync-job', help='Optional edit JSON in jobs/ to re-time captions onto cut output')
    ap.add_argument('--extra-speech', nargs='*', default=[], help='Additional analysis/*/speech.json files for multi-source sync')
    ap.add_argument('--segment-srt', action='store_true', help='Draft local SRT/VTT per longform segment from explicit --extra-speech reports')
    ap.add_argument('--sync-only', action='store_true', help='Re-time existing transcripts onto --sync-job without re-running Whisper')
    ap.add_argument('--mark-uncertain', action='store_true', help='Prefix uncertain lines with [?] in SRT/VTT')
    ap.add_argument('--write-jobs', action='store_true', help='Also copy SRT into jobs/<job>.srt')
    ap.add_argument('--overwrite', action='store_true', help='Allow overwriting jobs/<job>.srt when --write-jobs is set')
    ap.add_argument('--fast', action='store_true', help='Low-CPU draft, greedy decode without fallback. Review transcript.')
    ap.add_argument('--sample', action='store_true', help='Checkpoint the first fast window and estimate time')
    ap.add_argument('--force', action='store_true', help='Ignore cached speech.json')
    a = ap.parse_args()
    from scripts.approval import tool
    tool('transcribe')

    with heavy_lock():
        os.nice(10)
        check_thermal_ram(label='transcribe')
        summary = transcribe_media(
            a.file, job_name=a.job, language=a.language, prompt=a.prompt,
            threads=a.threads, start=a.start, duration=a.duration,
            segment_sec=a.segment_sec, sync_job=a.sync_job,
            extra_speech=a.extra_speech, sync_only=a.sync_only,
            mark_uncertain=a.mark_uncertain, write_jobs=a.write_jobs,
            overwrite=a.overwrite, force=a.force, fast=a.fast, segment_srt=a.segment_srt, sample=a.sample,
        )
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Stopped: interrupted by user')
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit('Stopped: ' + str(exc))
