#!/usr/bin/env python3
"""Manage VengeanceStudio meme and SFX libraries with duplicate prevention."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CONFIG = {
    'memes': {
        'dir': ROOT / 'assets' / 'memes',
        'catalog': ROOT / 'assets' / 'memes_catalog.json',
        'path_key': 'source',
        'exts': {'.mp4', '.mov', '.mkv', '.webm'},
        'prefix': 'M4',
        'extra_tag': 'meme',
    },
    'sfx': {
        'dir': ROOT / 'assets' / 'sfx',
        'catalog': ROOT / 'assets' / 'sfx_catalog.json',
        'path_key': 'file',
        'exts': {'.wav', '.mp3', '.ogg', '.m4a', '.flac'},
        'prefix': 'S4',
        'extra_tag': 'sfx',
    },
}


def file_sha256(path: Path) -> str:
    """Return SHA-256 hex digest of a regular file."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def probe_duration(path: Path):
    """Return media duration in seconds using ffprobe, or None on failure."""
    res = subprocess.run(
        [
            'ffprobe', '-v', 'error',
            '-show_entries', 'format=duration',
            '-of', 'default=nw=1:nk=1', str(path),
        ],
        capture_output=True,
        text=True,
    )
    try:
        return round(float(res.stdout.strip()), 2)
    except ValueError:
        return None


def norm_title(stem: str) -> str:
    """Normalize a filename stem for near-duplicate name checks."""
    cleaned = re.sub(r'^[MS]\d+-\d+\s*', '', stem, flags=re.I)
    return ' '.join(re.findall(r'[a-z0-9]+', cleaned.lower()))


def next_id(catalog: list, prefix: str) -> str:
    """Return next sequential ID such as M4-001 or S4-001."""
    max_num = 0
    pat = re.compile(rf'^{re.escape(prefix)}-(\d+)$', re.I)
    for item in catalog:
        m = pat.match(str(item.get('id', '')))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f'{prefix}-{max_num + 1:03d}'


def make_tags(code: str, title: str, extra: str) -> list:
    """Build deduplicated lowercase search tags from ID and title."""
    words = re.findall(r'[A-Za-z0-9]+', title.lower())
    tags = []
    for t in [title.lower(), *words, code.lower(), extra]:
        if t and t not in tags:
            tags.append(t)
    return tags


def load_catalog(kind: str) -> list:
    """Load catalog JSON list for memes or sfx."""
    cat_path = CONFIG[kind]['catalog']
    if not cat_path.exists():
        return []
    return json.loads(cat_path.read_text(encoding='utf-8'))


def save_catalog(kind: str, data: list) -> None:
    """Save catalog JSON list cleanly."""
    cat_path = CONFIG[kind]['catalog']
    cat_path.parent.mkdir(parents=True, exist_ok=True)
    cat_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + '\n',
        encoding='utf-8',
    )


def import_assets(kind: str, source: Path, move: bool = False, dry_run: bool = False) -> None:
    """Import unique memes or SFX from a file or folder, skipping duplicates."""
    cfg = CONFIG[kind]
    cfg['dir'].mkdir(parents=True, exist_ok=True)
    catalog = load_catalog(kind)

    seen_sha = {item['sha256']: item for item in catalog if item.get('sha256')}
    seen_names = {
        (norm_title(item.get('name', '')), item.get('duration')): item
        for item in catalog
        if item.get('name')
    }

    if source.is_file():
        candidates = [source]
    elif source.is_dir():
        candidates = sorted(p for p in source.rglob('*') if p.is_file())
    else:
        raise SystemExit(f'Source not found: {source}')

    added, skipped_dup, skipped_ext = 0, 0, 0
    for src in candidates:
        if src.is_symlink() or src.suffix.lower() not in cfg['exts']:
            skipped_ext += 1
            continue

        sha = file_sha256(src)
        if sha in seen_sha:
            print(f'SKIP (exact duplicate of {seen_sha[sha]["id"]}): {src.name}')
            skipped_dup += 1
            continue

        dur = probe_duration(src)
        nt = norm_title(src.stem)
        if (nt, dur) in seen_names:
            print(f'SKIP (same name+duration as {seen_names[(nt, dur)]["id"]}): {src.name}')
            skipped_dup += 1
            continue

        m = re.match(r'^([MS]\d+-\d+)\s+(.+)$', src.stem, flags=re.I)
        if m:
            code, title = m.group(1).upper(), m.group(2).strip()
        else:
            code = next_id(catalog, cfg['prefix'])
            title = re.sub(r'[_-]+', ' ', src.stem).strip() or code

        dest_name = f'{code} {title}{src.suffix.lower()}'
        dest = cfg['dir'] / dest_name
        while dest.exists():
            code = next_id(catalog, cfg['prefix'])
            dest_name = f'{code} {title}{src.suffix.lower()}'
            dest = cfg['dir'] / dest_name

        rel_path = dest.relative_to(ROOT).as_posix()
        entry = {
            cfg['path_key']: rel_path,
            'id': code,
            'name': title,
            'tags': make_tags(code, title, cfg['extra_tag']),
            'sha256': sha,
            'duration': dur,
        }

        if dry_run:
            print(f'WOULD ADD -> {rel_path} ({dur}s)')
        else:
            if move:
                shutil.move(str(src), str(dest))
            else:
                shutil.copy2(str(src), str(dest))
            catalog.append(entry)
            seen_sha[sha] = entry
            seen_names[(nt, dur)] = entry
            print(f'ADDED -> {rel_path} ({dur}s)')
        added += 1

    if not dry_run and added:
        save_catalog(kind, catalog)
    print(f'Done ({kind}): added={added}, skipped_duplicates={skipped_dup}, ignored_other={skipped_ext}')


def check_duplicates(kind: str) -> None:
    """Scan existing catalog for exact SHA-256 or normalized name+duration duplicates."""
    catalog = load_catalog(kind)
    seen_sha = {}
    dups = 0
    for item in catalog:
        sha = item.get('sha256')
        if not sha:
            continue
        if sha in seen_sha:
            print(f'DUP [{kind}]: {seen_sha[sha]["id"]} == {item["id"]} ({item.get("name")})')
            dups += 1
        else:
            seen_sha[sha] = item
    print(f'{kind}: {len(catalog)} entries checked, {dups} exact duplicates found.')


def search_catalog(query: str, kind: str = 'all') -> None:
    """Search memes and/or SFX catalogs by keyword."""
    q = query.casefold().strip()
    kinds = ['memes', 'sfx'] if kind == 'all' else [kind]
    for k in kinds:
        for item in load_catalog(k):
            haystack = ' '.join([
                item.get('id', ''),
                item.get('name', ''),
                item.get('description', ''),
                item.get('dialogue', ''),
                item.get('mood', ''),
                ' '.join(item.get('tags', [])),
            ]).casefold()
            if q in haystack:
                path = item.get(CONFIG[k]['path_key'], '')
                dur = item.get('duration', '?')
                print(f'[{k}] {item["id"]} | {item["name"]} ({dur}s) -> {path}')


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)

    imp = sub.add_parser('import', help='Import unique memes or SFX into assets/')
    imp.add_argument('kind', choices=['memes', 'sfx'])
    imp.add_argument('source', help='Folder or file to import')
    imp.add_argument('--move', action='store_true', help='Move files instead of copying')
    imp.add_argument('--dry-run', action='store_true', help='Preview without modifying files')

    dd = sub.add_parser('dedupe', help='Check for duplicates in catalogs')
    dd.add_argument('kind', choices=['memes', 'sfx', 'all'], default='all', nargs='?')

    sr = sub.add_parser('search', help='Search memes and SFX catalogs')
    sr.add_argument('query', help='Keyword, mood, or ID to search')
    sr.add_argument('--kind', choices=['memes', 'sfx', 'all'], default='all')

    args = ap.parse_args()
    if args.cmd == 'import':
        import_assets(args.kind, Path(args.source).expanduser().resolve(), move=args.move, dry_run=args.dry_run)
    elif args.cmd == 'dedupe':
        for k in (['memes', 'sfx'] if args.kind == 'all' else [args.kind]):
            check_duplicates(k)
    elif args.cmd == 'search':
        search_catalog(args.query, args.kind)


if __name__ == '__main__':
    main()
