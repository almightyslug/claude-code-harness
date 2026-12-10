#!/usr/bin/env node
// Lints the lines added in a git diff and a commit message.
// Usage:
//   text-lint.mjs --staged [--message <file>] [--paths <path>...] [--warnings]
//   text-lint.mjs --range <base>..<head> [--warnings]
// Prints "error|warning <file>:<line>: <rule> "<match>"". Exit 1 on an error, 2 on a failure.
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";

const CODE_EXTENSIONS = new Set([".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".cs", ".go", ".rs", ".sh"]);
const HASH_EXTENSIONS = new Set([".py", ".sh"]);
const LOCK_FILE = /(^|\/)(package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|go\.sum)$|\.lock$/;

const COMMENT_ERRORS = [
	["task-reference", /\btasks? \d+|\breview rounds?\b/i],
	["spec-section", /§|\bsection \d+(\.\d+)*/i],
	["section-marker", /^\s*([-=])\1{2,}/],
	["change-narration", /\b(now uses|changed to|previously used)\b/i],
];
const COMMENT_WARNINGS = [
	["step-reference", /\bstep \d+/i],
	["task-id", /\bT\d+-\d+\b/],
	["round-reference", /\bround \d+/i],
	["no-longer", /\bno longer\b/i],
	["previously", /\bpreviously\b/i],
	["used-to", /\bused to\b/i],
];
const PROSE_ERRORS = [
	["long-dash", /[—–]/],
	["banned-word", /\b(robust|seamless|comprehensive|production-ready|elegant|great question|good catch)\b/i],
];
const PROSE_WARNINGS = [
	["contrast", /, not |\brather than\b|\binstead of\b/i],
	["hedging", /\b(should work|probably|might)\b/i],
];

function git(cwd, args) {
	return execFileSync("git", ["-c", "core.quotepath=false", ...args], {
		cwd,
		encoding: "utf8",
		maxBuffer: 256 * 1024 * 1024,
		stdio: ["ignore", "pipe", "ignore"],
	});
}

function tryGit(cwd, args) {
	try {
		return git(cwd, args);
	} catch {
		return "";
	}
}

function usage() {
	const header = readFileSync(new URL(import.meta.url), "utf8").split("\n");
	const start = header.findIndex((l) => l === "// Usage:");
	const end = header.findIndex((l, i) => i > start && !l.startsWith("//   "));
	return header.slice(start, end).map((l) => l.replace(/^\/\/ ?/, "")).join("\n");
}

function parseArgs(argv) {
	if (argv.includes("--help")) {
		console.log(usage());
		process.exit(0);
	}
	const opts = { paths: [], warnings: false };
	for (let i = 0; i < argv.length; i++) {
		const arg = argv[i];
		if (arg === "--staged") opts.staged = true;
		else if (arg === "--warnings") opts.warnings = true;
		else if (arg === "--message") opts.message = argv[++i];
		else if (arg === "--range") opts.range = argv[++i];
		else if (arg === "--paths") {
			while (i + 1 < argv.length && !argv[i + 1].startsWith("--")) opts.paths.push(argv[++i]);
		} else throw new Error(`unknown argument ${arg}`);
	}
	if (!opts.staged === !opts.range) throw new Error("give exactly one of --staged and --range");
	return opts;
}

/** Return the added lines of a unified diff as {file, line, text}. */
function addedLines(diff) {
	const added = [];
	let file = null;
	let line = 0;
	let inHunk = false;
	for (const row of diff.split("\n")) {
		if (row.startsWith("diff --git ")) {
			inHunk = false;
			file = null;
		} else if (!inHunk && row.startsWith("+++ ")) {
			file = row.startsWith("+++ b/") ? row.slice(6).replace(/\t.*$/, "") : null;
		} else if (row.startsWith("@@")) {
			const m = /\+(\d+)/.exec(row);
			line = m ? Number(m[1]) : 0;
			inHunk = true;
		} else if (inHunk && file && row.startsWith("+")) {
			added.push({ file, line, text: row.slice(1) });
			line++;
		}
	}
	return added;
}

function untrackedLines(top, cwd, paths) {
	if (paths.length === 0) return [];
	const rel = paths.map((p) => path.relative(top, path.resolve(cwd, p)));
	const names = tryGit(top, ["ls-files", "--others", "--exclude-standard", "-z", "--", ...rel])
		.split("\0")
		.filter(Boolean);
	const added = [];
	for (const file of names) {
		const body = readFileSync(path.join(top, file), "utf8");
		if (body.includes("\0")) continue;
		body.split("\n").forEach((text, i) => added.push({ file, line: i + 1, text }));
	}
	return added;
}

function skippedFiles(top, files) {
	if (files.length === 0) return new Set();
	let out = "";
	try {
		out = execFileSync("git", ["check-attr", "-z", "--stdin", "linguist-vendored", "linguist-generated"], {
			cwd: top,
			encoding: "utf8",
			input: files.join("\0") + "\0",
		});
	} catch {
		return new Set();
	}
	const parts = out.split("\0");
	const skipped = new Set();
	for (let i = 0; i + 2 < parts.length; i += 3) {
		if (parts[i + 2] === "set" || parts[i + 2] === "true") skipped.add(parts[i]);
	}
	return skipped;
}

/** Return the comment text of a source line, or null when the line holds no comment. */
function commentText(line, extension) {
	const hash = HASH_EXTENSIONS.has(extension);
	if (!hash && /^\s*(\/\*|\*(?!\/\s*$))/.test(line)) return line.replace(/^\s*(\/\*+|\*)/, "");
	const marker = hash ? "#" : "//";
	let quote = null;
	for (let i = 0; i < line.length; i++) {
		const c = line[i];
		if (quote) {
			if (c === "\\") i++;
			else if (c === quote) quote = null;
		} else if (c === '"' || c === "'" || (c === "`" && !hash)) {
			quote = c;
		} else if (line.startsWith(marker, i)) {
			const before = line[i - 1];
			if (hash ? before === undefined || /\s/.test(before) : before !== ":") {
				return line.slice(i + marker.length);
			}
		} else if (!hash && line.startsWith("/*", i)) {
			return line.slice(i + 2);
		}
	}
	return null;
}

function check(text, errorRules, warningRules, wantWarnings, report) {
	for (const [rule, pattern] of errorRules) {
		const m = pattern.exec(text);
		if (m) report("error", rule, m[0]);
	}
	if (!wantWarnings) return;
	for (const [rule, pattern] of warningRules) {
		const m = pattern.exec(text);
		if (m) report("warning", rule, m[0]);
	}
}

function lintAdded(added, wantWarnings, results) {
	for (const { file, line, text } of added) {
		const extension = path.extname(file).toLowerCase();
		const report = (level, rule, match) => results.push({ level, file, line, rule, match });
		if (extension === ".md") {
			check(text, PROSE_ERRORS, PROSE_WARNINGS, wantWarnings, report);
		} else if (CODE_EXTENSIONS.has(extension)) {
			if (line === 1 && text.startsWith("#!")) continue;
			const comment = commentText(text, extension);
			if (comment === null) continue;
			check(comment, COMMENT_ERRORS, COMMENT_WARNINGS, wantWarnings, report);
			check(comment, [], PROSE_WARNINGS, wantWarnings, report);
		}
	}
}

function lintMessage(file, wantWarnings, results) {
	readFileSync(file, "utf8")
		.split("\n")
		.forEach((text, i) => {
			const report = (level, rule, match) =>
				results.push({ level, file: "commit-message", line: i + 1, rule, match });
			check(text, PROSE_ERRORS, PROSE_WARNINGS, wantWarnings, report);
		});
}

function main() {
	if (process.env.TEXT_LINT_OFF === "1" || existsSync(path.join(os.homedir(), ".claude", "harness.off"))) return 0;
	const opts = parseArgs(process.argv.slice(2));
	const cwd = process.cwd();
	const top = git(cwd, ["rev-parse", "--show-toplevel"]).trim();
	let added;
	if (opts.range) {
		added = addedLines(git(top, ["diff", "--no-color", "--no-ext-diff", "-U0", opts.range]));
	} else {
		added = addedLines(git(top, ["diff", "--cached", "--no-color", "--no-ext-diff", "-U0"]));
		if (opts.paths.length > 0) {
			const rel = opts.paths.map((p) => path.relative(top, path.resolve(cwd, p)));
			added.push(...addedLines(tryGit(top, ["diff", "HEAD", "--no-color", "--no-ext-diff", "-U0", "--", ...rel])));
			added.push(...untrackedLines(top, cwd, opts.paths));
		}
	}
	const skipped = skippedFiles(top, [...new Set(added.map((a) => a.file))]);
	const results = [];
	lintAdded(
		added.filter((a) => !skipped.has(a.file) && !LOCK_FILE.test(a.file)),
		opts.warnings,
		results,
	);
	if (opts.message) lintMessage(opts.message, opts.warnings, results);
	const seen = new Set();
	for (const r of results) {
		const out = `${r.level} ${r.file}:${r.line}: ${r.rule} "${r.match}"`;
		if (seen.has(out)) continue;
		seen.add(out);
		console.log(out);
	}
	return results.some((r) => r.level === "error") ? 1 : 0;
}

try {
	process.exitCode = main();
} catch (err) {
	console.error(`text-lint: ${err.message}`);
	process.exitCode = 2;
}
