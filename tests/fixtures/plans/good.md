# Plan

**Checks:** `make test`
**Pull request title:** `feat: do the work`

## Pre-flight probes

Not a task.

### Task 1: Add the parser

**Model:** sonnet

**Depends on:** none

**Files:**
- Create: `src/parser.py`, `src/util.py:12-30`
- Test: `tests/test_parser.py`
- Run: `python3 -m unittest tests.test_parser -v`

- [ ] **Step 1: Write the failing tests** for the parser.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_parser -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the parser.

### Task 2: Update the notes

**Model:** haiku

**Depends on:** none

**Files:**
- Modify: `docs/notes.md`
