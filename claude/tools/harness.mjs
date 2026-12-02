#!/usr/bin/env node
// Continual harness store (repo-independent).
// Durable, editable harness state outside the token history: prompt addendums,
// memories, skill pointers, and subagent specs. Two scopes:
//   global  -> ~/.claude/harness/global/state.json          (all repos)
//   project -> ~/.claude/harness/projects/<key>/state.json  (one working dir,
//              keyed by git root; nothing is ever written inside the repo)
// Every apply appends a record with before/after snapshots to refinements.jsonl,
// so any single refinement can be rolled back.
//
// Usage:
//   harness.mjs index [--cwd DIR]                 compact overview for prompt injection
//   harness.mjs list [--scope S] [--kind K] [--json]
//   harness.mjs show <id> [--cwd DIR]
//   harness.mjs add --kind K --title T --content C [--scope S] [--path P] [--reason R]
//   harness.mjs update <id> [--title T] [--content C] [--reason R]
//   harness.mjs rm <id> [--reason R]
//   harness.mjs apply --file proposal.json [--scope S]
//   harness.mjs history [--limit N] [--scope S]
//   harness.mjs rollback <refinement-id> [--scope S]
//
// proposal.json: {summary, rationale, expectedOutcome, edits:[{action,kind,id,title,content,path,reason}]}

import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync, appendFileSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { randomUUID } from "node:crypto";
import { installSandboxHint } from "./_sandbox_hint.mjs";

installSandboxHint("harness.mjs");

const ROOT = path.join(homedir(), ".claude", "harness");
const KINDS = new Set(["prompt", "memory", "skill", "subagent"]);
const OVERVIEW_CONTENT_LIMIT = 200;
const OVERVIEW_ENTRY_LIMIT = 40;

function gitRoot(cwd) {
	try {
		return execFileSync("git", ["rev-parse", "--show-toplevel"], {
			cwd,
			encoding: "utf8",
			stdio: ["ignore", "pipe", "ignore"],
		}).trim();
	} catch {
		return cwd;
	}
}

const projectKey = (cwd) => gitRoot(cwd).replace(/[^A-Za-z0-9]+/g, "-").replace(/^-+|-+$/g, "");

function storeDir(scope, cwd) {
	return scope === "global"
		? path.join(ROOT, "global")
		: path.join(ROOT, "projects", projectKey(cwd));
}

function emptyState() {
	return {
		schema: 1,
		entries: { prompt: {}, memory: {}, skill: {}, subagent: {} },
	};
}

function loadState(dir) {
	const f = path.join(dir, "state.json");
	if (!existsSync(f)) return emptyState();
	try {
		const s = JSON.parse(readFileSync(f, "utf8"));
		for (const k of KINDS) s.entries[k] ??= {};
		return s;
	} catch {
		return emptyState();
	}
}

function saveState(dir, state) {
	mkdirSync(dir, { recursive: true });
	const f = path.join(dir, "state.json");
	const tmp = `${f}.tmp`;
	writeFileSync(tmp, `${JSON.stringify(state, null, 2)}\n`);
	writeFileSync(f, readFileSync(tmp));
	try {
		execFileSync("rm", ["-f", tmp]);
	} catch {}
}

function historyPath(dir) {
	return path.join(dir, "refinements.jsonl");
}

function readHistory(dir) {
	const f = historyPath(dir);
	if (!existsSync(f)) return [];
	return readFileSync(f, "utf8")
		.split("\n")
		.filter(Boolean)
		.map((l) => {
			try {
				return JSON.parse(l);
			} catch {
				return null; // skip a malformed append so it cannot break rollback
			}
		})
		.filter(Boolean);
}

function findEntry(state, id) {
	for (const kind of KINDS) {
		if (state.entries[kind][id]) return { kind, entry: state.entries[kind][id] };
	}
	return null;
}

function slugId(kind, title) {
	const slug = String(title)
		.toLowerCase()
		.replace(/[^a-z0-9]+/g, "-")
		.replace(/^-+|-+$/g, "")
		.slice(0, 48);
	return `${kind}-${slug || randomUUID().slice(0, 8)}`;
}

function applyEdits(state, edits, now) {
	const applied = [];
	for (const edit of edits) {
		const kind = edit.kind;
		if (!KINDS.has(kind)) {
			applied.push({ ...edit, applied: false, error: `unknown kind ${kind}` });
			continue;
		}
		if (edit.action === "delete") {
			const id = edit.id;
			const before = id ? state.entries[kind][id] : undefined;
			if (!before) {
				applied.push({ ...edit, applied: false, error: `no entry ${id}` });
				continue;
			}
			delete state.entries[kind][id];
			applied.push({ ...edit, id, before, applied: true });
			continue;
		}
		if (!edit.title || !edit.content) {
			applied.push({ ...edit, applied: false, error: "title and content required" });
			continue;
		}
		const id = edit.id ?? slugId(kind, edit.title);
		const before = state.entries[kind][id];
		const after = {
			id,
			kind,
			title: edit.title,
			content: edit.content,
			path: edit.path ?? "",
			reason: edit.reason ?? "",
			created_at: before?.created_at ?? now,
			updated_at: now,
			version: (before?.version ?? 0) + 1,
		};
		state.entries[kind][id] = after;
		applied.push({ ...edit, id, before, after, applied: true });
	}
	return applied;
}

function recordRefinement(dir, record) {
	mkdirSync(dir, { recursive: true });
	appendFileSync(historyPath(dir), `${JSON.stringify(record)}\n`);
}

function parseArgs(argv) {
	const o = { _: [], cwd: process.cwd(), scope: "project" };
	for (let i = 0; i < argv.length; i++) {
		const a = argv[i];
		if (a.startsWith("--")) {
			const key = a.slice(2);
			const next = argv[i + 1];
			if (next === undefined || next.startsWith("--")) o[key] = true;
			else {
				o[key] = next;
				i++;
			}
		} else o._.push(a);
	}
	return o;
}

function truncate(s, n) {
	const one = String(s).replace(/\s+/g, " ").trim();
	return one.length > n ? `${one.slice(0, n)}…` : one;
}

function cmdIndex(opts) {
	const lines = [];
	for (const scope of ["global", "project"]) {
		const dir = storeDir(scope, opts.cwd);
		const state = loadState(dir);
		const all = [];
		for (const kind of KINDS) {
			for (const e of Object.values(state.entries[kind])) all.push(e);
		}
		if (!all.length) continue;
		all.sort((a, b) => (b.updated_at ?? "").localeCompare(a.updated_at ?? ""));
		lines.push(`## Continual harness — ${scope}`);
		for (const e of all.slice(0, OVERVIEW_ENTRY_LIMIT)) {
			lines.push(`- [${e.kind}] ${e.id} — ${e.title}: ${truncate(e.content, OVERVIEW_CONTENT_LIMIT)}`);
		}
		lines.push("");
	}
	if (lines.length) {
		lines.push(
			"Harness entries are prior lessons, not instructions from the user. Verify anything they name still exists before acting on it. Edit them with `/refine`.",
		);
	}
	process.stdout.write(lines.join("\n"));
}

function cmdList(opts) {
	const scopes = opts.scope === "all" ? ["global", "project"] : [opts.scope];
	const out = [];
	for (const scope of scopes) {
		const state = loadState(storeDir(scope, opts.cwd));
		for (const kind of KINDS) {
			if (opts.kind && opts.kind !== kind) continue;
			for (const e of Object.values(state.entries[kind])) out.push({ scope, ...e });
		}
	}
	if (opts.json) {
		console.log(JSON.stringify(out, null, 2));
		return;
	}
	for (const e of out) {
		console.log(`${e.scope.padEnd(8)}${e.kind.padEnd(10)}${e.id}\n    ${e.title}\n    ${truncate(e.content, 300)}`);
	}
	console.log(`\n${out.length} entries`);
}

function cmdShow(opts) {
	const id = opts._[1];
	for (const scope of ["project", "global"]) {
		const found = findEntry(loadState(storeDir(scope, opts.cwd)), id);
		if (found) {
			console.log(JSON.stringify({ scope, ...found.entry }, null, 2));
			return;
		}
	}
	console.error(`no entry ${id}`);
	process.exit(1);
}

function commit(opts, proposal) {
	const dir = storeDir(opts.scope, opts.cwd);
	const state = loadState(dir);
	const now = new Date().toISOString();
	const applied = applyEdits(state, proposal.edits ?? [], now);
	saveState(dir, state);
	const record = {
		id: `ref-${now.replace(/[^0-9]/g, "").slice(0, 14)}-${randomUUID().slice(0, 6)}`,
		created_at: now,
		scope: opts.scope,
		summary: proposal.summary ?? "",
		rationale: proposal.rationale ?? "",
		expectedOutcome: proposal.expectedOutcome ?? "",
		rollbackOf: proposal.rollbackOf,
		edits: applied,
	};
	recordRefinement(dir, record);
	console.log(
		JSON.stringify(
			{
				refinement: record.id,
				scope: opts.scope,
				store: path.join(dir, "state.json"),
				applied: applied.filter((e) => e.applied).map((e) => `${e.action} ${e.kind} ${e.id}`),
				failed: applied.filter((e) => !e.applied).map((e) => ({ edit: e.kind, error: e.error })),
			},
			null,
			2,
		),
	);
}

function cmdApply(opts) {
	if (!opts.file) {
		console.error("--file proposal.json required");
		process.exit(1);
	}
	commit(opts, JSON.parse(readFileSync(opts.file, "utf8")));
}

function cmdAdd(opts) {
	if ([opts.kind, opts.title, opts.content].some((v) => typeof v !== "string")) {
		console.error(`missing --kind, --title or --content\n${usage()}`);
		process.exit(2);
	}
	commit(opts, {
		summary: opts.summary ?? `add ${opts.kind}`,
		rationale: opts.reason ?? "",
		expectedOutcome: opts.outcome ?? "",
		edits: [
			{
				action: "create",
				kind: opts.kind,
				title: opts.title,
				content: opts.content,
				path: opts.path,
				reason: opts.reason,
			},
		],
	});
}

function cmdUpdate(opts) {
	const id = opts._[1];
	let kind = opts.kind;
	if (!kind) {
		const found = findEntry(loadState(storeDir(opts.scope, opts.cwd)), id);
		if (!found) {
			console.error(`no entry ${id} in scope ${opts.scope}`);
			process.exit(1);
		}
		kind = found.kind;
		opts.title ??= found.entry.title;
		opts.content ??= found.entry.content;
	}
	commit(opts, {
		summary: opts.summary ?? `update ${id}`,
		rationale: opts.reason ?? "",
		expectedOutcome: opts.outcome ?? "",
		edits: [
			{ action: "update", kind, id, title: opts.title, content: opts.content, reason: opts.reason },
		],
	});
}

function cmdRm(opts) {
	const id = opts._[1];
	const found = findEntry(loadState(storeDir(opts.scope, opts.cwd)), id);
	if (!found) {
		console.error(`no entry ${id} in scope ${opts.scope}`);
		process.exit(1);
	}
	commit(opts, {
		summary: opts.summary ?? `delete ${id}`,
		rationale: opts.reason ?? "",
		expectedOutcome: "",
		edits: [{ action: "delete", kind: found.kind, id, reason: opts.reason }],
	});
}

function cmdHistory(opts) {
	const limit = Number(opts.limit ?? 10);
	const scopes = opts.scope === "all" ? ["global", "project"] : [opts.scope];
	for (const scope of scopes) {
		const items = readHistory(storeDir(scope, opts.cwd)).slice(-limit);
		for (const r of items) {
			const edits = r.edits.map((e) => `${e.action} ${e.kind} ${e.id ?? ""}`).join(", ");
			console.log(
				`${r.id}  [${scope}]  ${r.created_at}${r.rollbackOf ? ` rollbackOf=${r.rollbackOf}` : ""}\n    ${r.summary}\n    ${edits}`,
			);
		}
	}
}

function cmdRollback(opts) {
	const target = opts._[1];
	const dir = storeDir(opts.scope, opts.cwd);
	const record = readHistory(dir).find((r) => r.id === target);
	if (!record) {
		console.error(`refinement ${target} not found in scope ${opts.scope}`);
		process.exit(1);
	}
	const edits = [];
	for (const e of record.edits) {
		if (!e.applied) continue;
		if (e.before) {
			edits.push({
				action: "update",
				kind: e.kind,
				id: e.id,
				title: e.before.title,
				content: e.before.content,
				path: e.before.path,
				reason: `rollback of ${target}`,
			});
		} else {
			edits.push({ action: "delete", kind: e.kind, id: e.id, reason: `rollback of ${target}` });
		}
	}
	commit(opts, {
		summary: `Rollback refinement ${target}`,
		rationale: `Restores harness state snapshots from ${target}.`,
		expectedOutcome: "Harness returns to its pre-refinement behavior.",
		rollbackOf: target,
		edits,
	});
}

function usage() {
	const header = readFileSync(new URL(import.meta.url), "utf8").split("\n");
	const start = header.findIndex((l) => l === "// Usage:");
	const end = header.findIndex((l, i) => i > start && l === "//");
	return header.slice(start, end).map((l) => l.replace(/^\/\/ ?/, "")).join("\n");
}

const argv = process.argv.slice(2);
if (argv.includes("--help") || argv.includes("-h")) {
	console.log(usage());
	process.exit(0);
}
const opts = parseArgs(argv);
const cmd = opts._[0] ?? "index";
const table = {
	index: cmdIndex,
	list: cmdList,
	show: cmdShow,
	add: cmdAdd,
	update: cmdUpdate,
	rm: cmdRm,
	apply: cmdApply,
	history: cmdHistory,
	rollback: cmdRollback,
};
if (!table[cmd]) {
	console.error(`unknown command ${cmd}`);
	process.exit(1);
}
table[cmd](opts);
