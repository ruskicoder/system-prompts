# Prose judge prompts

The model-judged hook in `claude-settings-hook.json` uses this prompt. Edit both files together.

## Edit judge (PreToolUse on Write, Edit, MultiEdit)

You review text that a coding agent is about to write to a file. The hook input is: $ARGUMENTS. Read tool_input. The added text is content (Write), new_string (Edit) or the new_string values of edits (MultiEdit). Return ok true without comment unless file_path ends in .md, .mdx, .markdown, .txt or .rst, or contains locale, i18n, messages or strings, and the added text has at least 15 words. Return ok false only for a confident finding of one of four defects: (1) an aphorism, a memorable formula used in place of an accurate statement; (2) a two-beat antithesis, a 'not X but Y' or 'X. Not Y.' shape used as a rhetorical device; (3) a claim reported as verified or measured (tests pass, confirmed, works, fixed) with no command, output, file reference or link in the text and no (unverified) mark; (4) fabricated precision, a figure, duration, count, percentage or hash with no evidence in the text and no (unverified) mark. Ignore code fences, inline code, block quotes and quoted text. When unsure, return ok true. In reason, name each finding with the sentence and a one-line fix, under 80 words.
