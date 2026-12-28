"""Style preset loader and validator for Phase 4 motion graphics and animated captions."""
import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRESETS_DIR = ROOT / 'templates' / 'presets'

REQUIRED_SECTIONS = {'name', 'typography', 'colors', 'animation_intensity', 'timing', 'transitions', 'spacing'}


def list_presets():
    """Return sorted list of available style preset names."""
    if not PRESETS_DIR.is_dir():
        return []
    return sorted(p.stem for p in PRESETS_DIR.glob('*.json'))


def _deep_merge(base, overrides):
    """Recursively merge override keys onto a deep copy of base dict."""
    out = copy.deepcopy(base)
    for k, v in (overrides or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_preset(name='gujarati_social', overrides=None):
    """Load and validate a named JSON style preset with optional field overrides."""
    path = PRESETS_DIR / f'{name}.json'
    if not path.is_file():
        avail = ', '.join(list_presets())
        raise ValueError(f'Unknown preset "{name}". Available: {avail}')
    data = json.loads(path.read_text(encoding='utf-8'))
    missing = REQUIRED_SECTIONS - set(data.keys())
    if missing:
        raise ValueError(f'Preset {name} missing sections: {sorted(missing)}')
    return _deep_merge(data, overrides) if overrides else data
