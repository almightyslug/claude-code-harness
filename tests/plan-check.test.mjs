import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const tool = path.join(here, "..", "claude", "tools", "plan-check.mjs");
const fixture = (name) => path.join(here, "fixtures", "plans", name);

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
	assert.equal(res.stdout.trim(), "");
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

function onePlan(modelText, extra = "", head = "**Checks:** `make test`\n\n") {
	const dir = mkdtempSync(path.join(tmpdir(), "plan-check-one-"));
	const file = path.join(dir, "plan.md");
	writeFileSync(
		file,
		`${head}### Task 1: T\n\n**Model:** ${modelText}\n${extra}\n**Files:**\n- Modify: \`docs/notes.md\`\n`,
	);
	return file;
}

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
		const res = run(["check", onePlan("sonnet", "", head)]);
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
	const res = run(["check", onePlan("sonnet", "Checks: make test\n", "")]);
	assert.equal(res.status, 1);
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
	assert.match(res.stdout, /^Task 5: No test: settings change$/m);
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
