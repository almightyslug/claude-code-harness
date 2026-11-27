import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const tool = path.join(here, "..", "claude", "tools", "text-lint.mjs");
const fixtures = path.join(here, "fixtures", "lint");
const GIT_ENV = {
	...process.env,
	GIT_AUTHOR_NAME: "Test",
	GIT_AUTHOR_EMAIL: "test@example.com",
	GIT_COMMITTER_NAME: "Test",
	GIT_COMMITTER_EMAIL: "test@example.com",
	GIT_CONFIG_GLOBAL: "/dev/null",
};

function git(repo, ...args) {
	return execFileSync("git", args, { cwd: repo, env: GIT_ENV, encoding: "utf8" });
}

function newRepo(t) {
	const repo = mkdtempSync(path.join(os.tmpdir(), "text-lint-"));
	t.after(() => rmSync(repo, { recursive: true, force: true }));
	git(repo, "init", "-q", "-b", "main");
	git(repo, "commit", "-q", "--allow-empty", "-m", "init");
	return repo;
}

function stage(repo, fixture, name = fixture) {
	mkdirSync(path.dirname(path.join(repo, name)), { recursive: true });
	copyFileSync(path.join(fixtures, fixture), path.join(repo, name));
	git(repo, "add", name);
}

function lint(repo, ...args) {
	return spawnSync("node", [tool, ...args], { cwd: repo, env: GIT_ENV, encoding: "utf8" });
}

test("staged comment with a task reference is an error", (t) => {
	const repo = newRepo(t);
	stage(repo, "task-reference.py");
	const res = lint(repo, "--staged");
	assert.equal(res.status, 1);
	assert.match(res.stdout, /^error task-reference\.py:2: task-reference/m);
});

test("section marker comment is an error", (t) => {
	const repo = newRepo(t);
	stage(repo, "section-marker.js");
	const res = lint(repo, "--staged");
	assert.equal(res.status, 1);
	assert.match(res.stdout, /^error section-marker\.js:2: section-marker/m);
});

test("change narration comment is an error", (t) => {
	const repo = newRepo(t);
	stage(repo, "change-narration.py");
	const res = lint(repo, "--staged");
	assert.equal(res.status, 1);
	assert.match(res.stdout, /^error change-narration\.py:2: change-narration/m);
});

test("long dash in a markdown line is an error", (t) => {
	const repo = newRepo(t);
	stage(repo, "long-dash.md");
	const res = lint(repo, "--staged");
	assert.equal(res.status, 1);
	assert.match(res.stdout, /^error long-dash\.md:3: long-dash/m);
});

test("banned word in a commit message is an error", (t) => {
	const repo = newRepo(t);
	const res = lint(repo, "--staged", "--message", path.join(fixtures, "banned-word-message.txt"));
	assert.equal(res.status, 1);
	assert.match(res.stdout, /^error commit-message:1: banned-word/m);
});

test("clean file and clean message pass", (t) => {
	const repo = newRepo(t);
	stage(repo, "clean.py");
	const res = lint(repo, "--staged", "--message", path.join(fixtures, "clean-message.txt"));
	assert.equal(res.status, 0, res.stdout + res.stderr);
	assert.equal(res.stdout, "");
});

test("warning forms give warnings in the range form and no error", (t) => {
	const repo = newRepo(t);
	stage(repo, "warnings.py");
	stage(repo, "warnings.md");
	git(repo, "commit", "-q", "-m", "add");
	const res = lint(repo, "--range", "HEAD~1..HEAD", "--warnings");
	assert.equal(res.status, 0, res.stdout + res.stderr);
	assert.match(res.stdout, /^warning warnings\.py:2: used-to/m);
	assert.match(res.stdout, /^warning warnings\.py:3: round-reference/m);
	assert.match(res.stdout, /^warning warnings\.md:3: contrast/m);
	assert.doesNotMatch(res.stdout, /^error/m);
});

test("range form without --warnings prints errors only", (t) => {
	const repo = newRepo(t);
	stage(repo, "warnings.py");
	stage(repo, "task-reference.py");
	git(repo, "commit", "-q", "-m", "add");
	const res = lint(repo, "--range", "HEAD~1..HEAD");
	assert.equal(res.status, 1);
	assert.doesNotMatch(res.stdout, /^warning/m);
	assert.match(res.stdout, /^error task-reference\.py:2/m);
});

test("vendored and generated files are skipped", (t) => {
	const repo = newRepo(t);
	writeFileSync(path.join(repo, ".gitattributes"), "vendor/** linguist-vendored\ngen/** linguist-generated\n");
	git(repo, "add", ".gitattributes");
	stage(repo, "vendored.py", "vendor/a.py");
	stage(repo, "vendored.py", "gen/a.py");
	const res = lint(repo, "--staged");
	assert.equal(res.status, 0, res.stdout + res.stderr);
	assert.equal(res.stdout, "");
});

test("lock files are skipped", (t) => {
	const repo = newRepo(t);
	writeFileSync(path.join(repo, "uv.lock"), "# Task 3 fix\n");
	git(repo, "add", "uv.lock");
	assert.equal(lint(repo, "--staged").status, 0);
});

test("only staged added lines are checked", (t) => {
	const repo = newRepo(t);
	stage(repo, "task-reference.py", "a.py");
	git(repo, "commit", "-q", "-m", "old");
	writeFileSync(path.join(repo, "a.py"), "def f():\n    # Task 3 fix\n    return 1\n    # holds a value\n    x = 1\n");
	git(repo, "add", "a.py");
	writeFileSync(path.join(repo, "a.py"), "def f():\n    # Task 3 fix\n    return 1\n    # holds a value\n    x = 1\n    # Task 9 fix\n");
	const res = lint(repo, "--staged");
	assert.equal(res.status, 0, res.stdout + res.stderr);
	assert.equal(res.stdout, "");
});

test("paths option checks changes against HEAD, untracked files included", (t) => {
	const repo = newRepo(t);
	copyFileSync(path.join(fixtures, "task-reference.py"), path.join(repo, "b.py"));
	assert.equal(lint(repo, "--staged").status, 0);
	const res = lint(repo, "--staged", "--paths", "b.py");
	assert.equal(res.status, 1);
	assert.match(res.stdout, /^error b\.py:2: task-reference/m);
});

test("kill switch TEXT_LINT_OFF skips the check", (t) => {
	const repo = newRepo(t);
	stage(repo, "task-reference.py");
	const res = spawnSync("node", [tool, "--staged"], {
		cwd: repo,
		env: { ...GIT_ENV, TEXT_LINT_OFF: "1" },
		encoding: "utf8",
	});
	assert.equal(res.status, 0);
});

test("help prints usage", () => {
	const result = spawnSync("node", [tool, "--help"], { encoding: "utf8" });
	assert.equal(result.status, 0);
	assert.ok(result.stdout.includes("--range <base>..<head>"));
});
