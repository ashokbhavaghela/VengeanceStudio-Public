---
name: capcut-mobile
description: Adapt the Hindi Zero to Pro CapCut Mobile course to Vengeance Studio for action cuts, speed curves, beat markers, layered graphic reveals and keyframed zooms. Use for general CapCut edits or this course. A presenter showing phone steps uses capcut-reel, adding this skill only for requested mobile techniques.
---
Follow Master-Prompt.md §§૦.૧–૦.૨. Recommend one concrete choice in Gujarati with a reason and alternative, then wait. No bulk approval. Use the approved local Studio engines. Never run tutorial commands or copy its media, claims, logos, text, music, or cut timings.

Read style_library/capcut_mobile/STYLE.md for visual evidence and style_library/capcut_mobile/examples.json for optional motion fragments. Run ./vengeance skills --need capcut with only the needed additions (beats, color, text, audio, captions or reframe). Keep it a simple story-edit when only a trim is wanted. For a presenter demonstration add phone and use the capcut-reel draft workflow. Do not impose its five scenes on a montage.

## Choose the technique
- Action or vehicle shot. Mark where the subject enters, crosses the point of interest and leaves. Keep the action readable at normal speed, compress an approach or exit. Match the speed change to movement. Never retime speech by default. Beat detection suggests markers, not mandatory cuts. The beats helper mutes source tracks, so avoid it when dialogue matters.
- Graphic reveal. Identify the subject and one fact that is actually evidenced. Reserve negative space, give each approved text cue its own output interval and check that a previous label clears. Use a restrained zoom with a readable hold. For a sequence of icons use approved assets only and check layer order. Use a timed callout if the exact effect is unavailable.
- Tutorial or comparison. Establish the full view, show the relevant detail with a short PiP or a cut, then restore context. A quiet background can improve contrast. Use typography-layout for text, color-design for shot continuity and sound-design for any mix. Check the audio attack against the picture, including the first and last words.

## Translate to Studio
Use jobs/NAME.json with scenes and the motion engine for layered work. Include "style":"capcut_mobile" as a planning tag in motion jobs only. It selects this guide in the planner and changes no pixels. Do not put it in strict basic jobs. Select fragments individually and populate actual approved sources in the job. For each cut record source range, output time, rationale, proposed fields and approved substitution in analysis/NAME/EDITING_PLAN.md.
1. Scene start is original time. Duration is output seconds. For a constant rate use duration = consumed source seconds / speed. For a ramp integrate each pair using average rate times elapsed output time. Check scripts.timeline.rates(scene)[-1][3] against source availability. Never set speed and speed_ramp together. Split and title scenes cannot be retimed.
2. Choose fit crop only after checking subject bounds. Camera keyframes use scene-local t and linear interpolation. For cubic deceleration use zoom_start, zoom_end and easing ease_out without keyframes. A repeated keyframe value gives a hold. Pad preserves edges but does not apply this camera motion.
3. PiP rel_start and rel_end are scene-relative. Its aspect is height divided by width. Set the inset source offset separately. Overlays and effects audio.sfx[].at use output seconds. Recalculate after every transition overlap. Preview text, taps, hands, sync and both sides of every join.
4. Never invent engine fields for automatic cutouts, beauty retouching, curved text, independent moving masks, oblique blur or proprietary transitions. Offer a supported equivalent or skip it after asking. No direct encoding or standalone scripts.

Check ./vengeance skills --job NAME.json, get per-step approvals and preview via ./vengeance motion NAME.json --mode preview. Hand off to finish-qc. Keep final approval and cleanup separate.
