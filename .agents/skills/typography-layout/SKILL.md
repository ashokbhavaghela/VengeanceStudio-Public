---
name: typography-layout
description: Design readable Gujarati, Hindi or English titles, captions, lower thirds and tutorial layouts for Vengeance Studio. Use for text hierarchy, line breaks, placement, contrast or speaker inset collisions. Delegate transcription to auto-captions.
---
Read the typography examples in style_library/editing_course_2026/STYLE.md. Ask about one text or layout choice at a time per Master-Prompt.md §૦.૧.

1. Assign one role per element. The headline names the idea, a label points at a control, captions carry speech. Avoid repeating the same sentence three times. On a demo keep the tapped control and the face clear. Move a label before shrinking it.
2. Use the selected templates/presets/*.json typography, colors and spacing. Start with Noto Sans Gujarati for Gujarati and Noto Sans Devanagari for Hindi. Use weight and size for hierarchy. Align related lines to a common edge. Wrap at phrase boundaries, preserve vowel signs and conjuncts, and avoid letter spacing within Indic words. A decorative face needs a short, legible title and actual glyph support.
3. Route dialogue to auto-captions and generated labels to motion-graphics. Inspect the first frame, longest line, brightest background and exit at phone size. If a line is too fast, extend the hold or split at a speech boundary. Do not silently rewrite quotations. Never hide a warning or result with an inset.
4. Save the approved wording, output interval and placement in the job plan. Recheck after every crop or timing change and hand off to finish-qc. Use ./vengeance caption_fx --help or ./vengeance gfx_render --help for supported fields.
