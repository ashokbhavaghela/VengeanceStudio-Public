---
name: color-design
description: Choose an accessible palette, match SDR shots and plan color correction or a creative grade in Vengeance Studio. Use for brand colors, color harmony, matching angles and mood. Skip when retaining the original look.
---
Follow Master-Prompt.md §૦.૧. Use the color lessons in style_library/editing_course_2026/STYLE.md. Ask one missing preference at a time, starting with any fixed brand color or color to avoid. Show one recommendation and one alternative.

1. Pick a representative frame and a difficult frame with skin, a neutral surface or a product. Compare cuts for brightness and color shifts. Correct continuity first. Protect product identity, highlight detail and skin. Pause for unsupported HDR or uncertain color metadata.
2. For titles start with a neutral foreground and background plus one accent. Neighboring hues can group related points. A contrasting hue can mark the one action to take. Check legibility on both light and dark shots, including in grayscale. Add a shape or label when color alone carries the meaning.
3. For approved SDR changes use motion-graphics. Top-level grade sets the default, scene grade replaces it. See scripts/grade.py for natural, warm, cool, film and mono and bounded brightness, contrast, gamma and saturation. For example {"grade":{"look":"natural","contrast":1.03}} is a small comparison, never a fixed recipe. Use a reviewed local .cube in assets/luts only if appropriate. A graphic palette belongs in the selected preset, separate from footage correction.
4. Compare the same frames before and after. Record scene, reason, changed fields, alternative and approval in EDITING_PLAN.md. If the look fights continuity, revert the treatment in a new draft. Check the rendered preview for title contrast and clipping.
