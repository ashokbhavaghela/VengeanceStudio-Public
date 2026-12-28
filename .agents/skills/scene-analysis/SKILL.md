---
name: scene-analysis
description: Proxy-first local shot boundary detection (PySceneDetect + FFmpeg scdet fallback) and FFmpeg silence, pause, black, freeze, and loudness diagnostics cached in JSON.
---
Read Master-Prompt.md before running analysis. Never analyze 4K originals directly when a lightweight 15 fps `<=640px` proxy can be used; never upload full videos or private frames to AI context.

Run `python3 scripts/analyze_av.py <file> --job <job> [--pause-min 0.8] [--with-scdet]` for zero-overhead FFmpeg inspection (`ebur128` loudness, `silencedetect` unwanted pauses, `blackdetect`, `freezedetect`, and optional `scdet`). Run `python3 scripts/analyze_video.py <file> --job <job> [--detector auto|adaptive|content|scdet]` (runs cleanly in `.venv/`) to auto-generate or reuse a cached proxy in `proxies/` and store reusable shot boundaries in `analysis/<job>/scenes.json`. Results are fingerprint-cached; unchanged files reuse cached JSONs automatically. Use detected pauses and scene boundaries to guide `story-edit` shot selection and `longform.py` segment boundaries rather than blindly cutting every detected cut or pause.
