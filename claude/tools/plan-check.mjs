#!/usr/bin/env node
// Checks the format of an implementation plan and writes a session focus file from one task.
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { openItems, planHead, todoDefects } from "./todo-check.mjs";

const TOOLS_DIR = path.dirname(fileURLToPath(import.meta.url));
const STAGE_TOOL = path.join(TOOLS_DIR, "stage.py");
const PRACTICES_TOOL = path.join(TOOLS_DIR, "practices-check.py");
const MAX_MODELS_BYTES = 1_000_000;
const MAX_RECORD_BYTES = 1_000_000;
const PATH_ITEM = /^-\s+(Create|Modify|Test|Delete):\s*(.*)$/;

/** Pairs each line with its code fence state; a fence marker line counts as fenced. */
function fencedLines(lines) {
	let inFence = false;
	return lines.map((line) => {
		if (line.startsWith("```")) inFence = !inFence;
		return { line, fenced: inFence };
	});
}

/** Splits the plan text into its `### Task N:` blocks. */
function parseTasks(text) {
	const tasks = [];
	let current = null;
	for (const { line, fenced } of fencedLines(text.split("\n"))) {
		const heading = fenced ? null : line.match(/^### Task (\d+):\s*(.*?)\s*$/);
		if (heading) {
			current = { number: Number(heading[1]), title: heading[2], lines: [] };
			tasks.push(current);
		} else if (!fenced && /^#{1,2} /.test(line)) {
			current = null;
		} else if (current) {
			current.lines.push(line);
		}
	}
	return tasks;
}

function itemPaths(rest) {
	const entries = rest.replace(/\([^)]*\)/g, "");
	return [...entries.matchAll(/`([^`]+)`/g)].map((m) =>
		m[1].replace(/:\d+(?:[-,]\d+)*$/, ""),
	);
}

/** Returns the allowed first words of a Model line: the implementer models, then orchestrator. */
function allowedModelWords() {
	const file = path.join(os.homedir(), ".claude", "workflow", "models.json");
	const bad = (defect) => fail(`plan-check.mjs: ${file}: ${defect}`);
	if (!existsSync(file)) bad("the file does not exist");
	const size = statSync(file).size;
	if (size === 0) bad("the file is empty");
	if (size > MAX_MODELS_BYTES) bad("the file is larger than 1 MB");
	let data;
	try {
		data = JSON.parse(readFileSync(file, "utf8"));
	} catch {
		bad("not valid JSON");
	}
	if (data === null || typeof data !== "object" || Array.isArray(data)) bad("not a JSON object");
	if (!Array.isArray(data.roles)) bad("no roles list");
	const models = data.roles.filter((r) => r.agent === "implementer").map((r) => r.model);
	return [...new Set(models)].sort().concat("orchestrator");
}

/** Reads the model line, the file list and the test markers of one task. */
function describeTask(task) {
	const files = [];
	const tests = [];
	const modified = [];
	const analyzers = [];
	const noTest = [];
	let model = null;
	let review = null;
	const depends = [];
	let inFiles = false;
	for (const { line, fenced } of fencedLines(task.lines)) {
		if (fenced) continue;
		const dependsLine = line.match(/^\**Depends on:\**\s*(.*)$/);
		if (dependsLine) depends.push(dependsLine[1].trim());
		const modelLine = line.match(/^\**Model:\**\s*(.*)$/);
		if (modelLine) model = modelLine[1];
		const reviewLine = line.match(/^\**Review:\**\s*(.*)$/);
		if (reviewLine) review = reviewLine[1].trim();
		const analyzersLine = line.match(/^\**Analyzers:\**\s*(.*)$/);
		if (analyzersLine)
			analyzers.push(...analyzersLine[1].split(",").map((a) => a.trim()).filter(Boolean));
		if (/^\*\*Files:\*\*/.test(line)) {
			inFiles = true;
			continue;
		}
		const noTestLine = line.match(/^[-*\s]*No test:\s*(.+)$/);
		if (noTestLine) noTest.push(noTestLine[1].trim());
		const item = line.match(PATH_ITEM);
		if (inFiles && item) {
			const paths = itemPaths(item[2]);
			files.push(...paths);
			if (item[1] === "Test") tests.push(...paths);
			if (item[1] === "Modify") modified.push(...paths);
		} else if (inFiles && !/^-\s+Run:/.test(line) && line.trim() !== "") {
			inFiles = false;
		}
	}
	const body = task.lines.join("\n");
	const failingTest =
		/Write the failing tests?/i.test(body) && /Expected: FAIL/.test(body);
	return { model, review, depends, files, tests, modified, analyzers, noTest, failingTest };
}

const CHECKS_LINE = /^\**Checks:\**[ \t]*`?([^`\s*].*)$/;
const TITLE_LINE = /^\**Pull request title:\**[ \t]*`?([^`\s*].*)$/;
const COMMIT_SUBJECT =
	/^(?:feat|fix|docs|refactor|test|perf|build|ci|chore|style|revert)(?:\([^()]+\))?!?: \S/;

/** Returns the value of a line in the plan head, without backticks, or null. */
function headValue(text, pattern) {
	for (const { line, fenced } of fencedLines(text.split("\n"))) {
		if (fenced) continue;
		if (/^#+[ \t]+Task[ \t]+[0-9]+/.test(line)) return null;
		const match = line.match(pattern);
		if (match) return match[1].split("`")[0].trim();
	}
	return null;
}

function titleDefects(title) {
	if (title === null) return ["Plan head: no Pull request title: line"];
	if (COMMIT_SUBJECT.test(title)) return [];
	return [
		`Plan head: the Pull request title: "${title}" does not start with a Conventional Commits type, for example "feat(server): show the build times"`,
	];
}

/** Parses a Depends on value: [] for none, the task numbers of a list of distinct numbers, else null. */
function parseDepends(value) {
	if (/^none$/i.test(value)) return [];
	if (!/^\d+(?:\s*,\s*\d+)*$/.test(value)) return null;
	const numbers = value.split(",").map((n) => Number(n.trim()));
	return new Set(numbers).size === numbers.length ? numbers : null;
}

function dependsDefects(label, number, depends, known) {
	if (depends.length === 0) return [`${label}: no Depends on: line`];
	if (depends.length > 1) return [`${label}: more than one Depends on: line`];
	const numbers = parseDepends(depends[0]);
	if (numbers === null)
		return [`${label}: Depends on: value "${depends[0]}" is not none or a list of distinct task numbers`];
	const defects = [];
	for (const m of numbers) {
		if (!known.has(m)) defects.push(`${label}: Depends on: names task ${m}; the plan has no task ${m}`);
		else if (m >= number)
			defects.push(`${label}: Depends on: names task ${m}; only earlier tasks are allowed`);
	}
	return defects;
}

function gitOutput(args, cwd) {
	const done = spawnSync("git", args, { cwd, encoding: "utf8" });
	return done.status === 0 ? done.stdout.trim() : null;
}

/** Tells whether the spec record of the plan holds the owner approval no-analyzers. */
function analyzersDeclined(planPath) {
	const common = gitOutput(
		["rev-parse", "--path-format=absolute", "--git-common-dir"],
		path.dirname(path.resolve(planPath)),
	);
	if (common === null) return false;
	const stem = path.basename(planPath, ".md");
	const record = path.join(path.dirname(common), ".superpowers", "stages", stem, "spec.json");
	try {
		if (statSync(record).size > MAX_RECORD_BYTES) return false;
		const approvals = JSON.parse(readFileSync(record, "utf8"))?.approvals;
		return (
			approvals !== null && typeof approvals === "object" && Object.hasOwn(approvals, "no-analyzers")
		);
	} catch {
		return false;
	}
}

const CONFIG_LINE = /^missing (\S+) \(configuration\): [^:]*: .+$/;
const COMMAND_LINE =
	/^missing (\S+) \(command\): [^:]*: add (.+) to the check command; the command calls (.+)$/;
const NO_CALLED_FILE = "no repository file";

/** Turns the exit-1 lines of practices-check.py into defects. */
function missingItemDefects(lines, task) {
	const defects = [];
	for (const line of lines) {
		const config = line.match(CONFIG_LINE);
		const command = line.match(COMMAND_LINE);
		if (!config && !command) {
			defects.push(`practices-check: unexpected output: ${line}`);
			continue;
		}
		const id = (config ?? command)[1];
		if (command && command[3] === NO_CALLED_FILE) {
			defects.push(`Checks: does not run ${command[2]}; add it to the Checks: line`);
			continue;
		}
		if (!task.analyzers.includes(id))
			defects.push(`Task 1: Analyzers: does not name the missing item ${id}`);
		if (!command) continue;
		for (const file of command[3].split(", ")) {
			if (!task.modified.includes(file))
				defects.push(
					`Task 1: Modify: does not name ${file}, which the Checks: command calls for ${id}`,
				);
		}
	}
	return defects;
}

/** Runs practices-check.py for the plan; returns its defects and whether the owner may decline them. */
function analyzerDefects(planPath, checks, task) {
	const root = gitOutput(["rev-parse", "--show-toplevel"], path.dirname(path.resolve(planPath)));
	if (root === null)
		return {
			defects: ["Plan head: the plan is not inside a git repository; the analyzer check needs one"],
			skippable: false,
		};
	const done = spawnSync("python3", [PRACTICES_TOOL, root, "--checks", checks], {
		encoding: "utf8",
		stdio: ["ignore", "pipe", "inherit"],
	});
	const out = (done.stdout ?? "").replace(/\n$/, "");
	const lines = out.split("\n").filter(Boolean);
	if (done.status === 0) return { defects: [], skippable: false };
	if (done.status === 2 && out !== "") return { defects: [out], skippable: false };
	if (done.status === 1 && lines.length > 0)
		return { defects: missingItemDefects(lines, task), skippable: true };
	return {
		defects: [`practices-check: unexpected output: exit ${done.status ?? done.signal ?? "none"}`],
		skippable: false,
	};
}

function specPathOf(text) {
	for (const { line, fenced } of fencedLines(text.split("\n"))) {
		if (fenced) continue;
		const match = line.match(/^\**Spec:\**\s*`?([^`\s]+)`?/);
		if (match) return match[1];
	}
	return "<spec>";
}

const MACHINE_WIDE_INSTALLS = [
	/(?<![\w.-])(?<!venv\/bin\/)(?:sudo\s+(?:-\w+\s+)*)?(?<!\buv\s)(?<!-m\s)(?:python3?(?:\.\d+)?\s+-m\s+pip|pip3?(?:\.\d+)?)(?:\s+-{1,2}[\w-]+)*\s+install\b/,
	/(?<![\w.-])(?<!venv\/bin\/)p?npm\s+(?:(?:install|i|add)\b[^`;&|]*?\s(?:-g|--global)|(?:-g|--global)\s+(?:install|i|add))\b/,
	/(?<![\w.-])(?:(?:cargo|gem|go|pipx)\s+install|yarn\s+global\s+add)\b/,
];
const INSTALL_HINT =
	"installs into a machine-wide place that the sandbox does not let a session write; install into the project (.venv/bin/python -m pip, npm ci, npm install without -g) and call the tool from there; a command for CI goes inside a code fence";

/** Returns a defect for each command outside a code fence that installs a package for the whole machine. */
function installDefects(label, lines) {
	return fencedLines(lines)
		.filter(({ fenced }) => !fenced)
		.flatMap(({ line }) => MACHINE_WIDE_INSTALLS.map((pattern) => line.match(pattern)).filter(Boolean))
		.map((match) => `${label}: "${match[0]}" ${INSTALL_HINT}`);
}

/** Returns the defects, the skip line, the No test lines and the decline flag of a plan. */
function checkPlan(text, planPath) {
	const allowed = allowedModelWords();
	const defects = [];
	const checks = headValue(text, CHECKS_LINE);
	if (checks === null)
		defects.push("Plan head: no Checks: line with the local test command of the repo");
	defects.push(...titleDefects(headValue(text, TITLE_LINE)));
	defects.push(...installDefects("Plan head", planHead(text)));
	const reasons = [];
	const tasks = parseTasks(text);
	const known = new Set(tasks.map((t) => t.number));
	const infos = [];
	const seen = new Set();
	const repeated = new Set();
	for (const { number } of tasks) {
		if (seen.has(number)) repeated.add(number);
		seen.add(number);
	}
	for (const number of repeated)
		defects.push(`Task ${number}: the number is used by more than one task`);
	for (const task of tasks) {
		const info = describeTask(task);
		infos.push(info);
		const label = `Task ${task.number}`;
		if (info.model === null) defects.push(`${label}: no Model: line`);
		else {
			const word = info.model.match(/^\s*([A-Za-z0-9-]+)/)?.[1] ?? "";
			if (!allowed.includes(word))
				defects.push(
					`${label}: the Model: line starts with "${word}"; allowed: ${allowed.join(", ")}`,
				);
		}
		if (info.review !== null && info.review !== "risky")
			defects.push(`${label}: Review: line "${info.review}"; the only value is risky`);
		defects.push(...dependsDefects(label, task.number, info.depends, known));
		if (info.files.length === 0) defects.push(`${label}: no file list`);
		defects.push(...installDefects(label, task.lines));
		for (const reason of info.noTest) reasons.push(`${label}: No test: ${reason}`);
		const needsTest = info.files.some((f) => !f.toLowerCase().endsWith(".md"));
		if (needsTest && !info.failingTest && info.noTest.length === 0)
			defects.push(`${label}: no failing test`);
	}
	const withFiles = tasks.map((task, i) => ({ ...task, files: infos[i].files }));
	defects.push(...todoDefects(openItems(planPath), planHead(text), withFiles));
	let skip = null;
	const declined = checks !== null && analyzersDeclined(planPath);
	if (checks !== null && !declined) {
		const taskOne = infos[tasks.findIndex((t) => t.number === 1)] ?? { analyzers: [], modified: [] };
		const found = analyzerDefects(planPath, checks, taskOne);
		defects.push(...found.defects);
		if (found.skippable && found.defects.length > 0)
			skip = `Analyzers: to skip the analyzer check for this cycle, the owner runs python3 ~/.claude/tools/stage.py spec approve no-analyzers --spec ${specPathOf(text)}`;
	}
	const graph =
		defects.length === 0
			? graphLine(
					tasks.map((task, i) => ({
						number: task.number,
						depends: parseDepends(infos[i].depends[0]),
						files: infos[i].files,
					})),
				)
			: null;
	return { defects, skip, reasons, declined, graph };
}

/** Describes the longest chain of dependent tasks, or returns null for an empty plan. */
function graphLine(tasks) {
	const sorted = [...tasks].sort((a, b) => a.number - b.number);
	const length = new Map();
	const previous = new Map();
	for (const task of sorted) {
		const predecessors = new Set(task.depends);
		for (const other of sorted) {
			if (other.number < task.number && other.files.some((f) => task.files.includes(f)))
				predecessors.add(other.number);
		}
		let best = null;
		for (const p of [...predecessors].sort((a, b) => a - b)) {
			if (best === null || length.get(p) > length.get(best)) best = p;
		}
		length.set(task.number, 1 + (best === null ? 0 : length.get(best)));
		previous.set(task.number, best);
	}
	let end = null;
	for (const task of sorted) {
		if (end === null || length.get(task.number) > length.get(end)) end = task.number;
	}
	if (end === null) return null;
	const chain = [];
	for (let n = end; n !== null; n = previous.get(n)) chain.unshift(n);
	return `Graph: ${sorted.length} tasks, longest chain ${chain.length}: ${chain.join("-")}`;
}

function fail(message) {
	process.stderr.write(`${message}\n`);
	process.exit(2);
}

function setPlanStep(value, planPath) {
	spawnSync("python3", [STAGE_TOOL, "step", value, "--plan", planPath], { stdio: "ignore" });
}

function runCheck(planPath) {
	setPlanStep("check", planPath);
	const { defects, skip, reasons, declined, graph } = checkPlan(
		readFileSync(planPath, "utf8"),
		planPath,
	);
	const lines = [...defects];
	if (skip) lines.push(skip);
	lines.push(...reasons);
	if (declined) lines.push("Analyzers: declined by the owner for this cycle");
	if (!defects.length && graph) lines.push(graph);
	if (lines.length) process.stdout.write(`${lines.join("\n")}\n`);
	if (defects.length) process.exit(1);
	setPlanStep("review", planPath);
	process.exit(0);
}

function runFocus(planPath, taskNumber, symptom) {
	const sessionId = process.env.CLAUDE_CODE_SESSION_ID;
	if (!sessionId) fail("CLAUDE_CODE_SESSION_ID is not set");
	const task = parseTasks(readFileSync(planPath, "utf8")).find(
		(t) => t.number === Number(taskNumber),
	);
	if (!task) fail(`Task ${taskNumber} is not in the plan`);
	const info = describeTask(task);
	const root = execFileSync("git", ["rev-parse", "--show-toplevel"], {
		encoding: "utf8",
	}).trim();
	const target = path.join(root, ".claude", "focus", `${sessionId}.json`);
	mkdirSync(path.dirname(target), { recursive: true });
	const contract = {
		symptom,
		task: task.title,
		files: info.files,
		tests: info.tests,
		widened: [],
	};
	writeFileSync(target, `${JSON.stringify(contract, null, 2)}\n`);
	process.stdout.write(`${target}\n`);
}

function runFiles(planPath, taskNumber) {
	const task = parseTasks(readFileSync(planPath, "utf8")).find(
		(t) => t.number === Number(taskNumber),
	);
	if (!task) fail(`Task ${taskNumber} is not in the plan`);
	const { files } = describeTask(task);
	if (files.length) process.stdout.write(`${files.join("\n")}\n`);
}

function main(argv) {
	const [command, planPath, taskNumber, ...rest] = argv;
	if (command === "check" && planPath) return runCheck(planPath);
	if (command === "files" && planPath && taskNumber) return runFiles(planPath, taskNumber);
	const flag = rest.indexOf("--symptom");
	if (command === "focus" && planPath && taskNumber && flag >= 0 && rest[flag + 1])
		return runFocus(planPath, taskNumber, rest[flag + 1]);
	fail(
		'usage: plan-check.mjs check <plan.md> | files <plan.md> <N> | focus <plan.md> <N> --symptom "<text>"',
	);
}

if (process.argv[1] && path.resolve(process.argv[1]) === new URL(import.meta.url).pathname) {
	main(process.argv.slice(2));
}
