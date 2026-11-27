import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const tool = path.join(here, "..", "claude", "tools", "skill-lint.mjs");

function lint(fixture) {
	const home = path.join(here, "fixtures", "skills", fixture);
	const res = spawnSync("node", [tool, "--json"], {
		cwd: here,
		env: { ...process.env, HOME: home },
		encoding: "utf8",
	});
	assert.equal(res.status, 0, res.stderr);
	return JSON.parse(res.stdout);
}

test("a plugin version folder is not a name error", () => {
	const { results } = lint("version");
	assert.equal(results.length, 1);
	assert.deepEqual(results[0].findings.filter((f) => f.level === "error"), []);
});

test("user, synced and plugin skills with one name do not collide", () => {
	const { results, collisions } = lint("namespaces");
	assert.equal(results.length, 4);
	assert.deepEqual(collisions, []);
});

test("copies with the same content count once", () => {
	assert.deepEqual(lint("copies").collisions, []);
});

test("two user skills with one name and different content collide", () => {
	const { collisions } = lint("collision");
	assert.equal(collisions.length, 1);
	assert.equal(collisions[0][0], "x");
	assert.equal(collisions[0][1].length, 2);
});
