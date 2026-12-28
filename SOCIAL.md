# Story-based social delivery

For every EDIT and CHANGE run the skills planner with thumbnail before drafting and with --job after drafting. Before final review write UTF-8 analysis/<job>/social.json for this version only. All three renderers use the same local pack builder after successful final verification. Keep the brief outside the render job. No upload, API, posting or additional consent for local drafting. Do not regenerate existing exports.

## Required before final review

Follow Master-Prompt.md for the two planner records and preview_qc.json. Copy verified_preview.json's verified.digest into social.json as preview_digest. Require the reviewed story, script (including confirmed silence) and at least one usable retained frame before opening the final dialog. The digest stays local. Missing evidence blocks delivery. The diagnostic empty-folder behavior below applies only to incomplete builds. Verify the master prompt, selected PNGs and dimensions before the cleanup summary.

## Editorial brief

Read the approved edit, actual source evidence and script. Fill these string fields with specific facts in the content language. Omit unknowns and report gaps. Never include private paths, internal notes or unverified quotations.

- topic and story — central premise and full chronological story including the ending for the AI's private context.
- script — verified dialogue in order with speaker labels, line breaks and times where available. For silent content explicitly say there is no dialogue. Use permitted transcripts or captions. Preserve spoken wording. Never guess missing lines.
- characters, hook, twist, payoff — roles, the opening promise, the turn and how it lands. Distinguish screen text from spoken words.
- language and audience — spoken language and preferred output language. Default to Hindi and Hinglish for Indian audiences unless the user specifies otherwise.
- tone, editing, sound — emotion, shot rhythm, visual style, key audio cues and pauses.
- direction — thumbnail clue, expression, setting and color ideas grounded in the video.
- tags — optional array of search seeds.
- moments — ordered array described below. Do not draft separate platform files.

## Editorial selection

Map Hook, Expression, Twist, Reaction and Curiosity to real script beats. Review small local samples from retained footage before final. Prefer distinct, expressive, sharp frames with open eyes, clear edges and no baked-in banners or watermarks. Put the strongest truthful cover first, regardless of role. Include a few alternates if useful, at most 12 candidates. Only list moments actually reviewed. Update for every revision. Example of a single moment:

    {"file":"take.mp4","second":2.62,"role":"Reaction","reason":"The friend turns mid-step, surprised, with space above his head."}

Use original media basename and numeric source seconds, not output seconds. Give a concrete visible clue and how it relates to the script. Mark rejected moments with usable=false or omit them. The renderer checks retained ranges, contrast, edge detail and near-duplicates. Human or editor review is required for story relevance, blinks and face edges. The highest-ranked passing candidate becomes 01_BEST_PICK.png. No random filler. Legacy moments without roles are labelled Story.

## Delivery

Only <final-stem>_Social_Pack/Best_Frames/ (up to five native-resolution PNGs) and MASTER_PROMPT.txt belong in the pack. Original phone orientation is respected. The prompt contains measured format, story, script, verified frame descriptions, available captions and gaps. Check actual PNGs against the brief using local reduced samples. Report the pack, best pick, prompt link and gaps before CLEAN. Keep the pack outside cleanup.

Chat 1 takes MASTER_PROMPT.txt and optionally the PNGs. It returns publishing copy and exactly four individually copyable thumbnail prompts as text only. Use the recorded frame descriptions when attachments are absent. If there are no reviewed frames, request stills instead of guessing. Studio does not upload anything or change on-screen subtitles.

## Compact publishing kit

On every revision update the social brief to match the latest reviewed edit. Include these optional string fields where supported by evidence. Keep private working notes out of the exported JSON.

- caption_angles — different spoiler-safe perspectives based on actual actions, expressions, audience situations and verified wording.
- search_intent — specific questions and phrases a viewer might search for in the audience language, including natural transliterations. Use tags for distinct seed terms.
- music_direction — mood, dialogue windows, purposeful silence, entry and exit cues. Identify output times explicitly. Do not turn source still times into output cues.

The master prompt requests four YouTube titles with the best first, one YouTube description, one Instagram caption, 35–50 YouTube tag suggestions, 15–25 Instagram hashtag options, one pinned question and one music pick. Rank tags by relevance and avoid filler. Keep the best title, caption and cover focused on the same spoiler-safe hook.

Offer two distinct YouTube 16:9 concepts and two Reels/Shorts 9:16 concepts. Mark one best. Each English block contains the scene, exact audience-language lettering, dimensions, every PNG filename and its role, led by 01_BEST_PICK.png.

In chat 2 the user pastes one chosen block and attaches all Best_Frames PNGs. The block asks an image-capable AI to generate one finished thumbnail directly, requesting missing attachments if needed. No prior chat or video brief is required.

Respect the audience language in all sections. These are publishing suggestions. Do not insert songs into the edit or change approved audio. In chat after delivery recommend a specific caption angle and audio cue with the best still before the existing CLEAN summary. No additional pack files or posting.
