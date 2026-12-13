import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const tool = path.join(here, "..", "claude", "tools", "plan-check.mjs");

function fixture(name) {
	const file = path.join(gitRepo(), name);
	copyFileSync(path.join(here, "fixtures", "plans", name), file);
	return file;
}

const modelsSource = path.join(here, "..", "claude", "workflow", "models.json");

function modelsHome({ withFile = true } = {}) {
	const home = mkdtempSync(path.join(tmpdir(), "plan-check-home-"));
	if (withFile) {
		mkdirSync(path.join(home, ".claude", "workflow"), { recursive: true });
		copyFileSync(modelsSource, path.join(home, ".claude", "workflow", "models.json"));
	}
	return home;
}

function run(args, { cwd, env, home } = {}) {
	const base = { ...process.env };
	delete base.CLAUDE_CODE_SESSION_ID;
	return spawnSync("node", [tool, ...args], {
		cwd,
		env: { ...base, HOME: home ?? modelsHome(), ...env },
		encoding: "utf8",
		timeout: 10_000,
	});
}

function gitRepo() {
	const dir = mkdtempSync(path.join(tmpdir(), "plan-check-"));
	spawnSync("git", ["init", "-q", dir]);
	return dir;
}

test("check passes the good plan", () => {
	const res = run(["check", fixture("good.md")]);
	assert.equal(res.status, 0, res.stdout + res.stderr);
	assert.equal(res.stdout, "Graph: 2 tasks, longest chain 1: 1\n");
});

test("check reports a missing Model line", () => {
	const res = run(["check", fixture("no-model.md")]);
	assert.equal(res.status, 1);
	assert.match(res.stdout, /^Task 2: no Model: line$/m);
});

test("check reports a missing file list", () => {
	const res = run(["check", fixture("no-files.md")]);
	assert.equal(res.status, 1);
	assert.match(res.stdout, /^Task 3: no file list$/m);
});

test("check reports a code path without a failing test", () => {
	const res = run(["check", fixture("no-failing-test.md")]);
	assert.equal(res.status, 1);
	assert.match(res.stdout, /^Task 4: no failing test$/m);
});

const CHECKS = "**Checks:** `make test`\n";
const TITLE = "**Pull request title:** `feat: do the work`\n";

function onePlan(modelText, extra = "", head = `${CHECKS}${TITLE}\n`) {
	const dir = gitRepo();
	const file = path.join(dir, "plan.md");
	writeFileSync(
		file,
		`${head}### Task 1: T\n\n**Model:** ${modelText}\n**Depends on:** none\n${extra}\n**Files:**\n- Modify: \`docs/notes.md\`\n`,
	);
	return file;
}

function planOf(blocks) {
	const dir = gitRepo();
	const file = path.join(dir, "plan.md");
	const body = blocks
		.map(([n, extra, paths = [`docs/t${n}.md`]]) => {
			const items = paths.map((f) => `- Modify: \`${f}\`\n`).join("");
			return `### Task ${n}: T${n}\n\n**Model:** sonnet\n${extra}\n**Files:**\n${items}`;
		})
		.join("\n");
	writeFileSync(file, `${CHECKS}${TITLE}\n${body}`);
	return file;
}

const NONE = "**Depends on:** none\n";
const BAD_VALUE = (n, v) =>
	`Task ${n}: Depends on: value "${v}" is not none or a list of distinct task numbers`;
const DEPENDS_CASES = [
	["none in bold", [[1, NONE], [2, NONE]], null],
	["NONE in capitals", [[1, NONE], [2, "Depends on: NONE\n"]], null],
	["None without bold", [[1, NONE], [2, "Depends on: None\n"]], null],
	["one earlier task", [[1, NONE], [2, "**Depends on:** 1\n"]], null],
	["list without spaces", [[1, NONE], [2, NONE], [3, "Depends on: 1,2\n"]], null],
	["list with spaces", [[1, NONE], [2, NONE], [3, "Depends on: 1, 2\n"]], null],
	["irregular spaces", [[1, NONE], [2, NONE], [3, "**Depends on:**  1 ,2 \n"]], null],
	["no line", [[1, NONE], [2, ""]], ["Task 2: no Depends on: line"]],
	["two lines", [[1, NONE], [2, `${NONE}Depends on: 1\n`]], ["Task 2: more than one Depends on: line"]],
	["empty value", [[1, NONE], [2, "Depends on:\n"]], [BAD_VALUE(2, "")]],
	["letter in list", [[1, NONE], [2, "Depends on: 1, x\n"]], [BAD_VALUE(2, "1, x")]],
	["range", [[1, NONE], [2, NONE], [3, NONE], [4, NONE], [5, "Depends on: 2-4\n"]], [BAD_VALUE(5, "2-4")]],
	["repeated number", [[1, NONE], [2, "Depends on: 1, 1\n"]], [BAD_VALUE(2, "1, 1")]],
	["none with a number", [[1, NONE], [2, "Depends on: none, 1\n"]], [BAD_VALUE(2, "none, 1")]],
	["itself", [[1, NONE], [2, "Depends on: 2\n"]], ["Task 2: Depends on: names task 2; only earlier tasks are allowed"]],
	["later task", [[1, NONE], [2, "Depends on: 3\n"], [3, NONE]], ["Task 2: Depends on: names task 3; only earlier tasks are allowed"]],
	["missing and later", [[1, NONE], [2, "Depends on: 9\n"]], ["Task 2: Depends on: names task 9; the plan has no task 9"]],
	["two bad references", [[1, NONE], [2, NONE], [3, "Depends on: 1, 7, 3\n"]], [
		"Task 3: Depends on: names task 7; the plan has no task 7",
		"Task 3: Depends on: names task 3; only earlier tasks are allowed",
	]],
	["fenced line only", [[1, NONE], [2, "```\nDepends on: 1\n```\n"]], ["Task 2: no Depends on: line"]],
	["fenced line and real line", [[1, NONE], [2, `${NONE}\`\`\`\nDepends on: 1\n\`\`\`\n`]], null],
	["fenced heading before the line", [[1, NONE], [2, "```\n## Fake heading\n```\n**Depends on:** 1\n"]], null],
	["fenced fixture plan", [[1, `${NONE}\`\`\`\n### Task 1: fake\n\nDepends on: 5\n\`\`\`\n`], [2, NONE]], null],
	["task 1 names itself", [[1, "Depends on: 1\n"]], ["Task 1: Depends on: names task 1; only earlier tasks are allowed"]],
	["cycle of two tasks", [[1, "Depends on: 2\n"], [2, "Depends on: 1\n"]], [
		"Task 1: Depends on: names task 2; only earlier tasks are allowed",
	]],
	["task 1 names task 2 and both share a file", [[1, "Depends on: 2\n", ["docs/a.md"]], [2, NONE, ["docs/a.md"]]], [
		"Task 1: Depends on: names task 2; only earlier tasks are allowed",
	]],
	["repeated task number", [[1, NONE], [2, NONE], [2, NONE], [2, NONE]], ["Task 2: the number is used by more than one task"]],
];
for (const [name, blocks, expected] of DEPENDS_CASES) {
	test(`check reads the Depends on line: ${name}`, () => {
		const res = run(["check", planOf(blocks)]);
		const defects = res.stdout.split("\n").filter((l) => l && !l.startsWith("Graph: "));
		assert.equal(res.status, expected === null ? 0 : 1, res.stdout + res.stderr);
		assert.deepEqual(defects, expected ?? []);
	});
}

const GRAPH_CASES = [
	["independent tasks", [[1, NONE], [2, NONE]], "Graph: 2 tasks, longest chain 1: 1"],
	["logical chain", [[1, NONE], [2, "Depends on: 1\n"], [3, "Depends on: 2\n"]], "Graph: 3 tasks, longest chain 3: 1-2-3"],
	["file edge only", [[1, NONE, ["docs/a.md"]], [2, NONE, ["docs/a.md"]]], "Graph: 2 tasks, longest chain 2: 1-2"],
	["file edge with a line suffix", [[1, NONE, ["docs/a.md:10-20"]], [2, NONE, ["docs/a.md"]]], "Graph: 2 tasks, longest chain 2: 1-2"],
	["logical and file edges", [
		[1, NONE], [2, "Depends on: 1\n", ["docs/b.md"]], [3, NONE],
		[4, NONE, ["docs/b.md"]], [5, "Depends on: 3\n"],
	], "Graph: 5 tasks, longest chain 3: 1-2-4"],
	["tie on predecessors", [[1, NONE], [2, NONE], [3, "Depends on: 1, 2\n"]], "Graph: 3 tasks, longest chain 2: 1-3"],
	["tie on chain ends", [[1, NONE], [2, "Depends on: 1\n"], [3, "Depends on: 1\n"]], "Graph: 3 tasks, longest chain 2: 1-2"],
];
for (const [name, blocks, expected] of GRAPH_CASES) {
	test(`check prints the longest chain: ${name}`, () => {
		const res = run(["check", planOf(blocks)]);
		assert.equal(res.status, 0, res.stdout + res.stderr);
		assert.equal(res.stdout, `${expected}\n`);
	});
}

test("check prints no Graph line for a plan with no tasks", () => {
	const dir = gitRepo();
	const file = path.join(dir, "plan.md");
	writeFileSync(file, CHECKS + TITLE);
	const res = run(["check", file]);
	assert.equal(res.status, 0, res.stdout + res.stderr);
	assert.equal(res.stdout, "");
});

test("check prints no Graph line when it finds a defect", () => {
	const later = DEPENDS_CASES.find(([name]) => name === "later task")[1];
	const res = run(["check", planOf(later)]);
	assert.equal(res.status, 1);
	assert.ok(!res.stdout.split("\n").some((l) => l.startsWith("Graph: ")));
});

const MODEL_CASES = [
	["sonnet", null],
	["opus (integration)", null],
	["orchestrator (reads the logs)", null],
	["sonnet. Reviewer: opus", null],
	["Opus 5", "Opus"],
	["the orchestrator session", "the"],
	["fable", "fable"],
];
for (const [text, word] of MODEL_CASES) {
	test(`check reads the first word of the Model line: ${text}`, () => {
		const res = run(["check", onePlan(text)]);
		if (word === null) {
			assert.equal(res.status, 0, res.stdout + res.stderr);
			return;
		}
		assert.equal(res.status, 1);
		assert.equal(
			res.stdout.trim(),
			`Task 1: the Model: line starts with "${word}"; allowed: haiku, opus, sonnet, orchestrator`,
		);
	});
}

const CHECKS_CASES = [
	["**Checks:** `make test`\n\n", true],
	["Checks: make test\n\n", true],
	["", false],
	["**Checks:**\n\n", false],
	["```\nChecks: make test\n```\n\n", false],
];
for (const [head, ok] of CHECKS_CASES) {
	test(`check needs a Checks line in the plan head: ${JSON.stringify(head)}`, () => {
		const res = run(["check", onePlan("sonnet", "", `${TITLE}\n${head}`)]);
		if (ok) {
			assert.equal(res.status, 0, res.stdout + res.stderr);
			return;
		}
		assert.equal(res.status, 1);
		assert.equal(
			res.stdout.trim(),
			"Plan head: no Checks: line with the local test command of the repo",
		);
	});
}

test("check rejects a Checks line that follows the first task", () => {
	const res = run(["check", onePlan("sonnet", "Checks: make test\n", `${TITLE}\n`)]);
	assert.equal(res.status, 1);
});

const NO_TITLE = "Plan head: no Pull request title: line";
const BAD_TITLE = (title) =>
	`Plan head: the Pull request title: "${title}" does not start with a Conventional Commits type, for example "feat(server): show the build times"`;
const TITLE_CASES = [
	["**Pull request title:** `feat(call): read the lengths`\n", null],
	["Pull request title: fix: keep the exit code\n", null],
	["**Pull request title:** `feat(api)!: rename the settings`\n", null],
	["", NO_TITLE],
	["**Pull request title:**\n", NO_TITLE],
	["```\nPull request title: feat: fenced\n```\n", NO_TITLE],
	["**Pull request title:** `The limits Implementation Plan`\n", BAD_TITLE("The limits Implementation Plan")],
	["**Pull request title:** `feat add the limits`\n", BAD_TITLE("feat add the limits")],
	["**Pull request title:** `feature: add the limits`\n", BAD_TITLE("feature: add the limits")],
	["**Pull request title:** `feat:`\n", BAD_TITLE("feat:")],
];
for (const [line, defect] of TITLE_CASES) {
	test(`check reads the Pull request title line: ${JSON.stringify(line)}`, () => {
		const res = run(["check", onePlan("sonnet", "", `${CHECKS}${line}\n`)]);
		assert.equal(res.status, defect === null ? 0 : 1, res.stdout + res.stderr);
		if (defect !== null) assert.equal(res.stdout.trim(), defect);
	});
}

test("check rejects a Pull request title line that follows the first task", () => {
	const res = run(["check", onePlan("sonnet", TITLE, `${CHECKS}\n`)]);
	assert.equal(res.status, 1);
	assert.equal(res.stdout.trim(), NO_TITLE);
});

test("check reads the Review line", () => {
	const ok = run(["check", onePlan("sonnet", "**Review:** risky\n")]);
	assert.equal(ok.status, 0, ok.stdout + ok.stderr);
	const bad = run(["check", onePlan("sonnet", "Review: careful\n")]);
	assert.equal(bad.status, 1);
	assert.equal(bad.stdout.trim(), 'Task 1: Review: line "careful"; the only value is risky');
});

test("check exits 2 without the models file", () => {
	const home = modelsHome({ withFile: false });
	const res = run(["check", onePlan("sonnet")], { home });
	const file = path.join(home, ".claude", "workflow", "models.json");
	assert.equal(res.status, 2);
	assert.equal(res.stderr.trim(), `plan-check.mjs: ${file}: the file does not exist`);
});

test("check reports the model variants fixture", () => {
	const res = run(["check", fixture("model-variants.md")]);
	assert.equal(res.status, 1);
	assert.match(res.stdout, /^Task 1: the Model: line starts with "Opus"/m);
	assert.match(res.stdout, /^Task 2: the Model: line starts with "HAIKU"/m);
});

test("check accepts and lists a No test reason", () => {
	const res = run(["check", fixture("no-test-reason.md")]);
	assert.equal(res.status, 0, res.stdout);
	assert.equal(res.stdout, "Task 5: No test: settings change\nGraph: 1 tasks, longest chain 1: 5\n");
});

test("focus writes the contract for one task", () => {
	const repo = gitRepo();
	const res = run(["focus", fixture("good.md"), "1", "--symptom", "S1"], {
		cwd: repo,
		env: { CLAUDE_CODE_SESSION_ID: "abc" },
	});
	assert.equal(res.status, 0, res.stderr);
	const written = JSON.parse(
		readFileSync(path.join(repo, ".claude", "focus", "abc.json"), "utf8"),
	);
	assert.deepEqual(written, {
		symptom: "S1",
		task: "Add the parser",
		files: ["src/parser.py", "src/util.py", "tests/test_parser.py"],
		tests: ["tests/test_parser.py"],
		widened: [],
	});
});

test("focus exits 2 without the session variable", () => {
	const res = run(["focus", fixture("good.md"), "1", "--symptom", "S"], {
		cwd: gitRepo(),
	});
	assert.equal(res.status, 2);
});

test("focus exits 2 for a missing task", () => {
	const res = run(["focus", fixture("good.md"), "9", "--symptom", "S"], {
		cwd: gitRepo(),
		env: { CLAUDE_CODE_SESSION_ID: "abc" },
	});
	assert.equal(res.status, 2);
});

test("files strips line suffixes and skips Run lines", () => {
	const res = run(["files", fixture("files-plan.md"), "2"]);
	assert.equal(res.status, 0, res.stderr);
	assert.equal(res.stdout, "src/a.py\ntests/test_a.py\n");
});

test("files on a missing task exits 2", () => {
	const res = run(["files", fixture("files-plan.md"), "9"]);
	assert.equal(res.status, 2);
	assert.match(res.stderr, /Task 9 is not in the plan/);
});

function filesOf(items) {
	const planFile = path.join(mkdtempSync(path.join(tmpdir(), "plan-")), "p.md");
	writeFileSync(planFile, `### Task 1: T\n\n**Files:**\n${items}\n`);
	const res = run(["files", planFile, "1"]);
	assert.equal(res.status, 0, res.stderr);
	return res.stdout.split("\n").filter(Boolean);
}

test("files strips comma and range line suffixes", () => {
	assert.deepEqual(
		filesOf(
			"- Modify: `~/.claude/hooks/report_gate.py:10,118`\n- Modify: `x.md:52-53`\n- Modify: `a.py:244`",
		),
		["~/.claude/hooks/report_gate.py", "x.md", "a.py"],
	);
});

test("files keeps every backticked path after a note", () => {
	assert.deepEqual(
		filesOf(
			"- Test: `tests/test_report_gate.py:244`, `tests/harness.test.mjs` (create), `tests/text-lint.test.mjs`",
		),
		["tests/test_report_gate.py", "tests/harness.test.mjs", "tests/text-lint.test.mjs"],
	);
});

const FILES_LINES = [
	[
		"- Modify: `~/.claude/statusline-command.sh`, `~/.claude/settings.json`, `README.md`",
		["~/.claude/statusline-command.sh", "~/.claude/settings.json", "README.md"],
	],
	[
		"- Modify: `~/.claude/tools/stage.py` (`check_start`)",
		["~/.claude/tools/stage.py"],
	],
	["- Modify: `tests/stage_helpers.py` (`stage_repo`)", ["tests/stage_helpers.py"]],
	[
		"- Modify: `~/.claude/tools/stage.py` (`write_state`, `start`, new command `step`)",
		["~/.claude/tools/stage.py"],
	],
	["- Create: `.gitignore` (`__pycache__/`, `*.pyc`)", [".gitignore"]],
	["- Modify: `TODO.md`", ["TODO.md"]],
	["- Modify: `claude/tools/x.py:12-14`", ["claude/tools/x.py"]],
];

for (const [line, expected] of FILES_LINES) {
	test(`files maps each entry to its own path: ${line}`, () => {
		assert.deepEqual(filesOf(line), expected);
	});
}

test("check writes the plan step", () => {
	const repo = gitRepo();
	const plan = path.join(repo, "docs", "superpowers", "plans", "x.md");
	const state = path.join(repo, ".superpowers", "stages", "x", "plan.json");
	mkdirSync(path.dirname(plan), { recursive: true });
	mkdirSync(path.dirname(state), { recursive: true });
	const stepAfter = (fixtureName) => {
		writeFileSync(plan, readFileSync(fixture(fixtureName), "utf8"));
		writeFileSync(state, JSON.stringify({ status: "running", step: "write" }));
		run(["check", plan], { cwd: repo });
		return JSON.parse(readFileSync(state, "utf8")).step;
	};
	assert.equal(stepAfter("good.md"), "review");
	assert.equal(stepAfter("no-model.md"), "check");
});

function analyzerRepo(files, planText) {
	const repo = gitRepo();
	const all = { ...files, "docs/superpowers/plans/x.md": planText };
	for (const [name, content] of Object.entries(all)) {
		mkdirSync(path.dirname(path.join(repo, name)), { recursive: true });
		writeFileSync(path.join(repo, name), content);
		spawnSync("git", ["-C", repo, "add", name]);
	}
	return { repo, plan: path.join(repo, "docs", "superpowers", "plans", "x.md") };
}

function analyzerPlan({ checks = "make check", analyzers = "", modify = ["Makefile"], spec = "" }) {
	const files = modify.map((f) => `- Modify: \`${f}\`\n`).join("");
	return (
		`**Checks:** \`${checks}\`\n${TITLE}${spec}\n### Task 1: T\n\n**Model:** sonnet\n**Depends on:** none\n${analyzers}\n` +
		`**Files:**\n${files}\n- [ ] **Step 1: Write the failing test**\n\nExpected: FAIL\n`
	);
}

const PY_FILES = {
	"a.py": "x = 1\n",
	Makefile: "check:\n\tmypy .\n\tpython3 copy_check.py check\n",
	"copy_check.py": readFileSync(path.join(here, "..", "claude", "tools", "copy_check.py"), "utf8"),
	"known-copies.json": '{"version": 1, "entries": []}\n',
};
const MISSING_PY = ["python-ruff-format", "python-ruff-check", "python-ruff-rules", "python-mypy-strict"];
const taskLines = (res) => res.stdout.split("\n").filter((l) => l.startsWith("Task 1:"));
const SKIP_LINE =
	"Analyzers: to skip the analyzer check for this cycle, the owner runs python3 ~/.claude/tools/stage.py spec approve no-analyzers --spec";

test("check names a configuration item that Task 1 does not name", () => {
	const analyzers = "**Analyzers:** python-ruff-format, python-ruff-check, python-ruff-rules, python-mypy\n";
	const spec = "**Spec:** `docs/superpowers/specs/x-design.md`\n";
	const { repo, plan } = analyzerRepo(PY_FILES, analyzerPlan({ analyzers, spec }));
	const res = run(["check", plan], { cwd: repo });
	assert.equal(res.status, 1, res.stdout + res.stderr);
	assert.deepEqual(res.stdout.split("\n").filter(Boolean), [
		"Task 1: Analyzers: does not name the missing item python-mypy-strict",
		`${SKIP_LINE} docs/superpowers/specs/x-design.md`,
	]);
});

test("check prints the skip line with the spec placeholder when the plan names no spec", () => {
	const { repo, plan } = analyzerRepo(PY_FILES, analyzerPlan({}));
	const res = run(["check", plan], { cwd: repo });
	assert.ok(res.stdout.split("\n").includes(`${SKIP_LINE} <spec>`), res.stdout);
});

test("check passes when Task 1 names every item and the called file", () => {
	const analyzers = `**Analyzers:** ${MISSING_PY.join(", ")}\n`;
	const { repo, plan } = analyzerRepo(PY_FILES, analyzerPlan({ analyzers }));
	const res = run(["check", plan], { cwd: repo });
	assert.equal(res.status, 0, res.stdout + res.stderr);
	assert.equal(res.stdout, "Graph: 1 tasks, longest chain 1: 1\n");
});

test("check needs the called file in the Modify line of Task 1", () => {
	const analyzers = `**Analyzers:** ${MISSING_PY.join(", ")}\n`;
	const { repo, plan } = analyzerRepo(PY_FILES, analyzerPlan({ analyzers, modify: ["a.py"] }));
	const res = run(["check", plan], { cwd: repo });
	assert.equal(res.status, 1, res.stdout + res.stderr);
	assert.deepEqual(taskLines(res), [
		"Task 1: Modify: does not name Makefile, which the Checks: command calls for python-ruff-format",
		"Task 1: Modify: does not name Makefile, which the Checks: command calls for python-ruff-check",
	]);
});

test("check reports an analyzer that the Checks line cannot reach", () => {
	const analyzers = "**Analyzers:** python-ruff-rules, python-mypy-strict\n";
	const { repo, plan } = analyzerRepo(PY_FILES, analyzerPlan({ checks: "pytest", analyzers }));
	const res = run(["check", plan], { cwd: repo });
	assert.equal(res.status, 1, res.stdout + res.stderr);
	const lines = res.stdout.split("\n");
	assert.ok(lines.includes("Checks: does not run mypy; add it to the Checks: line"), res.stdout);
	assert.ok(lines.includes("Checks: does not run ruff format --check; add it to the Checks: line"), res.stdout);
	assert.ok(!res.stdout.includes("python-mypy\n"));
	assert.deepEqual(taskLines(res), []);
});

test("check carries an error of practices-check", () => {
	const { repo, plan } = analyzerRepo({ ...PY_FILES, "pyproject.toml": "" }, analyzerPlan({}));
	const res = run(["check", plan], { cwd: repo });
	assert.equal(res.status, 1, res.stdout + res.stderr);
	assert.match(res.stdout, /^practices-check: pyproject\.toml: the file is empty/m);
});

function writeRecord(repo, content) {
	const record = path.join(repo, ".superpowers", "stages", "x", "spec.json");
	mkdirSync(path.dirname(record), { recursive: true });
	writeFileSync(record, content);
}

test("check skips the analyzers that the owner declined", () => {
	const { repo, plan } = analyzerRepo(PY_FILES, analyzerPlan({}));
	writeRecord(repo, JSON.stringify({ approvals: { "no-analyzers": { at: "now" } } }));
	const res = run(["check", plan], { cwd: repo });
	assert.equal(res.status, 0, res.stdout + res.stderr);
	assert.equal(
		res.stdout,
		"Analyzers: declined by the owner for this cycle\nGraph: 1 tasks, longest chain 1: 1\n",
	);
});

for (const [name, content] of [
	["malformed", "{"],
	["not an object", "[]"],
	["without the approval", JSON.stringify({ approvals: { contract: {} } })],
]) {
	test(`check runs the analyzers when the record is ${name}`, () => {
		const { repo, plan } = analyzerRepo(PY_FILES, analyzerPlan({}));
		writeRecord(repo, content);
		const res = run(["check", plan], { cwd: repo });
		assert.equal(res.status, 1, res.stdout + res.stderr);
		assert.match(res.stdout, /^Task 1: Analyzers: does not name the missing item/m);
		assert.ok(!res.stdout.includes("declined"));
	});
}

const ANALYZER_FORMS = [
	["bold with a space", (ids) => `**Analyzers:** ${ids.join(", ")}`],
	["plain with a space", (ids) => `Analyzers: ${ids.join(", ")}`],
	["irregular spaces", (ids) => `**Analyzers:**  ${ids.join(" ,")}`],
	["no spaces", (ids) => `Analyzers: ${ids.join(",")}`],
];
for (const [name, form] of ANALYZER_FORMS) {
	test(`check reads every form of the Analyzers line: ${name}`, () => {
		const left = MISSING_PY.filter((id) => id !== "python-mypy-strict");
		const { repo, plan } = analyzerRepo(PY_FILES, analyzerPlan({ analyzers: `${form(left)}\n` }));
		const res = run(["check", plan], { cwd: repo });
		assert.deepEqual(taskLines(res), [
			"Task 1: Analyzers: does not name the missing item python-mypy-strict",
		]);
	});
}

function fakePython(script) {
	const bin = mkdtempSync(path.join(tmpdir(), "plan-check-bin-"));
	writeFileSync(path.join(bin, "python3"), script, { mode: 0o755 });
	return { PATH: `${bin}:${process.env.PATH}` };
}

test("check fails on a practices-check crash", () => {
	const { repo, plan } = analyzerRepo(PY_FILES, analyzerPlan({}));
	const res = run(["check", plan], { cwd: repo, env: fakePython("#!/bin/sh\necho boom >&2\nexit 1\n") });
	assert.equal(res.status, 1, res.stdout + res.stderr);
	assert.match(res.stdout, /^practices-check: unexpected output: exit 1$/m);
});

test("check fails on a practices-check line that matches no form", () => {
	const { repo, plan } = analyzerRepo(PY_FILES, analyzerPlan({}));
	const res = run(["check", plan], { cwd: repo, env: fakePython("#!/bin/sh\necho strange\nexit 1\n") });
	assert.match(res.stdout, /^practices-check: unexpected output: strange$/m);
});

test("check passes the stderr of practices-check through", () => {
	const files = {
		"a.ts": "export const a = 1;\n",
		"tsconfig.json": JSON.stringify({ extends: "@tsconfig/strictest" }),
	};
	const { repo, plan } = analyzerRepo(files, analyzerPlan({}));
	const res = run(["check", plan], { cwd: repo });
	assert.match(res.stderr, /practices-check: tsconfig\.json extends @tsconfig\/strictest; run npm install to check it/);
});

test("check reports a plan outside git", () => {
	const dir = mkdtempSync(path.join(tmpdir(), "plan-check-plain-"));
	const plan = path.join(dir, "x.md");
	writeFileSync(plan, analyzerPlan({}));
	const res = run(["check", plan]);
	assert.equal(res.status, 1, res.stdout + res.stderr);
	assert.match(
		res.stdout,
		/^Plan head: the plan is not inside a git repository; the analyzer check needs one$/m,
	);
});

test("check reports an open TODO.md item for a file of the plan", () => {
	const plan = fixture("good.md");
	writeFileSync(
		path.join(path.dirname(plan), "TODO.md"),
		"## Minor findings\n\n- Parser drops a line (c1): text. Where: src/parser.py:3.\n",
	);
	const res = run(["check", plan]);
	assert.equal(res.status, 1, res.stdout + res.stderr);
	assert.match(res.stdout, /^Task 1: changes src\/parser\.py, named by the open TODO\.md item "Parser drops a line \(c1\)"/m);
});

test("check passes a plan whose head skips the open TODO.md item", () => {
	const plan = fixture("good.md");
	writeFileSync(plan, readFileSync(plan, "utf8").replace("## Pre-flight probes", "Skips TODO: Parser drops a line (c1): the plan does not touch that line\n\n## Pre-flight probes"));
	writeFileSync(
		path.join(path.dirname(plan), "TODO.md"),
		"## Minor findings\n\n- Parser drops a line (c1): text. Where: src/parser.py:3.\n",
	);
	const res = run(["check", plan]);
	assert.equal(res.status, 0, res.stdout + res.stderr);
});

function planWith(command, { inHead = false } = {}) {
	const good = readFileSync(path.join(here, "fixtures", "plans", "good.md"), "utf8");
	const text = inHead
		? good.replace("**Checks:** `make test`", `**Checks:** \`${command} && make test\``)
		: good.replace("- [ ] **Step 3: Implement** the parser.", `- [ ] **Step 3: Implement** the parser; run \`${command}\`.`);
	const file = path.join(gitRepo(), "plan.md");
	writeFileSync(file, text);
	return file;
}

const MACHINE_WIDE = [
	"python3 -m pip install tree-sitter==0.27.0",
	"python -m pip install --require-hashes -r requirements.txt",
	"pip install six",
	"pip3 install six",
	"sudo pip install six",
	"sudo -H pip install six",
	"python3.12 -m pip install six",
	"/usr/bin/python3 -m pip install six",
	"/usr/local/bin/pip install six",
	"pip -q install six",
	"pip3.12 install six",
	"python3 -m pip --quiet install six",
	"/usr/local/bin/npm install -g jscpd",
	"npm install -g jscpd",
	"npm i -g jscpd",
	"npm install --global jscpd",
	"cargo install ripgrep",
	"gem install rake",
	"npm -g install jscpd",
	"npm --global i jscpd",
	"pnpm add -g jscpd",
	"pnpm -g install jscpd",
	"yarn global add jscpd",
	"pipx install ruff",
	"go install golang.org/x/tools/cmd/goimports@latest",
];

const PROJECT_LOCAL = [
	".venv/bin/python -m pip install --require-hashes -r requirements.txt",
	".venv/bin/pip install six",
	"/Users/me/repo/.venv/bin/python -m pip install six",
	"venv/bin/pip -q install six",
	"uv pip install six",
	"npm ci",
	"npm install --save-dev --save-exact jscpd@5.4.3",
	"cargo build",
	"brew install jq",
	"pnpm install",
	"yarn add --dev jscpd",
];

for (const command of MACHINE_WIDE) {
	test(`check refuses a machine-wide install: ${command}`, () => {
		const res = run(["check", planWith(command)]);
		assert.equal(res.status, 1, res.stdout + res.stderr);
		assert.match(res.stdout, /^Task 1: .* installs into a machine-wide place that the sandbox does not let a session write; /m);
	});
}

for (const command of PROJECT_LOCAL) {
	test(`check accepts a project install: ${command}`, () => {
		const res = run(["check", planWith(command)]);
		assert.equal(res.status, 0, res.stdout + res.stderr);
	});
}

test("check refuses a machine-wide install in the Checks line", () => {
	const res = run(["check", planWith("pip install six", { inHead: true })]);
	assert.equal(res.status, 1, res.stdout + res.stderr);
	assert.match(res.stdout, /^Plan head: "pip install" installs into a machine-wide place/m);
});

test("check accepts a machine-wide install inside a code fence", () => {
	const good = readFileSync(path.join(here, "fixtures", "plans", "good.md"), "utf8");
	const step = "- [ ] **Step 3: Implement** the parser.\n\n```yaml\n      - run: python3 -m pip install -r requirements.txt\n```";
	const file = path.join(gitRepo(), "plan.md");
	writeFileSync(file, good.replace("- [ ] **Step 3: Implement** the parser.", step));
	const res = run(["check", file]);
	assert.equal(res.status, 0, res.stdout + res.stderr);
});
