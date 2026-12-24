This register lists the numbers that a change added or changed since 2026-12-13. An older number appears only after a change touches it.

### Lines of a medium fix
- Was: new
- Exact answer: a count of lines does not show how hard a fix is; no exact measure was found, and other projects publish no such limit
- Caused by: none - the choice decides which label the owner sees in the list of recorded findings
- Controls: the value medium of fix_cost; a larger fix is large
- Changed by: nobody
- Value: 50 lines - 80 percent of 103 fix commits since 2026-11-20 have at most 50 lines, and the owner chose this limit (source: measurement)
- Shares: none
- Where: claude/agents/task-reviewer.md:98
- Review: 2026-12-21-finding-assessment - accepted - the owner chose the limit, and a count of 103 fix commits supports it

### Lines of a small fix
- Was: new
- Exact answer: a count of lines does not show how hard a fix is; no exact measure was found, and other projects publish no such limit
- Caused by: none - the choice decides which fixes a stage makes alone and which join another fix round
- Controls: the value small of fix_cost
- Changed by: nobody
- Value: 10 lines - 37 percent of 103 fix commits since 2026-11-20 have 1 to 10 lines, and the owner chose this limit (source: measurement)
- Shares: none
- Where: claude/agents/task-reviewer.md:98
- Review: 2026-12-21-finding-assessment - accepted - the owner chose the limit, and a count of 103 fix commits supports it

### Probability of a hint
- Was: new
- Exact answer: only the reading of the code by a reviewer tells whether two defects have one cause; it costs minutes for each pair
- Caused by: Jev, which answers with a probability and no yes or no
- Controls: which answers of Jev stand in the package of the reviewer
- Changed by: nobody
- Value: 0.5 - at this value the experiment of 2026-12-22 found 11 of 14 repeated defects with 2 false hints in 28 other pairs, and 6 of 9 open residuals with 1 false hint in 11 (source: measurement)
- Shares: none
- Where: claude/tools/jev-check.mjs:299
- Review: 2026-12-22-fix-proposals - accepted - the experiment of 2026-12-22 measured the hits and the false hints at this value

### Seconds before a sign of progress
- Was: 3 seconds in cycle-stats.py; threat_model.py uses the same constant
- Exact answer: the script cannot know how long git takes on a repository, so no exact moment exists; PROGRESS_DELAY_SECONDS of cycle-stats.py has the same purpose and moves to a shared module
- Caused by: a slow disk or a very large repository
- Controls: when threat_model.py says that it still works
- Changed by: nobody
- Value: 3 seconds - the value that the owner accepted (source: judgement)
- Shares: none
- Where: claude/tools/_progress.py:9
- Review: 2026-12-21-finding-assessment - accepted - the value of cycle-stats.py stays, and both commands now share one constant

### Tries after a refused proposal
- Was: new
- Exact answer: no exact measure was found; the harness has no record of refused proposals yet
- Caused by: an implementer that does not find the class of the defect
- Controls: how often an implementer describes a fix again before the owner gets the question
- Changed by: nobody
- Value: 2 tries - with the first one a finding has at most 3 proposals in a fix round; the owner chose it on 2026-12-22 (source: judgement)
- Shares: none
- Where: claude/tools/_proposals.py:25
- Review: 2026-12-22-fix-proposals - owner decision - the owner chose two tries in place of the proposed one
