---
name: sound-design
description: Plan dialogue clarity, music, beat cuts, sync, noise reduction, ducking and timed sound effects for a Vengeance Studio edit. Use when mixing or repairing audio, including two-camera audio. Leave unchanged tracks alone.
---
Use Master-Prompt.md §૦.૧ and the audio notes in style_library/editing_course_2026/STYLE.md. The commands below are Studio implementation choices. Get a separate decision for each proposed change. Use approved local assets only.

1. Identify the primary voice. Compare a quiet word, loud phrase and gap. Use ./vengeance audio_prep measure INPUT for loudness, peak and silence. A gap may be intentional. For two cameras use ./vengeance sync --help and check lips near the first and last line. Avoid doubling the voice.
2. If persistent noise masks speech, audition a short approved sample before processing a full take. Inspect ./vengeance audio_prep clean --help. Keep a separate versioned output, compare at matched loudness and reject metallic speech or clipped consonants. A processed audio file is not a replacement video source.
3. Place music below speech. In a motion job use audio.music with file, volume_db and fades. For each audio.sfx entry set file, at in output seconds and volume_db. Align the audible attack to the gesture. Keep a joke's pause clean if a sound would give it away. A static gain is not ducking. For a separate reviewed mix use ./vengeance audio_prep duck --help and check that the renderer can carry it without doubled speech. For beat montages preview the suggested cuts from ./vengeance beats --help before accepting them.
4. Check the mixed preview for masking, pumping, abrupt fades, phase and last-word sync. Record before/after measurements, asset permission and any unverified listening in EDITING_PLAN.md. Send the final checks to finish-qc.
