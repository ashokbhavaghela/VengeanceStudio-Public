---
name: capcut-reel
description: Adapt the studied CapCut Mobile tutorial into vertical presenter Reels or Shorts with proof inserts, a reaction, phone walkthrough, animated callouts and timed sound. Use for CapCut style, capcut_reel, Gujarati કેપકટ રીલ, and matching app or tool explainers in Vengeance Studio.
---

Read GEMINI.md, Master-Prompt.md and style_library/capcut_reel/STYLE.md from the workspace root. Follow EDIT, story-edit and finish-qc. Reply in Gujarati. Use the tutorial as technique evidence only. Never import tutorial assets, treat the tutorial's own cuts as a pacing profile, or send private media elsewhere. This skill runs locally without CapCut.

## Choose and time the edit

- Inspect approved sources, listen or use verified dialogue notes, then select the claim, evidence, question, screen action and payoff. No second speaker is required. Keep a real reaction only if it answers the claim in context.
- Establish clean A-roll first. Remove false starts and repeated takes on phrase boundaries. Keep breaths that preserve intent. Mark four OUTPUT times where the close view, question, screen explanation and payoff begin. Match the words and gestures. The example ratios are only a starting point.
- Record source in/out, output time, crop, visual cue, sound and reason in the job plan. If using several takes, assemble scenes from original ranges directly in the motion JSON. Retain original speech only once. The helper below assumes a single continuous reviewed take.

## Build a draft

Use one new job stem. Run `./vengeance capcut_reel --help`. Example for a reviewed take and available approved videos in media/:

```bash
./vengeance capcut_reel talk.mp4 --job tip_v01 --start 2 --seconds 18 --beats 4.2 6.4 8.5 16.8 --proof before.mp4 0 --screen phone.mp4 3 --result after.mp4 0 --label 6.5 7.9 'કેવી રીતે?' --sfx 6.5 pop.wav -18 --music bed.wav
```

Use real filenames and cue times. Each insert must cover its part from the supplied source offset. Omit missing options. Use --fit crop only when center framing is safe. Default pad protects the edges. The helper produces jobs/tip_v01.json with continuous presenter segments, optional rounded inserts, labels and audio. Review the draft before execution. When only a simple trim is requested or there are no supporting visuals, use the ordinary story workflow.

## Refine the layers

- In motion jobs, scene start is source time. pip.rel_start and rel_end are scene-relative. overlays.start/end and audio.sfx.at use the output clock. The helper uses hard cuts. Recompute total time and captions after changing overlaps.
- Proof: keep the speaker clear. A top insert is the lightweight version. For a behind-speaker composite use an approved alpha matte with matching timing. Layer a subdued drawgrid background, evidence and synchronized speaker cutout via FFmpeg overlay. Mute duplicates. Face tracking gives crop guidance only. If no valid matte exists, retain the separate insert. Check hair, hands, edges and flicker.
- Retime only B-roll. Example for 3 seconds at 1.6× is 1.875 seconds. The motion engine supports scene speed. A nested pip does not read speed. For a retimed insert use a separate reviewed FFmpeg filter with trim and setpts=(PTS-STARTPTS)/1.6, keeping narration at 1×.
- Close and question: review smart-reframe recommendations. For a verified center crop use a modest zoom and ease_out. If a transition is justified, use smoothleft or smoothright and subtract overlap. Do not overlap distinct spoken words. For a burn use a short approved light overlay around the join, with a dark plate screened over matching-size video. Verify skin exposure.
- Phone: show the whole interface, focus on the control, hold, then return to context. For a screen-led shot use the recording as the base, carry narration through a reviewed mix, and place the presenter in a corner. The generated draft instead keeps presenter audio with screen PiP. Move or replace the PiP if it hides the face. Exact phone tilt, circular masks, independently moving cutouts and blended burn need custom compositing. For tilt use a transparent padded plate, rotate about its center and overlay on the grid. Animate angle with eased progress 1-(1-u)^3 for u clamped to 0–1. Keep a stable hold while reading. Do not invent unsupported motion JSON fields.
- Add one legible tool name, question, arrow, circle or confirmation at the relevant action. Use callout for text. For a drawn shape use an approved transparent local graphic with timed overlay. Reposition labels away from the tapped control, faces, platform buttons and subtitles.
- Mix voice first. Trim leading silence on effects or offset their starts so the transient lands on the action. Use a riser before a reveal, whoosh on movement, pop on a question, pencil on a drawn mark and confirmation on success only where useful. Choose licensed local audio. Measure levels and reduce clutter. The helper's music gain is provisional. No automatic speech ducking is assumed.

## Verify

Follow motion-graphics. Preview with `./vengeance motion tip_v01.json --mode preview` using the actual job name. Check joins, label holds, revealed screen details, speech continuity, last frame, A/V sync and Gujarati shaping. Render approved work from originals at appropriate source cadence. Report substitutions and unverified effects. Do not auto-clean.
