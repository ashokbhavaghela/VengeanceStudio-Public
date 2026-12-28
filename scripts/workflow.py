"""Common render gate. Host isolation is required against arbitrary shell access."""
import json
import os
import sys
import tempfile
from pathlib import Path

from scripts.approval import ask
from scripts.decision_panel import check_open
from scripts.performance import timed
from scripts.skill_plan import route
from scripts import review_checks
from studio import check, file_fingerprint, first, local, probe


def inputs(engine, job, cfg):
    if engine == 'basic':
        for shot in cfg['shots']:
            yield local('media', shot['file'])
        if cfg.get('captions'):
            yield local('jobs', job.stem + '.srt')
    elif engine == 'longform':
        for segment in cfg['segments']:
            yield local('media', segment['file'])
            if segment.get('srt'):
                yield local('jobs', segment['srt'])
    else:
        from scripts.motion_engine import _resolve_asset

        yield local('templates/presets', cfg.get('preset', 'gujarati_social') + '.json')

        def visit(item):
            if isinstance(item, list):
                for child in item:
                    yield from visit(child)
            elif isinstance(item, dict):
                for key, child in item.items():
                    if key == 'preset' and isinstance(child, str):
                        yield local('templates/presets', child + '.json')
                    elif key in ('source', 'source2', 'file', 'image') and isinstance(child, str):
                        yield _resolve_asset(child)
                    elif key == 'transcripts':
                        for path in child:
                            yield _resolve_asset(path)
                    elif key == 'lut' and child:
                        yield local('assets/luts', child)
                    else:
                        yield from visit(child)
        yield from visit(cfg)


class Workflow:
    def __init__(self, job, engine, cfg, mode, **options):
        check(mode in ('preview', 'final1080'), 'Invalid render mode')
        self.folder = Path('analysis') / job.stem
        check(not self.folder.parent.is_symlink() and not self.folder.is_symlink(),
              'Linked workflow directory')
        self.record = self.folder / 'verified_preview.json'
        self.preview = mode == 'preview'
        if not self.preview:
            check(self.record.is_file() and not self.record.is_symlink(),
                  'Render and review a preview before final export')
        self.mode = mode
        self.job = job
        self.needs = ['thumbnail'] + (['audio'] if options.get('loudnorm') else [])
        suggested = route(cfg, self.needs)
        details = engine + '\nસૂચવેલી સ્કિલ — ' + ', '.join(r['skill'] for r in suggested)
        self.step('યોજના તપાસ', 'પસંદ કરેલી આવૃત્તિ અને એન્જિન તપાસીએ જેથી ખોટું કામ ન ખૂલે.', details)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.paths = sorted(set(inputs(engine, job, cfg)))
        for path in self.paths:
            self.step('ઇનપુટ તપાસ', 'સાચી ફાઇલ છે અને વાંચી શકાય છે તે તપાસીએ.', path)
            if path.suffix.lower() not in ('.srt', '.ass', '.json', '.cube', '.vtt'):
                check(probe(path)['streams'], f'Empty input: {path}')
        plan = dict(cfg)
        if engine == 'longform':
            plan.pop('quality', None)
        self.plan = dict(review_version=2, engine=engine, edit=plan, options=options)
        self.review_files = None
        self.snapshot = self.current()
        if not self.preview:
            saved = json.loads(self.record.read_text())
            check(saved['snapshot'] == self.snapshot, 'Edit changed. Make a new preview.')
            preview = Path(saved['path'])
            def validate():
                check(file_fingerprint(preview, True) == saved['verified'],
                      'Preview changed. Make a new preview.')
            validate()
            self.review_files = review_checks.final_review(
                self.folder, saved['verified']['digest'], plan, self.paths)
            self.unchanged()
            self.approve_final(preview)
            validate()
        self.unchanged()

        self.stage = 'planned'
        self.target = None

    @timed('dialog')
    def approve_final(self, preview):
        ask('ફાઇનલ નિકાસ', 'પ્રિવ્યૂ પસંદ હોય તો ફાઇનલ બનાવો. ફેરફાર માટે અટકો અને ચેટમાં જણાવો.',
            f'{self.job.stem} · {self.mode}\nપ્રિવ્યૂ — {preview}')

    def step(self, title, advice, detail=''):
        check_open()
        print(f'{title} · {detail}', file=sys.stderr, flush=True)

    def encode(self, dest):
        check(self.stage == 'planned', 'Review required before encoding')
        self.step('રેન્ડર', 'પસંદ કરેલી આવૃત્તિ અલગ ફાઇલમાં બનાવીએ જેથી મૂળ ફાઇલ સુરક્ષિત રહે.', dest)

        self.target = dest
        self.stage = 'encoding'

    def retry(self):
        check(self.stage == 'encoding', 'No render to retry')
        self.step('ફરી પ્રયાસ', 'હાર્ડવેરથી રેન્ડર નિષ્ફળ ગયું. CPU વડે ફરી પ્રયાસ કરીએ.')

    def qc(self, dest):
        check(self.stage == 'encoding' and self.target == dest, 'Render required before QC')
        self.step('ગુણવત્તા તપાસ', 'સાચવતાં પહેલાં આખી ફાઇલ વાંચીને ચિત્ર અને અવાજનો મેળ તપાસીએ.', dest)

        self.stage = 'checking'

    def chunk_checked(self, dest):
        check(self.plan['engine'] == 'longform' and self.stage == 'checking'
              and self.target == dest, 'Check this chunk first')
        self.stage = 'planned'

    def commit(self, dest):
        check(self.stage == 'checking' and self.target == dest, 'QC required before saving')
        self.step('ફાઇલ સાચવવી', 'ટેક્નિકલ તપાસ પૂર્ણ થઈ છે. આ આવૃત્તિ અલગ સાચવીએ.', dest)
        self.unchanged()
        check_open()
        self.stage = 'saving'

    def current(self):
        planning = review_checks.planning(self.folder, self.plan['edit'], self.needs)
        return dict(plan=self.plan, planning=planning, files={str(p): file_fingerprint(p, True) for p in self.paths})

    def unchanged(self):
        if self.review_files is not None:
            check(review_checks.review_snapshot(self.folder) == self.review_files,
                  'Preview review or social brief changed')
        check(self.current() == self.snapshot, 'Inputs changed during review or render')
        cfg = json.loads(self.job.read_text())
        if self.plan['engine'] == 'longform':
            cfg.pop('quality', None)
        check(cfg == self.plan['edit'], 'Job changed during review or render')

    def verified(self, dest):
        check(self.stage == 'saving' and self.target == dest, 'Save approval required')
        info = probe(dest)
        if not self.preview:
            from studio import LAYOUT_DIMS
            video, audio = first(info, 'video'), first(info, 'audio')
            check(video and audio and (video['width'], video['height']) ==
                  LAYOUT_DIMS[self.plan['edit'].get('layout', 'vertical')] and video['codec_name'] == 'h264'
                  and audio['codec_name'] == 'aac', 'Final layout or streams failed verification')
            self.stage = 'done'
            return
        check(first(info, 'video') and first(info, 'audio') and float(info['format']['duration']) > 0,
              'Invalid preview')
        data = dict(snapshot=self.snapshot, path=str(dest), verified=file_fingerprint(dest, True))
        with tempfile.NamedTemporaryFile(mode='w', dir=self.folder, delete=False) as tmp:
            json.dump(data, tmp)
        os.replace(tmp.name, self.record)
        self.stage = 'done'
