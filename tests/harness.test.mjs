import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const tool = path.join(here, "..", "claude", "tools", "harness.mjs");

function run(args) {
	const home = mkdtempSync(path.join(os.tmpdir(), "harness-home-"));
	const result = spawnSync("node", [tool, ...args], { encoding: "utf8", env: { ...process.env, HOME: home } });
	return { result, store: path.join(home, ".claude", "harness") };
}

test("help prints usage and writes nothing", () => {
	for (const args of [["--help"], ["add", "--help"]]) {
		const { result, store } = run(args);
		assert.equal(result.status, 0);
		assert.ok(result.stdout.includes("harness.mjs add --kind K"));
		assert.equal(existsSync(store), false);
	}
});

test("add without kind writes nothing", () => {
	const { result, store } = run(["add"]);
	assert.equal(result.status, 2);
	assert.ok(result.stderr.includes("--kind"));
	assert.equal(existsSync(store), false);
});
