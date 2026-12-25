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

function modelsHome() {
	const home = mkdtempSync(path.join(tmpdir(), "plan-check-home-"));
	mkdirSync(path.join(home, ".claude", "workflow"), { recursive: true });
	copyFileSync(modelsSource, path.join(home, ".claude", "workflow", "models.json"));
	return home;
}

function run(args, { cwd, env } = {}) {
	const base = { ...process.env };
	delete base.CLAUDE_CODE_SESSION_ID;
	return spawnSync("node", [tool, ...args], {
		cwd,
		env: { ...base, HOME: modelsHome(), ...env },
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

for (const [name, defect] of [
	["no-model.md", "Task 2: no Model: line"],
	["no-files.md", "Task 3: no file list"],
	["no-failing-test.md", "Task 4: no failing test"],
]) {
	test(`check reports the defect of ${name}`, () => {
		const res = run(["check", fixture(name)]);
		assert.equal(res.status, 1);
		assert.ok(res.stdout.split("\n").includes(defect), res.stdout);
	});
}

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
	["list with spaces", [[1, NONE], [2, NONE], [3, "Depends on: 1, 2\n"]], null],
	["no line", [[1, NONE], [2, ""]], ["Task 2: no Depends on: line"]],
	["range", [[1, NONE], [2, NONE], [3, NONE], [4, NONE], [5, "Depends on: 2-4\n"]], [BAD_VALUE(5, "2-4")]],
	["later task", [[1, NONE], [2, "Depends on: 3\n"], [3, NONE]], ["Task 2: Depends on: names task 3; only earlier tasks are allowed"]],
	["missing and later", [[1, NONE], [2, "Depends on: 9\n"]], ["Task 2: Depends on: names task 9; the plan has no task 9"]],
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

const MODEL_CASES = [
	["opus (integration)", null],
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

test("check needs a Checks line in the plan head", () => {
	const res = run(["check", onePlan("sonnet", "", `${TITLE}\n`)]);
	assert.equal(res.status, 1);
	assert.equal(res.stdout.trim(), "Plan head: no Checks: line with the local test command of the repo");
});

test("check needs a command in a Full checks line", () => {
	const res = run(["check", onePlan("sonnet", "", `${CHECKS}**Full checks:** \n${TITLE}\n`)]);
	assert.equal(res.status, 1);
	assert.equal(res.stdout.trim(), "Plan head: the Full checks: line has no command");
});

const NO_TITLE = "Plan head: no Pull request title: line";
const BAD_TITLE =
	'Plan head: the Pull request title: "The limits Implementation Plan" does not start with a Conventional Commits type, for example "feat(server): show the build times"';
const TITLE_CASES = [
	["", NO_TITLE],
	["**Pull request title:** `The limits Implementation Plan`\n", BAD_TITLE],
];
for (const [line, defect] of TITLE_CASES) {
	test(`check reads the Pull request title line: ${JSON.stringify(line)}`, () => {
		const res = run(["check", onePlan("sonnet", "", `${CHECKS}${line}\n`)]);
		assert.equal(res.status, 1, res.stdout + res.stderr);
		assert.equal(res.stdout.trim(), defect);
	});
}

test("check reads the Review line", () => {
	const ok = run(["check", onePlan("sonnet", "**Review:** risky\n")]);
	assert.equal(ok.status, 0, ok.stdout + ok.stderr);
	const bad = run(["check", onePlan("sonnet", "Review: careful\n")]);
	assert.equal(bad.status, 1);
	assert.equal(bad.stdout.trim(), 'Task 1: Review: line "careful"; the only value is risky');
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

function filesOf(items) {
	const planFile = path.join(mkdtempSync(path.join(tmpdir(), "plan-")), "p.md");
	writeFileSync(planFile, `### Task 1: T\n\n**Files:**\n${items}\n`);
	const res = run(["files", planFile, "1"]);
	assert.equal(res.status, 0, res.stderr);
	return res.stdout.split("\n").filter(Boolean);
}

const FILES_LINES = [
	["- Modify: `~/.claude/hooks/report_gate.py:10,118`", ["~/.claude/hooks/report_gate.py"]],
	[
		"- Test: `tests/test_report_gate.py:244`, `tests/harness.test.mjs` (create), `tests/text-lint.test.mjs`",
		["tests/test_report_gate.py", "tests/harness.test.mjs", "tests/text-lint.test.mjs"],
	],
	[
		"- Modify: `~/.claude/tools/stage.py` (`write_state`, `start`, new command `step`)",
		["~/.claude/tools/stage.py"],
	],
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

const ANALYZER_PLAN =
	`**Checks:** \`make check\`\n${TITLE}\n### Task 1: T\n\n**Model:** sonnet\n**Depends on:** none\n\n` +
	"**Files:**\n- Modify: `Makefile`\n\n- [ ] **Step 1: Write the failing test**\n\nExpected: FAIL\n";

const PY_FILES = {
	"a.py": "x = 1\n",
	Makefile: "check:\n\tmypy .\n\tpython3 copy_check.py check\n",
	"copy_check.py": readFileSync(path.join(here, "..", "claude", "tools", "copy_check.py"), "utf8"),
	"known-copies.json": '{"version": 1, "entries": []}\n',
};

test("check recommends each missing analyzer and passes", () => {
	const { repo, plan } = analyzerRepo(PY_FILES, ANALYZER_PLAN);
	const res = run(["check", plan], { cwd: repo });
	assert.equal(res.status, 0, res.stdout + res.stderr);
	const lines = res.stdout.split("\n").filter(Boolean);
	assert.equal(lines.pop(), "Graph: 1 tasks, longest chain 1: 1");
	assert.deepEqual(
		lines.map((line) => line.match(/^Recommended: missing (\S+) \(/)?.[1]),
		["python-ruff-format", "python-ruff-check", "python-ruff-rules", "python-mypy-strict"],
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

const GOOD = readFileSync(path.join(here, "fixtures", "plans", "good.md"), "utf8");
const STEP = "- [ ] **Step 3: Implement** the parser.";
const inStep = (command) => GOOD.replace(STEP, `- [ ] **Step 3: Implement** the parser; run \`${command}\`.`);
const inHead = (command) => GOOD.replace("**Checks:** `make test`", `**Checks:** \`${command} && make test\``);
const inFence = (command) => GOOD.replace(STEP, `${STEP}\n\n\`\`\`yaml\n      - run: ${command}\n\`\`\``);

function planFile(text) {
	const file = path.join(gitRepo(), "plan.md");
	writeFileSync(file, text);
	return file;
}

for (const [command, place, start] of [
	["python3 -m pip install tree-sitter==0.27.0", inStep, "Task 1: "],
	["npm install -g jscpd", inStep, "Task 1: "],
	["cargo install ripgrep", inStep, "Task 1: "],
	["pip install six", inHead, "Plan head: "],
]) {
	test(`check refuses a machine-wide install: ${command}`, () => {
		const res = run(["check", planFile(place(command))]);
		assert.equal(res.status, 1, res.stdout + res.stderr);
		assert.ok(
			res.stdout.split("\n").some((line) => line.startsWith(start) && line.includes(" installs into a machine-wide place")),
			res.stdout,
		);
	});
}

for (const [command, place] of [
	[".venv/bin/python -m pip install --require-hashes -r requirements.txt", inStep],
	["npm install --save-dev --save-exact jscpd@5.4.3", inStep],
	["uv pip install six", inStep],
	["python3 -m pip install -r requirements.txt", inFence],
]) {
	test(`check accepts an install in the project or in a code fence: ${command}`, () => {
		const res = run(["check", planFile(place(command))]);
		assert.equal(res.status, 0, res.stdout + res.stderr);
	});
}
