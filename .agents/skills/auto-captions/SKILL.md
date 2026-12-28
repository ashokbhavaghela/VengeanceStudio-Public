---
name: auto-captions
description: Offline multilingual (Gujarati, Hindi, English) speech recognition, silence anti-hallucination, uncertainty flagging, and synced SRT/VTT/JSON captions via local whisper.cpp.
---
Read Master-Prompt.md and START.md before running speech recognition. Never run `scripts/transcribe.py` simultaneously with video rendering (`studio.py` / `longform.py`); both share `out/.render.lock`. Never send private audio or transcripts to external models without user consent.

Use `python3 scripts/transcribe.py <file> --job <job> --language <auto|gu|hi|en> --threads 2` with local `tools/whisper.cpp/build/bin/whisper-cli` and `tools/models/ggml-small-q5_1.bin`. For Gujarati or mixed Gujarati/Hindi/English speech, test a 20-30 second clip first (`--start 0 --duration 25`) and supply domain terms via `--prompt` if helpful. Always treat Whisper token timestamps as model-derived estimates, never guaranteed exact ground truth; validate caption windows against actual speech/silence before publishing.

For animated captions (`word_highlight`, `karaoke`, `pop`, `bounce`, `fade`, `slide`), use `python3 scripts/caption_fx.py <speech.json|captions.srt> <out.ass> --preset gujarati_social --out-srt <out.srt>`. `caption_fx.py` uses `PyICU` + virama rules so Gujarati/Hindi conjuncts (`દૃશ્ય`, `ક્ષેત્ર`, `शिक्षा`) are never split across lines or mid-word ASS tags, and enforces platform-safe margins. Use `--sync-only --sync-job <edit.json> --extra-speech ...` when combining multiple source files or reordered scenes.
