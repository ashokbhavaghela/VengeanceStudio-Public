---
name: smart-reframe
description: Local OpenCV YuNet face detection, multi-person framing, and deadband-smoothed vertical reframing recommendations integrated with studio.py and longform.py.
---
Read Master-Prompt.md and story-edit/SKILL.md. Use `python3 scripts/analyze_video.py <file> --job <job> --layout vertical [--write-draft-job]` inside the isolated `.venv/` (uses official `tools/models/face_detection_yunet_2023mar.onnx` on lightweight `proxies/` footage and releases memory immediately afterward).

Review `analysis/<job>/reframing.json` before rendering:
- Single speaker: recommends smoothed `crop` (`x`, `y`) with deadband hysteresis so micro-jitter is avoided and shots only split when framing shifts meaningfully (`>= 12%` across `>= 1.5s`).
- Multi-person shots: crops only if all prominent faces fit comfortably inside the target aspect ratio with edge clearance; otherwise automatically recommends `fit: "pad"` (`multi_person_wide_preserve_original`) so no face is sliced.
- Low confidence or no faces detected: preserves original framing (`fit: "pad"`) and marks `uncertain: true`.
Never overwrite existing `jobs/` files; inspect any generated draft with `scout.py` or `studio.py preview` before `final1080`.
