---
name: motion-graphics
description: Data-driven JSON timeline rendering for animated titles, lower thirds, callouts, counters, progress bars, cubic camera zoom/pan, transitions, PiP, split-screen, and 9 reusable style presets.
---
Read Master-Prompt.md and START.md. Use `python3 scripts/motion_engine.py <job_mg.json> --mode preview|final720|final1080` so heavy tasks share `out/.render.lock` and monitor RAM, swap, and CPU temperature.

Workflow:
1. Choose or customize a preset from `templates/presets/` (`minimal_professional`, `cinematic`, `educational`, `podcast`, `gaming`, `product_advertisement`, `documentary`, `gujarati_social`, `high_energy_short`) via `scripts/presets.py`.
2. Author a reusable JSON timeline (`jobs/<name>_mg.json`) with validated scene durations, transition overlaps (`transition_in` automatically pairs `xfade` + `acrossfade`), cubic/ease-out camera keyframes, `blur_pad`/`split_v`/`split_h`/`pip`/`broll` compositing, cached `PangoCairo` RGBA overlays (`scripts/gfx_render.py`), and animated captions (`scripts/caption_fx.py`).
3. Render `preview` (`360p`) first, inspect representative frames from every scene (checking Gujarati/Hindi conjuncts, safe margins, and overlays), then render `final1080` from original sources.
4. Never load full videos into RAM or run frame-by-frame Python loops over full-resolution frames; keep reusable sprites cached under `assets/generated/`.
