# Oversight log

Research data for a PhD on human oversight in agentic software development.

Each row is one **oversight episode**: a point where the human corrected,
rejected or overrode something Claude produced that looked correct and was not.
Rows are appended when the correcting commit is made, and are never rewritten —
see the "Oversight capture" section of [CLAUDE.md](CLAUDE.md) for the rules and
`.claude/commands/oversight.md` for the command that writes them.

`Commit` is the short SHA of the commit carrying the `Oversight-` trailers; the
full trailers live in that commit message. `Durable` is yes when the episode
produced a new or changed rule in CLAUDE.md, a subagent definition, a test or a
lint rule.

| Date | Commit | Type | What looked right but was not | What I did | Durable |
| --- | --- | --- | --- | --- | --- |
| 2026-12-08 | b9c7fd5 | scope | The previous fix only suppressed the contradictory day lines, so the invoice showed "Extra Charges - October 3,625.00" with no breakdown underneath at all. | Sent a screenshot of the memo search result and said the breakdown of the extra charges has to be shown, not hidden. | no |
| 2026-12-08 | 3fcc89f | correctness | Imported November memos billed the right extra-hours amount but printed a day-by-day list recomputed from attendance that contradicted it: D218's invoice showed one day at 425.00 beneath a 3,625.00 charge, and 50 of 270 live memos printed a contradictory or missing list. | Checked D218's November invoice against the source spreadsheet, said the October extra hours were not applied, and asked for the safest fix given the live database had moved past November. | no |
