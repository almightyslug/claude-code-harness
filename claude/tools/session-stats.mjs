#!/usr/bin/env node
// Repo-independent harness telemetry.
// Reads Claude Code transcripts in ~/.claude/projects/**/*.jsonl and reports
// where tokens actually go: per tool, per bash command, per day, per model.
//
// Usage:
//   node ~/.claude/tools/session-stats.mjs [--days N] [--project SUBSTR]
//                                          [--top N] [--json] [--all]
//
// Estimates: tool-result tokens are chars/4. Token counters (input/output/cache)
// come from the provider usage block and are exact.

import { createReadStream } from "node:fs";
import { promises as fs } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { createInterface } from "node:readline";

const PROJECTS_DIR = path.join(homedir(), ".claude", "projects");
const CHARS_PER_TOKEN = 4;

function parseArgs(argv) {
	const o = { days: 14, project: null, top: 20, json: false, all: false };
	for (let i = 0; i < argv.length; i++) {
		const a = argv[i];
		if (a === "--days" || a === "-n") o.days = Number(argv[++i]);
		else if (a === "--project" || a === "-p") o.project = argv[++i];
		else if (a === "--top" || a === "-t") o.top = Number(argv[++i]);
		else if (a === "--json") o.json = true;
		else if (a === "--all") o.all = true;
		else if (a === "--help" || a === "-h") {
			console.log(
				"session-stats [--days N] [--project SUBSTR] [--top N] [--json] [--all]",
			);
			process.exit(0);
		}
	}
	if (o.all) o.days = 100000;
	return o;
}

async function jsonlFiles(dir, project) {
	const out = [];
	let projects;
	try {
		projects = await fs.readdir(dir, { withFileTypes: true });
	} catch {
		return out;
	}
	for (const p of projects) {
		if (!p.isDirectory()) continue;
		if (project && !p.name.includes(project)) continue;
		const sub = path.join(dir, p.name);
		let files;
		try {
			files = await fs.readdir(sub);
		} catch {
			continue;
		}
		for (const f of files) {
			if (f.endsWith(".jsonl")) out.push({ project: p.name, file: path.join(sub, f) });
		}
	}
	return out;
}

const est = (chars) => Math.round(chars / CHARS_PER_TOKEN);

function textLen(content) {
	if (typeof content === "string") return content.length;
	if (!Array.isArray(content)) return content ? JSON.stringify(content).length : 0;
	let n = 0;
	for (const b of content) {
		if (typeof b === "string") n += b.length;
		else if (b?.type === "text") n += (b.text ?? "").length;
		else if (b?.type === "image") n += 1500 * CHARS_PER_TOKEN; // rough image cost
		else n += JSON.stringify(b ?? "").length;
	}
	return n;
}

function bashHead(input) {
	let cmd = String(input?.command ?? "").trim();
	if (!cmd) return null;
	// `cd <dir> && real-command` — the real command is the interesting one.
	cmd = cmd.replace(/^cd\s+\S+\s*&&\s*/, "").trim();
	const first = cmd.split(/[\s|;&]+/).filter(Boolean).slice(0, 2);
	if (!first.length) return "cd";
	if (first[0] === "rtk") return first.slice(0, 2).join(" ");
	return first[0];
}

function pct(samples, p) {
	if (!samples.length) return 0;
	const s = [...samples].sort((a, b) => a - b);
	return s[Math.min(s.length - 1, Math.floor((p / 100) * s.length))];
}

function bucket(map, key) {
	let v = map.get(key);
	if (!v) {
		v = { calls: 0, errors: 0, resultTokens: 0, inputTokens: 0, samples: [] };
		map.set(key, v);
	}
	return v;
}

async function main() {
	const opts = parseArgs(process.argv.slice(2));
	const sinceMs = Date.now() - opts.days * 86400000;
	const files = await jsonlFiles(PROJECTS_DIR, opts.project);

	const tools = new Map();
	const bash = new Map();
	const byDay = new Map();
	const byModel = new Map();
	const totals = {
		files: 0,
		assistantTurns: 0,
		input: 0,
		output: 0,
		cacheRead: 0,
		cacheWrite: 0,
		toolResultTokens: 0,
	};
	const contextSamples = [];

	for (const { file } of files) {
		let stat;
		try {
			stat = await fs.stat(file);
		} catch {
			continue;
		}
		if (stat.mtimeMs < sinceMs) continue;
		totals.files++;

		const idToTool = new Map();
		const rl = createInterface({
			input: createReadStream(file, { encoding: "utf8" }),
			crlfDelay: Infinity,
		});
		for await (const line of rl) {
			if (!line) continue;
			let e;
			try {
				e = JSON.parse(line);
			} catch {
				continue;
			}
			const ts = e.timestamp ? Date.parse(e.timestamp) : NaN;
			if (Number.isFinite(ts) && ts < sinceMs) continue;
			const day = Number.isFinite(ts) ? new Date(ts).toISOString().slice(0, 10) : "unknown";

			if (e.type === "assistant" && e.message) {
				totals.assistantTurns++;
				const u = e.message.usage ?? {};
				const d = byDay.get(day) ?? { turns: 0, input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
				d.turns++;
				d.input += u.input_tokens ?? 0;
				d.output += u.output_tokens ?? 0;
				d.cacheRead += u.cache_read_input_tokens ?? 0;
				d.cacheWrite += u.cache_creation_input_tokens ?? 0;
				byDay.set(day, d);

				totals.input += u.input_tokens ?? 0;
				totals.output += u.output_tokens ?? 0;
				totals.cacheRead += u.cache_read_input_tokens ?? 0;
				totals.cacheWrite += u.cache_creation_input_tokens ?? 0;
				if (u.cache_read_input_tokens) contextSamples.push(u.cache_read_input_tokens);

				const model = e.message.model ?? "unknown";
				const m = byModel.get(model) ?? { turns: 0, output: 0, cacheWrite: 0, cacheRead: 0 };
				m.turns++;
				m.output += u.output_tokens ?? 0;
				m.cacheWrite += u.cache_creation_input_tokens ?? 0;
				m.cacheRead += u.cache_read_input_tokens ?? 0;
				byModel.set(model, m);

				const content = e.message.content;
				if (Array.isArray(content)) {
					for (const b of content) {
						// Thinking text is not persisted in transcripts, so it cannot be measured.
						if (b?.type !== "tool_use") continue;
						const name = b.name ?? "unknown";
						const head = name === "Bash" ? bashHead(b.input) : null;
						idToTool.set(b.id, { name, head });
						const t = bucket(tools, name);
						t.calls++;
						t.inputTokens += est(JSON.stringify(b.input ?? {}).length);
						if (head) {
							const s = bucket(bash, head);
							s.calls++;
						}
					}
				}
			} else if (e.type === "user" && e.message) {
				const content = e.message.content;
				if (!Array.isArray(content)) continue;
				for (const b of content) {
					if (b?.type !== "tool_result") continue;
					const ref = idToTool.get(b.tool_use_id) ?? { name: "unknown", head: null };
					const tok = est(textLen(b.content));
					totals.toolResultTokens += tok;
					const t = bucket(tools, ref.name);
					t.results = (t.results ?? 0) + 1;
					t.resultTokens += tok;
					t.samples.push(tok);
					if (b.is_error) t.errors++;
					if (ref.head) {
						const s = bucket(bash, ref.head);
						s.resultTokens += tok;
						s.samples.push(tok);
						if (b.is_error) s.errors++;
					}
				}
			}
		}
	}

	const rank = (map) =>
		[...map.entries()]
			.map(([name, v]) => ({
				name,
				calls: v.calls,
				errors: v.errors,
				tokens: v.resultTokens,
				argTokens: v.inputTokens,
				p50: pct(v.samples, 50),
				p95: pct(v.samples, 95),
			}))
			.sort((a, b) => b.tokens - a.tokens);

	const report = {
		window: { days: opts.days, project: opts.project ?? "*", files: totals.files },
		totals,
		context: {
			avgCacheReadPerTurn: contextSamples.length
				? Math.round(contextSamples.reduce((a, b) => a + b, 0) / contextSamples.length)
				: 0,
			maxCacheRead: contextSamples.length ? Math.max(...contextSamples) : 0,
		},
		tools: rank(tools).slice(0, opts.top),
		bash: rank(bash).slice(0, opts.top),
		byModel: [...byModel.entries()].map(([name, v]) => ({ name, ...v })),
		byDay: [...byDay.entries()].sort().map(([day, v]) => ({ day, ...v })),
	};

	if (opts.json) {
		console.log(JSON.stringify(report, null, 2));
		return;
	}

	const n = (x) => x.toLocaleString("en-US");
	const pad = (s, w) => String(s).padStart(w);
	const padE = (s, w) => String(s).padEnd(w);

	console.log(
		`\nwindow ${opts.days}d · project ${report.window.project} · ${totals.files} transcripts · ${n(totals.assistantTurns)} assistant turns`,
	);
	console.log(
		`tokens  in ${n(totals.input)} · out ${n(totals.output)} · cacheW ${n(totals.cacheWrite)} · cacheR ${n(totals.cacheRead)}`,
	);
	console.log(
		`tool results ~${n(totals.toolResultTokens)} tok · avg context/turn ${n(report.context.avgCacheReadPerTurn)} · max ${n(report.context.maxCacheRead)}`,
	);

	console.log("\nTOP TOOLS by result tokens");
	console.log(`${padE("tool", 22)}${pad("calls", 7)}${pad("err", 5)}${pad("tokens", 12)}${pad("p50", 8)}${pad("p95", 9)}${pad("argTok", 9)}`);
	for (const t of report.tools) {
		console.log(
			`${padE(t.name.slice(0, 22), 22)}${pad(n(t.calls), 7)}${pad(t.errors, 5)}${pad(n(t.tokens), 12)}${pad(n(t.p50), 8)}${pad(n(t.p95), 9)}${pad(n(t.argTokens), 9)}`,
		);
	}

	console.log("\nTOP BASH commands by result tokens");
	console.log(`${padE("command", 22)}${pad("calls", 7)}${pad("err", 5)}${pad("tokens", 12)}${pad("p50", 8)}${pad("p95", 9)}`);
	for (const t of report.bash) {
		console.log(
			`${padE(t.name.slice(0, 22), 22)}${pad(n(t.calls), 7)}${pad(t.errors, 5)}${pad(n(t.tokens), 12)}${pad(n(t.p50), 8)}${pad(n(t.p95), 9)}`,
		);
	}

	console.log("\nBY MODEL");
	for (const m of report.byModel.sort((a, b) => b.output - a.output)) {
		console.log(
			`${padE(m.name.slice(0, 30), 30)}${pad(n(m.turns), 8)} turns${pad(n(m.output), 12)} out${pad(n(m.cacheWrite), 14)} cacheW`,
		);
	}

	console.log("\nBY DAY");
	for (const d of report.byDay) {
		console.log(
			`${padE(d.day, 12)}${pad(n(d.turns), 7)} turns${pad(n(d.output), 12)} out${pad(n(d.cacheWrite), 13)} cacheW${pad(n(d.cacheRead), 14)} cacheR`,
		);
	}
	console.log("");
}

main().catch((err) => {
	console.error(err);
	process.exit(1);
});
