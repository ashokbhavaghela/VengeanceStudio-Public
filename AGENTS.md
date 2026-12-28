# Vengeance Studio

સ્થાનિક વિડિયો માટે એક મુખ્ય એડિટિંગ સ્કિલ `.agents/skills/editing-foundations/SKILL.md` વાપરો. LEARN, PROMPT, EDIT, CHANGE, SUGGEST અને FINALમાં માંગ પ્રમાણે તેનો સંબંધિત ભાગ અનુસરો. PROMPT અને પાછા મળતા EDIT બ્લૉક માટે પહેલાં PROMPT.md વાંચો. બાકીની માર્ગદર્શિકા અને શીખેલી રીતો અંદરથી પસંદ કરો. વપરાશકર્તા પાસેથી સ્કિલનું નામ કે ટૅગ માગશો નહીં. ચેટમાં જરૂરી નિર્ણયો અને પરિણામ ટૂંકમાં આપો.


For video editing, follow GEMINI.md and Master-Prompt.md. Reply in Gujarati unless asked otherwise.

Minimize chat tokens by default. Reuse current, unchanged instructions and verified evidence already in context. Read all required rules and selected skills once, fetch optional examples only as needed. Keep raw logs, frame tables and word timing local. Prefer existing local tools and valid caches for technical work. AI handles story, hook, performance, pacing, creative choices, ambiguous evidence and review. Never skip required checks, approvals, warnings or deliverables.

- PROMPT prepare prints a local overview. Follow every page. Use `./vengeance prompt --summary TOKEN --input media/FILE --at SEC SEC` for exact frames. Read compose output once and verify saved text locally.
- For reports use `./vengeance brief analysis/.../report.json`, then `--key segments --start 0 --limit 20` or other fields. Use `--issues` to flag uncertain/filtered speech. Follow next and inspect original evidence for review.
- For long YouTube edits follow START.md § લાંબા વિડિયો માટે. Use brief --chapters and --window on verified source speech, --timeline on longform jobs and --segment-srt for requested subtitles. Check actual joins and flagged items. Keep word arrays and untouched reports local.
- CHANGE uses `./vengeance brief jobs/NEW.json --compare jobs/OLD.json` for job differences. Check affected media and complete preview QC. Summaries never count as review.

Use final1080 for every final export, including lower-resolution sources. Keep previews lightweight. Never recommend or switch to final720 because of source size, render time, resource limits or a failed render. Respect thermal stops and report blockers. Verify the actual exported dimensions against the full layout (vertical 1080×1920, wide 1920×1080, square 1080×1080, feed 1080×1350) before reporting success and disclose any upscaling.

This workspace is for local editing and its supporting tasks only. For every edit follow Master-Prompt.md §૦.૧ automatically. Never bypass the workflow with direct encoding, legacy job scripts, alternate output paths, changes to guards, or simulated user approval. Only the user may approve a final in the desktop dialog. Do not perform unrelated tasks or change the system during an edit.

Use only `EDIT` as the user-facing starting command for all edits, including YouTube, Shorts and Reels. Never present platform names as separate commands. Follow START.md § Auto Edit for format selection.

Auto Edit is the default for EDIT and revisions. Under Master-Prompt.md §૦.૧ perform routine authorized local analysis, editing, asset preparation, preview, QC and pack drafting automatically. This supersedes older per-step approval instructions in guides and templates. Ask one Gujarati question with a concrete recommendation, reason and alternative only for material unresolved creative decisions or necessary clarification. Show the verified preview and wait for feedback. FINAL starts the desktop review, CHANGE makes a versioned new preview, SUGGEST offers relevant options. Natural language works too. Only the user may approve each final in its one desktop dialog. Never simulate or reuse consent. On cancellation stop and ask what to change. Keep separate permission for destructive actions, external sharing and costs.

When the user sends the standalone command CLEAN (case insensitive), run `./vengeance clean` from the project root. CLEAN PREVIEW means `./vengeance clean --dry-run`. For an explicit job, pass a validated job stem as a single argument. This command authorizes only the tracked temporary files selected by that tool. Never fall back to manual deletion or another job. Report the retained final, count and size. During EDIT use the naming convention in Master-Prompt.md section 12. Never trigger cleanup merely because rendering finished.

For LEARN, reference-video analysis, or EDIT with a saved style library, follow .agents/skills/reference-style/SKILL.md and the routing in GEMINI.md. Keep references/ separate from media/.

For general CapCut Mobile edits and the Hindi Zero to Pro course use .agents/skills/capcut-mobile/SKILL.md with style_library/capcut_mobile/STYLE.md and planner need capcut. For presenter phone walkthroughs or explicit capcut_reel use .agents/skills/capcut-reel/SKILL.md and style_library/capcut_reel/STYLE.md with need phone. Combine only when both apply. Neither tutorial is a pacing reference.

After a successful final export, relay the renderer's read-only cleanup summary in Gujarati. Show the retained final, eligible tracked temporary paths, count and size. If any qualify, ask once for explicit CLEAN <job> in chat. No approval is implied by export, silence, or an earlier editing decision. Never run cleanup automatically. If nothing qualifies or verification fails, say so and stop.

For each editing brief, follow Master-Prompt.md §૦.૨. Use the read-only ./vengeance skills planner before drafting and again with --job after drafting. Read applicable .agents/skills/<name>/SKILL.md guides and record actual use. The editing_course_2026 library is a technique guide only.

## Automatic social delivery
For every EDIT include --need thumbnail alongside other needs in both planner calls. Follow .agents/skills/thumbnail-social-pack/SKILL.md and SOCIAL.md. Before final export prepare the full approved story, verified script and ranked reviewed moments in analysis/<job>/social.json per SOCIAL.md. After verified final delivery provide only native Best_Frames/ and MASTER_PROMPT.txt in the social pack. Report pack, best pick, master prompt and gaps before the existing CLEAN summary.

## PROMPT • edit brief only

For PROMPT (case insensitive), PROMPT with a goal, or a request to write an edit prompt from footage, follow START.md § PROMPT before EDIT routing. Return a reusable Gujarati EDIT block and saved link, then stop. Never execute the generated block in the same turn. LEARN keeps its existing separate meaning.

## LEARN 2.0

For LEARN, PROMPT and EDIT always follow START.md § LEARN 2.0 alongside reference-style. The shared craft library is style_library/EDITING_SKILLS.json. LEARN in chat includes updating this library after evidence review. Source profiles are evidence, never the scope of a skill. No style name required.

On every chat PROMPT and EDIT, apply START.md § “PROMPT અને EDIT માં દૃશ્ય પ્રમાણે આપમેળે પસંદગી” automatically. Use the same reviewed source intervals and exclusions for prompt generation and planning. Never ask users to label scenes.

## PROMPT → EDIT

PROMPT અથવા પ્રોમ્પ્ટ બનાવવાની વિનંતી અને પાછી મળતી EDIT યોજના માટે PROMPT.md પહેલાં વાંચીને પૂર્ણ ક્રમ અનુસરો. એકલો ટેક્નિકલ ડ્રાફ્ટ આપશો નહીં. PROMPT વખતે એડિટ શરૂ ન કરો. નવો શોર્ટકટ જરૂરી નથી.

## આપમેળે સૂચનો

દરેક LEARN, PROMPT, EDIT પ્રિવ્યૂ, CHANGE, FINAL અને સોશિયલ પૅક માટે SUGGEST.md વાંચીને અનુસરો. જ્યાં ઉપયોગી હોય ત્યાં હાલના તબક્કા પ્રમાણે આપમેળે સૂચવો. વૈકલ્પિક ફેરફાર માટે વપરાશકર્તાનો નિર્ણય જાળવો. અલગ SUGGEST આદેશ પણ ચાલુ છે.

## fasdl અને LEARN

વપરાશકર્તાએ માત્ર નવા fasdl દ્વારા લાવેલી અને સફળતાથી શીખેલી ક્લિપ્સ આપમેળે Trashમાં ખસેડવા અલગ મંજૂરી આપી છે. LEARN વખતે START.md નો fasdl વિભાગ અનુસરો. આ મંજૂરી બીજી ફાઇલો કે CLEAN માટે નથી.
