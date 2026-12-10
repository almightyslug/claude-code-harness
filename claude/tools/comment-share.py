"""Share of comment lines in lines added by Claude-coauthored commits. Usage: comment-share.py <since-date> <repo>..."""
import re
import subprocess
import sys

EXT = re.compile(r"\.(py|ts|tsx|js|mjs|cs|go|sh|rs)$")
COMMENT = re.compile(r'^\s*(#(?!!)|//|/\*|\*|"""|\'\'\')')

since, repos = sys.argv[1], sys.argv[2:]
for repo in repos:
    log = subprocess.run(
        ["git", "-C", repo, "log", f"--since={since}", "--grep=Co-Authored-By: Claude", "-p", "--no-merges", "--pretty=format:@@@%h"],
        capture_output=True, text=True,
    ).stdout
    comment = code = 0
    in_doc = False
    keep = False
    for line in log.splitlines():
        if line.startswith("+++ "):
            keep = bool(EXT.search(line)) and "/test" not in line and "test_" not in line
            in_doc = False
            continue
        if not keep or not line.startswith("+") or line.startswith("+++"):
            continue
        s = line[1:].strip()
        if not s:
            continue
        quotes = s.count('"""') + s.count("'''")
        if in_doc:
            comment += 1
            if quotes % 2 == 1:
                in_doc = False
            continue
        if s.startswith(('"""', "'''")) and quotes % 2 == 1:
            in_doc = True
            comment += 1
            continue
        if COMMENT.match(line[1:]):
            comment += 1
        else:
            code += 1
    total = comment + code
    print(f"{repo}: comment={comment} code={code} share={comment / total if total else 0:.0%}")
