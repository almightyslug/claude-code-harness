#!/usr/bin/env node
// Checks the format of an implementation plan and writes a session focus file from one task.
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const STAGE_TOOL = path.join(path.dirname(fileURLToPath(import.meta.url)), "stage.py");
const MAX_MODELS_BYTES = 1_000_000;
const PATH_ITEM = /^-\s+(Create|Modify|Test|Delete):\s*(.*)$/;

/** Splits the plan text into its `### Task N:` blocks. */
function parseTasks(text) {
	const tasks = [];
	let current = null;
	for (const line of text.split("\n")) {
		const heading = line.match(/^### Task (\d+):\s*(.*?)\s*$/);
		if (heading) {
			current = { number: Number(heading[1]), title: heading[2], lines: [] };
			tasks.push(current);
		} else if (/^#{1,2} /.test(line)) {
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
	const noTest = [];
	let model = null;
	let review = null;
	let inFiles = false;
	for (const line of task.lines) {
		const modelLine = line.match(/^\**Model:\**\s*(.*)$/);
		if (modelLine) model = modelLine[1];
		const reviewLine = line.match(/^\**Review:\**\s*(.*)$/);
		if (reviewLine) review = reviewLine[1].trim();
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
		} else if (inFiles && !/^-\s+Run:/.test(line) && line.trim() !== "") {
			inFiles = false;
		}
	}
	const body = task.lines.join("\n");
	const failingTest =
		/Write the failing tests?/i.test(body) && /Expected: FAIL/.test(body);
	return { model, review, files, tests, noTest, failingTest };
}

/** Tells whether the plan head, before the first task, holds a Checks: line with a command. */
function hasChecksLine(text) {
	let inFence = false;
	for (const line of text.split("\n")) {
		if (line.startsWith("```")) inFence = !inFence;
		if (inFence) continue;
		if (/^#+[ \t]+Task[ \t]+[0-9]+/.test(line)) return false;
		if (/^\**Checks:\**[ \t]*`?[^`\s*]/.test(line)) return true;
	}
	return false;
}

/** Returns the defect lines and the No test lines of a plan. */
function checkPlan(text) {
	const allowed = allowedModelWords();
	const defects = [];
	if (!hasChecksLine(text))
		defects.push("Plan head: no Checks: line with the local test command of the repo");
	const reasons = [];
	for (const task of parseTasks(text)) {
		const info = describeTask(task);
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
		if (info.files.length === 0) defects.push(`${label}: no file list`);
		for (const reason of info.noTest) reasons.push(`${label}: No test: ${reason}`);
		const needsTest = info.files.some((f) => !f.toLowerCase().endsWith(".md"));
		if (needsTest && !info.failingTest && info.noTest.length === 0)
			defects.push(`${label}: no failing test`);
	}
	return { defects, reasons };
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
	const { defects, reasons } = checkPlan(readFileSync(planPath, "utf8"));
	const lines = [...defects, ...reasons];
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
