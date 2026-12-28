---
name: editing-foundations
description: Master Editing Skill for local Vengeance Studio video requests. Coordinate LEARN, PROMPT, EDIT, CHANGE and FINAL from reviewed footage and the brief. Exclude standalone cleanup and unrelated tasks.
---
# Master Editing Skill

Use Gujarati. Follow AGENTS.md, GEMINI.md and Master-Prompt.md §૦.૧–૦.૨. Keep one user-facing editing workflow. Choose specialist guides internally. Never require users to choose a skill, style or tags. Explain actual editing decisions in plain language.

## Choose the requested stage

- LEARN — use reference-style and START.md LEARN 2.0. Compare reviewed examples by purpose and method. Merge evidence for an existing method or add a distinct reusable card in style_library/EDITING_SKILLS.json. Validate the library and test matching and exclusions. Stop after reporting learning.
- PROMPT — follow PROMPT.md first. Use the scene decisions below in the reviewed shots. Return the verified block and link, then stop.
- EDIT or CHANGE — use the scene decisions below. For CHANGE use a new version, preserve unaffected choices and verify changed intervals. Before drafting and again with --job run ./vengeance skills --need base thumbnail plus applicable needs and identical reviewed --moment arguments. Save --evidence per project rules. Read selected guides and apply the chosen techniques to the job. Check the result against each card and finish-qc. Show the verified preview and wait.
- SUGGEST — use SUGGEST.md without changing the edit. FINAL — use the verified version, social checks, single user-operated desktop review, final1080 verification and delivery rules. Never replan an approved preview at export or assume cleanup consent.

## One decision per editing choice

Read the current shared cards, including requires, avoid, needs and check. Use verified source intervals, not output times. Tag observed facts internally. Carry user exclusions into every affected interval. Use the same facts for PROMPT and planning. Split intervals if the subject or intent changes. Both use scripts.techniques.match_moments. Treat timing-only suggestions as hypotheses.

For example, a silent comic glance may support comic_context,reaction_pause,sound_space,expression_change,detail_visible. Add silence_required to preserve meaningful silence. For visible comic contact followed by movement consider comic_context,impact,follow_through,clear_view. Add sound_space only where verified. A quiet serious look must not inherit comedy effects. Use no_sfx, no_zoom or no_text where requested. Choose at most one zoom per moment and keep sound independent. Keep the natural performance if an effect adds nothing. With insufficient evidence use a simple cut or hold. Never transfer a reference asset by default.

Consult style_library/editing_course_2026/STYLE.md for course techniques when relevant.

## Before cutting
Use supplied intent first. Ask only for a material unresolved decision with a recommendation, reason and alternative. Identify the viewer, what must be understood or felt, platform, promised outcome and what must stay intact. Pick a format by purpose.

- Comedy or reaction. Protect the prop, eyeline, anticipation and real reaction. Try removing repeated setup before shortening the delay that makes the reveal work.
- Explanation or phone demo. Put the claim beside evidence, leave one action legible at a time, then show the result. Route real phone steps to capcut-reel. An ordinary talk needs no invented insert.
- Interview or long story. Preserve qualifying phrases and speaker identity. Mark chapter changes by question, argument or demonstration. For paired cameras check sync and drift at both ends. Split long material on complete ideas.
- Product or music montage. Map each claim to a real detail shot. Use beats for visual accents only after the action is intelligible. Keep a clean hold for the last result.

## Rough cut and revision
1. Use story-edit with the approved sources. Separate source in/out from output times. In analysis/NAME/EDITING_PLAN.md record each proposed cut with the retained idea, reason for that precise boundary, alternative and approval status. Use source metadata, selected frames or verified dialogue as evidence.
2. Ask whether the opening promises what the final shot delivers. Remove mistakes and repeated takes, then check adjacent words, hand movement, eye direction and sound tails. Compare one uncertain join with a version holding the reaction longer. Keep silence when it carries meaning.
3. Review five questions separately. Does each cut remove waste? Is there enough time to understand the action? Does shot order explain cause and result? Can speech be understood? Does each visual cue guide attention? Skip unneeded effects.
4. After cut changes recalculate output times, including transitions and speed. Recheck captions, music cues, faces and graphics. Use basic for compatible simple shots, longform for compatible segments, motion for layers or grading. Preserve the preview, human review and finish-qc gates. Never use the course's running time as a cut template.
