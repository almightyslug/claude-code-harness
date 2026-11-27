#!/usr/bin/env node
// Repo-independent SKILL.md linter.
// Enforces the routing + progressive-disclosure contract: a skill whose
// description is missing or empty is silently never loaded, and a skill whose
// description states no trigger is never selected.
//
// Usage:
//   node ~/.claude/tools/skill-lint.mjs [path ...] [--strict] [--json]
// With no path it scans: ~/.claude/skills, ~/.claude/.agents/skills,
// ~/.claude/plugins/**/skills, and ./.claude/skills under the current repo.

import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";

const HOME = homedir();
const NAME_RE = /^[a-z0-9]+(-[a-z0-9]+)*$/;
const KNOWN_FIELDS = new Set([
	"name",
	"description",
	"license",
	"compatibility",
	"metadata",
	"allowed-tools",
	"disable-model-invocation",
	"argument-hint",
	"model",
	"tools",
	"version",
]);
const MAX_NAME = 64;
const MAX_DESC = 1024;
const BODY_WARN_LINES = 400;
const VERSION_DIR_RE = /^\d+\.\d+\.\d+/;
const PLUGIN_SKILL_RE = /\/plugins\/cache\/[^/]+\/([^/]+)\/[^/]+\//;

function parseArgs(argv) {
	const o = { roots: [], strict: false, json: false };
	for (const a of argv) {
		if (a === "--strict") o.strict = true;
		else if (a === "--json") o.json = true;
		else if (a === "--help" || a === "-h") {
			console.log("skill-lint [path ...] [--strict] [--json]");
			process.exit(0);
		} else o.roots.push(a);
	}
	return o;
}

async function exists(p) {
	try {
		await fs.stat(p);
		return true;
	} catch {
		return false;
	}
}

async function findSkills(root, depth = 0, acc = []) {
	if (depth > 6) return acc;
	let entries;
	try {
		entries = await fs.readdir(root, { withFileTypes: true });
	} catch {
		return acc;
	}
	for (const e of entries) {
		const p = path.join(root, e.name);
		if (e.isFile() && e.name === "SKILL.md") acc.push(p);
		else if (e.isDirectory() && !e.name.startsWith(".") && e.name !== "node_modules")
			await findSkills(p, depth + 1, acc);
	}
	return acc;
}

// Minimal YAML frontmatter reader: flat key: value pairs, enough for SKILL.md.
function readFrontmatter(text) {
	if (!text.startsWith("---")) return { fm: null, body: text };
	const end = text.indexOf("\n---", 3);
	if (end === -1) return { fm: null, body: text };
	const raw = text.slice(text.indexOf("\n") + 1, end);
	const body = text.slice(text.indexOf("\n", end + 1) + 1);
	const fm = {};
	let key = null;
	for (const line of raw.split("\n")) {
		const m = /^([A-Za-z0-9_-]+):\s*(.*)$/.exec(line);
		if (m) {
			key = m[1];
			fm[key] = m[2].trim();
		} else if (key && /^\s+\S/.test(line)) {
			fm[key] = `${fm[key]} ${line.trim()}`.trim();
		}
	}
	for (const k of Object.keys(fm)) {
		const v = fm[k];
		if (
			(v.startsWith('"') && v.endsWith('"')) ||
			(v.startsWith("'") && v.endsWith("'"))
		)
			fm[k] = v.slice(1, -1);
	}
	return { fm, body };
}

const TRIGGER_RE = /use when|triggers?:|use this|when the user|before |after /i;

// A plugin cache holds every downloaded version and the marketplace holds the
// catalog. Only the newest cached version of each plugin is loadable, so lint
// that and drop the rest — otherwise every plugin skill reads as a collision.
// Versions are semver in some plugins and content hashes in others, so pick the
// most recently written version directory instead of parsing the segment.
const VERSION_RE = /^(.*\/plugins\/cache\/[^/]+\/[^/]+)\/([^/]+)\//;
async function activeSkillFiles(files) {
	const kept = new Map(); // plugin dir -> {version, mtime}
	for (const f of files) {
		if (f.includes("/plugins/marketplaces/")) continue;
		const m = VERSION_RE.exec(f);
		if (!m) continue;
		const [, pluginDir, version] = m;
		if (kept.has(pluginDir) && kept.get(pluginDir).version === version) continue;
		let mtime = 0;
		try {
			mtime = (await fs.stat(path.join(pluginDir, version))).mtimeMs;
		} catch {}
		const cur = kept.get(pluginDir);
		if (!cur || mtime > cur.mtime) kept.set(pluginDir, { version, mtime });
	}
	const out = [];
	for (const f of files) {
		if (f.includes("/plugins/marketplaces/")) continue;
		const m = VERSION_RE.exec(f);
		if (!m) {
			out.push(f);
			continue;
		}
		if (kept.get(m[1])?.version === m[2]) out.push(f);
	}
	return out;
}

// The name Claude Code lists: plugin and synced skills carry a namespace prefix.
function fullName(file, name) {
	const plugin = PLUGIN_SKILL_RE.exec(file);
	if (plugin) return `${plugin[1]}:${name}`;
	if (file.includes("/skills/synced/")) return `anthropic-skills:${name}`;
	return name;
}

async function lintOne(file) {
	const findings = [];
	const parent = path.dirname(file);
	const dir = VERSION_DIR_RE.test(path.basename(parent))
		? path.basename(path.dirname(parent))
		: path.basename(parent);
	const text = await fs.readFile(file, "utf8");
	const hash = createHash("sha256").update(text).digest("hex");
	const { fm, body } = readFrontmatter(text);
	const add = (level, msg) => findings.push({ level, msg });

	if (!fm) {
		add("error", "no YAML frontmatter — skill never loads");
		return { file, dir, name: dir, fullName: fullName(file, dir), hash, findings };
	}
	const name = fm.name ?? "";
	const desc = fm.description ?? "";

	if (!name) add("error", "missing `name`");
	else {
		if (name !== dir) add("error", `name "${name}" != directory "${dir}"`);
		if (name.length > MAX_NAME) add("error", `name longer than ${MAX_NAME} chars`);
		if (!NAME_RE.test(name)) add("error", "name must be lowercase a-z0-9 with single hyphens");
	}
	if (!desc.trim()) add("error", "missing/empty `description` — skill is silently not loaded");
	else {
		if (desc.length > MAX_DESC) add("error", `description longer than ${MAX_DESC} chars`);
		if (desc.length < 40) add("warn", "description too short to route on (<40 chars)");
		if (!TRIGGER_RE.test(desc))
			add("warn", 'description states no trigger — add "Use when …" with concrete phrases');
	}
	for (const k of Object.keys(fm)) {
		if (!KNOWN_FIELDS.has(k)) add("info", `unknown frontmatter field \`${k}\` (ignored by loader)`);
	}

	const lines = body.split("\n").length;
	if (lines > BODY_WARN_LINES) {
		const refDir = path.join(path.dirname(file), "references");
		const hasRefs = await exists(refDir);
		add(
			hasRefs ? "info" : "warn",
			`body is ${lines} lines — push detail into references/*.md (progressive disclosure)`,
		);
	}
	return { file, dir, name: name || dir, fullName: fullName(file, name || dir), hash, findings };
}

async function main() {
	const opts = parseArgs(process.argv.slice(2));
	let roots = opts.roots;
	if (!roots.length) {
		// Load roots only. ~/.claude/.agents/skills is a tool-private copy that
		// Claude Code does not load, so linting it invents collisions.
		roots = [
			path.join(HOME, ".claude", "skills"),
			path.join(HOME, ".claude", "plugins"),
			path.join(process.cwd(), ".claude", "skills"),
		];
	}

	let files = [];
	for (const r of roots) {
		if (await exists(r)) files.push(...(await findSkills(r)));
	}
	files = await activeSkillFiles(files);

	const results = [];
	for (const f of files) results.push(await lintOne(f));

	const byName = new Map();
	for (const r of results) {
		const copies = byName.get(r.fullName) ?? new Map();
		if (!copies.has(r.hash)) copies.set(r.hash, r.file);
		byName.set(r.fullName, copies);
	}
	const collisions = [...byName.entries()]
		.filter(([, copies]) => copies.size > 1)
		.map(([name, copies]) => [name, [...copies.values()]]);

	if (opts.json) {
		console.log(JSON.stringify({ results, collisions }, null, 2));
	} else {
		let errors = 0;
		let warns = 0;
		for (const r of results) {
			if (!r.findings.length) continue;
			console.log(`\n${r.file.replace(HOME, "~")}`);
			for (const f of r.findings) {
				if (f.level === "error") errors++;
				if (f.level === "warn") warns++;
				const tag = f.level === "error" ? "ERROR" : f.level === "warn" ? "warn " : "info ";
				console.log(`  ${tag} ${f.msg}`);
			}
		}
		if (collisions.length) {
			console.log("\nNAME COLLISIONS (first found wins, rest are dead):");
			for (const [name, paths] of collisions) {
				console.log(`  ${name}`);
				for (const p of paths) console.log(`    ${p.replace(HOME, "~")}`);
			}
		}
		console.log(
			`\n${files.length} skills scanned · ${errors} errors · ${warns} warnings · ${collisions.length} collisions\n`,
		);
		if (opts.strict && (errors || collisions.length)) process.exit(1);
	}
}

main().catch((err) => {
	console.error(err);
	process.exit(1);
});
