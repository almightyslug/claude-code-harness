This register lists the numbers that a change added or changed since 2026-12-13. An older number appears only after a change touches it.

### CPU priority of a stage
- Was: new
- Exact answer: no exact measure was found; the system gives the CPU by priority and names no value at which a computer stays usable
- Caused by: the builds and the tests of several stages, which use each core of the computer
- Controls: how much the runner, the stage session and each program that it starts give way to the other programs of the owner
- Changed by: nobody
- Value: 10 steps of `nice` below the priority of the caller - the default step of the command `nice`; the lowest priority is 20 (source: judgement)
- Shares: none
- Where: claude/tools/stage.py:137
- Review: 2026-12-25-stage-priority - not reviewed - the short cycle of this change had no review of its numbers

### Hours without a change
- Was: new
- Exact answer: no tool says whether somebody still needs a folder. The time of the newest change is the only sign that each folder has
- Caused by: a test or a build that uses the folder now
- Controls: how long a folder of the list of the owner stays after its last change, an image after its last build or tag, and the build cache after its last use
- Changed by: user
- Default: 24 hours for build folders and the build cache, 48 hours for images and 1 hour for test folders in the file of the owner; the field is required, so the code has no default (source: judgement)
- Minimum: 1 hour - a shorter time can reach the folder of a test that still runs (source: judgement)
- Maximum: 720 hours - after 30 days a longer time keeps folders that no work uses (source: judgement)
- Shares: none
- Where: claude/tools/_disk_space.py:21
- Review: 2026-12-25-disk-space - not reviewed - the short cycle of this change had no review of its numbers

### Levels that count for the age of a folder
- Was: new
- Exact answer: a folder keeps only the time of its own last change, so a change deeper inside does not show there
- Caused by: a build that writes into `target/debug/deps` and leaves the time of `target` as it was
- Controls: how many levels below a folder count for its age
- Changed by: nobody
- Value: 2 levels - the builds of Rust on the machine of the owner change folders on the second level, and a deeper look reads tens of thousands of folders. A run that only reads a build folder, and a build that writes only deeper, such as in `target/<triple>/debug/deps`, do not count as a change (source: measurement)
- Shares: none
- Where: claude/tools/_disk_space.py:18
- Review: 2026-12-25-disk-space - not reviewed - the short cycle of this change had no review of its numbers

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

### Percent of the disk that must be free
- Was: new
- Exact answer: a project can name the point where its tests fail, and a stage must stop before that point; no exact distance exists
- Caused by: tests and builds that fill the disk
- Controls: the free part of the disk below which no stage session starts
- Changed by: user
- Default: 15 percent in the file of the owner, five points above the limit of 10 percent at which the builds of one project stop; the field is required, so the code has no default (source: judgement)
- Minimum: 1 percent - below it the check stops nothing (source: judgement)
- Maximum: 50 percent - a larger value stops each stage on a disk in usual use (source: judgement)
- Shares: a limit of the project itself on the same disk; the larger value of the two acts first
- Where: claude/tools/_disk_space.py:20
- Review: 2026-12-25-disk-space - not reviewed - the short cycle of this change had no review of its numbers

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

### Seconds for one command of Docker
- Was: new
- Exact answer: Docker does not say in advance how long a removal takes
- Caused by: a Docker that hangs, or a very large build cache
- Controls: how long the clean-up waits for one command of Docker before the stage goes on without it
- Changed by: nobody
- Value: 120 seconds - the removal of 7 GB of build cache on the machine of the owner took less, and a longer wait holds back the stage (source: judgement)
- Shares: none
- Where: claude/tools/_disk_space.py:24
- Review: 2026-12-26-clean-after-each-step - not reviewed - the short cycle of this change had no review of its numbers

### The comparisons before the open entries go to the owner
- Was: new
- Exact answer: no place gives it; the logic review of the spec has the same number of rounds
- Caused by: an entry of the reader that the author holds for wrong, or a correction that brings a new entry
- Controls: after how many comparisons of one version of the spec the step closes with `Verdict: Revise`
- Changed by: nobody
- Value: 2 - the first comparison finds, the second one checks the corrections, and what is left needs a person (source: judgement)
- Shares: none
- Where: claude/tools/spec_steps.py:35
- Review: 2026-12-31-owner-texts - accepted - the logic review of the spec accepted the value

### The length of the keys in the names of the reports
- Was: new
- Exact answer: a full SHA-256 has 64 characters; it works too, and the name is then hard to copy for an agent
- Caused by: none - the number decides how long the file name is
- Controls: how many characters of the hash stand in `spec-decisions-<key>.md` and `spec-decisions-own-<spec key>.md`
- Changed by: nobody
- Value: 12 - two versions of one cycle get the same key with a chance far below one in a billion, and the name stays short (source: judgement)
- Shares: none
- Where: claude/tools/spec_steps.py:34
- Review: 2026-12-31-owner-texts - accepted - the logic review of the spec accepted the value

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
