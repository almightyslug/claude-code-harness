#!/usr/bin/env node
// Check a spec against its contract, or compare review findings, with Jev (TypeSafe System One). Advisory.
//
// Usage:
//   node ~/.claude/tools/jev-check.mjs spec <spec.md> --contract <contract.json>
//   node ~/.claude/tools/jev-check.mjs findings <file>
// Exit 0 after a run or a skip, 64 on a usage error or an invalid input file.

import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { pathToFileURL } from "node:url";
import { promisify } from "node:util";
import { installSandboxHint } from "./_sandbox_hint.mjs";

const ID_PATTERNS = { requirement: /^R\d+$/, decision: /^D\d+$/ };

/** A bad command line or an invalid input file. The CLI exits 64. */
export class UsageError extends Error {}

const nonEmptyString = (value) => typeof value === "string" && value.trim() !== "";

/** Parse and validate a contract file. Throws UsageError on any defect. */
export function parseContract(text) {
	let contract;
	try {
		contract = JSON.parse(text);
	} catch (error) {
		throw new UsageError(`contract is not JSON: ${error.message}`);
	}
	if (contract === null || typeof contract !== "object" || Array.isArray(contract)) {
		throw new UsageError("contract must be a JSON object");
	}
	for (const field of ["spec", "request"]) {
		if (!nonEmptyString(contract[field])) throw new UsageError(`contract field "${field}" is missing or empty`);
	}
	if (!Array.isArray(contract.items) || contract.items.length === 0) {
		throw new UsageError('contract field "items" must be a non-empty array');
	}
	const seen = new Set();
	contract.items.forEach((item, index) => {
		for (const field of ["id", "kind", "source", "check"]) {
			if (!nonEmptyString(item?.[field])) throw new UsageError(`item ${index + 1}: field "${field}" is missing or empty`);
		}
		const pattern = ID_PATTERNS[item.kind];
		if (!pattern) throw new UsageError(`item ${item.id}: unknown kind "${item.kind}"`);
		if (!pattern.test(item.id)) throw new UsageError(`item ${item.id}: id does not match ${pattern} for kind ${item.kind}`);
		if (seen.has(item.id)) throw new UsageError(`duplicate item id "${item.id}"`);
		seen.add(item.id);
	});
	return contract;
}

/** Jev System One endpoint. */
export const JEV_URL = "https://api.typesafe.ai/v1/systemone";
/** Jev model used when JEV_MODEL is not set. */
export const DEFAULT_MODEL = "jev-1.13.0";
const TIMEOUT_MS = 10_000;
const WAIT_NOTICE_MS = 3000;

/** A Jev call that failed after its retry. `refused` is true for HTTP 4xx. */
export class JevError extends Error {
	constructor(message, { refused = false } = {}) {
		super(message);
		this.refused = refused;
	}
}

/** Too many consecutive Jev failures: the whole check is skipped. */
export class SkipError extends Error {}

/** Return the noul probability of the single answer "q", or null when the body is malformed. */
export function readNoul(body) {
	const answers = body?.answers;
	if (!answers || typeof answers !== "object" || Object.keys(answers).length !== 1) return null;
	const p = answers.q?.noul;
	return typeof p === "number" && p >= 0 && p <= 1 ? p : null;
}

/** Return ask(state, instructions), which resolves to the noul probability of one question. onSlow runs when a request takes over 3 seconds. */
export function createJevClient({
	apiKey,
	model = DEFAULT_MODEL,
	fetchImpl = globalThis.fetch,
	onSlow = () => {},
}) {
	async function post(state, instructions) {
		const timer = setTimeout(onSlow, WAIT_NOTICE_MS);
		let response;
		try {
			response = await fetchImpl(JEV_URL, {
				method: "POST",
				headers: { Authorization: `Bearer ${apiKey}`, "Content-Type": "application/json" },
				body: JSON.stringify({ model, state, questions: { q: { type: "noul", instructions } } }),
				signal: AbortSignal.timeout(TIMEOUT_MS),
			});
		} catch (error) {
			if (error?.name === "TimeoutError" || error?.name === "AbortError") {
				return { retry: true, error: "timeout after 10 s" };
			}
			throw error;
		} finally {
			clearTimeout(timer);
		}
		if (response.status >= 500) return { retry: true, error: `HTTP ${response.status}` };
		if (!response.ok) return { error: `HTTP ${response.status}`, refused: response.status >= 400 };
		const p = readNoul(await response.json().catch(() => null));
		return p === null ? { retry: true, error: "invalid answer" } : { p };
	}
	return async function ask(state, instructions) {
		let result = await post(state, instructions);
		if (result.retry) result = await post(state, instructions);
		if (result.error) throw new JevError(result.error, { refused: result.refused });
		return result.p;
	};
}

/**
 * Wrap ask so that the limit-th consecutive failure and every later call reject with SkipError.
 * With countRefused false, a refused text leaves the count as it is.
 */
export function withFailureLimit(ask, limit = 3, { countRefused = true } = {}) {
	let failures = 0;
	return async (state, instructions) => {
		if (failures >= limit) throw new SkipError(`${limit} consecutive Jev calls failed`);
		try {
			const p = await ask(state, instructions);
			failures = 0;
			return p;
		} catch (error) {
			if (!countRefused && error.refused) throw error;
			failures += 1;
			if (failures >= limit) throw new SkipError(`${limit} consecutive Jev calls failed: ${error.message}`);
			throw error;
		}
	};
}

/** Map items through fn with at most limit calls at the same time; results keep the input order. */
export async function mapLimit(items, limit, fn) {
	const results = new Array(items.length);
	let next = 0;
	async function worker() {
		while (next < items.length) {
			const index = next++;
			results[index] = await fn(items[index], index);
		}
	}
	await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
	return results;
}

const COVERAGE_THRESHOLD = 0.3;
const ADDITION_THRESHOLD = 0.5;
// Jev accepts 32k tokens for the state plus one question; the estimate is rough, so keep a margin.
const MAX_TOKENS = 28_000;
/** Heading given to the text before the first level-2 heading. */
export const PREAMBLE = "(preamble)";
const CONCURRENCY = 8;
const FENCE = /^(```|~~~)/;

const estimateTokens = (text) => Math.ceil(text.length / 4);

/** Split Markdown at level-2 headings that are outside code fences. */
export function splitSections(markdown) {
	const sections = [];
	let heading = PREAMBLE;
	let lines = [];
	let inFence = false;
	const flush = () => {
		const text = lines.join("\n").trim();
		if (text) sections.push({ heading, text });
	};
	for (const line of markdown.split("\n")) {
		if (FENCE.test(line.trimStart())) inFence = !inFence;
		if (!inFence && line.startsWith("## ")) {
			flush();
			heading = line.slice(3).trim();
			lines = [line];
		} else {
			lines.push(line);
		}
	}
	flush();
	return sections;
}

/** Cut text into chunks of at most maxTokens, at paragraph boundaries where possible. */
export function chunkText(text, maxTokens) {
	const maxChars = maxTokens * 4;
	const chunks = [];
	let current = "";
	for (const paragraph of text.split(/\n\s*\n/)) {
		for (let start = 0; start < paragraph.length; start += maxChars) {
			const piece = paragraph.slice(start, start + maxChars);
			const joined = current ? `${current}\n\n${piece}` : piece;
			if (current && joined.length > maxChars) {
				chunks.push(current);
				current = piece;
			} else {
				current = joined;
			}
		}
	}
	if (current) chunks.push(current);
	return chunks;
}

/** Jev instructions for the coverage question of one contract item. */
export const coverageInstructions = (check) =>
	`Statement: at least one section of state.document, including sections that describe later work, says this: ${check}`;

/** Jev instructions for the addition question of one spec section. */
export const ADDITION_INSTRUCTIONS =
	"Statement: state.section asks for a new user-visible feature or behaviour that neither state.request nor state.decisions mention. Implementation details, tests, file layout, rationale, scope notes, exclusions and plans for later work are not new features.";

// A part that answered "yes" decides; a failed part makes a "no" uncertain.
function combine(probabilities, threshold) {
	const answered = probabilities.filter((p) => p !== null);
	if (answered.length === 0) return null;
	const highest = Math.max(...answered);
	if (highest >= threshold) return highest;
	return answered.length === probabilities.length ? highest : null;
}

function firstLine(sectionText) {
	const lines = sectionText.split("\n");
	const body = lines[0].startsWith("## ") ? lines.slice(1) : lines;
	return (body.find((line) => line.trim()) ?? "").trim().slice(0, 120);
}

/** Ask Jev one coverage question per contract item and one addition question per spec section. */
export async function checkSpec({ specText, contract, ask, maxTokens = MAX_TOKENS }) {
	const decisions = contract.items.filter((item) => item.kind === "decision").map((item) => item.check);
	const fixedAdditionTokens = estimateTokens(
		JSON.stringify({ request: contract.request, decisions, section: "" }) + ADDITION_INSTRUCTIONS,
	);
	const sectionBudget = maxTokens - fixedAdditionTokens;
	if (sectionBudget < Math.ceil(maxTokens / 4)) {
		throw new UsageError("the request and the decisions exceed the Jev size limit");
	}
	const longestQuestion = Math.max(...contract.items.map((item) => estimateTokens(coverageInstructions(item.check))));
	const documentBudget = maxTokens - longestQuestion - estimateTokens(JSON.stringify({ document: "" }));
	const sections = splitSections(specText);
	const documents =
		estimateTokens(JSON.stringify(specText)) <= documentBudget
			? [specText]
			: sections.flatMap((section) => chunkText(section.text, documentBudget));

	const jobs = [
		...contract.items.flatMap((item) =>
			documents.map((document) => ({
				kind: "coverage",
				key: item.id,
				state: { document },
				instructions: coverageInstructions(item.check),
			})),
		),
		...sections.flatMap((section, index) =>
			chunkText(section.text, sectionBudget).map((chunk) => ({
				kind: "addition",
				key: index,
				state: { request: contract.request, decisions, section: chunk },
				instructions: ADDITION_INSTRUCTIONS,
			})),
		),
	];
	const answers = await mapLimit(jobs, CONCURRENCY, async (job) => {
		try {
			return await ask(job.state, job.instructions);
		} catch (error) {
			if (error instanceof SkipError) throw error;
			return null;
		}
	});
	const answersFor = (kind, key) => answers.filter((_, index) => jobs[index].kind === kind && jobs[index].key === key);

	return {
		coverage: contract.items.map((item) => {
			const p = combine(answersFor("coverage", item.id), COVERAGE_THRESHOLD);
			return { id: item.id, check: item.check, p, flag: p === null ? "error" : p >= COVERAGE_THRESHOLD ? "covered" : "missing" };
		}),
		additions: sections.map((section, index) => {
			const p = combine(answersFor("addition", index), ADDITION_THRESHOLD);
			return {
				heading: section.heading,
				firstLine: firstLine(section.text),
				p,
				flag: p === null ? "error" : p >= ADDITION_THRESHOLD ? "added" : "ok",
			};
		}),
	};
}

/** The probability from which an answer about two findings or a residual is a hint. */
export const HINT_THRESHOLD = 0.5;
const SAME_CAUSE_INSTRUCTIONS =
	"Statement: state.earlier and state.later are caused by the same underlying mechanism in the code, so that one general fix of this mechanism would remove both defects.";
const RESIDUAL_INSTRUCTIONS =
	"Statement: state.residual describes a case in which the harm of state.finding can still happen after the fix.";

// Findings that share one of these are one finding.
const identities = ({ task, id, title, where }) => [JSON.stringify([task, id]), JSON.stringify(["at", title, where])];

function otherFindings(findings, own) {
	const seen = new Set(own.flatMap((index) => identities(findings[index])));
	const others = [];
	for (let index = findings.length - 1; index >= 0; index -= 1) {
		const keys = identities(findings[index]);
		if (!keys.some((key) => seen.has(key))) others.unshift(index);
		for (const key of keys) seen.add(key);
	}
	return others;
}

const causeOf = (error) => (error instanceof JevError || error instanceof SkipError ? error.message : "network error");

/** Ask Jev which findings share a cause with a proposed one, and whether its residual keeps the harm. */
export async function compareFindings({ findings, proposals, ask }) {
	const content = (index) => {
		const { title, text, harm } = findings[index];
		return { title, text, harm };
	};
	const questions = proposals.flatMap(({ finding, skip, residual }) => [
		...otherFindings(findings, [finding, ...skip]).map((other) => ({
			finding,
			other,
			state: { earlier: content(other), later: content(finding) },
			instructions: SAME_CAUSE_INSTRUCTIONS,
		})),
		...(residual === null
			? []
			: [{ finding, other: null, state: { finding: content(finding), residual }, instructions: RESIDUAL_INSTRUCTIONS }]),
	]);
	const answers = await mapLimit(questions, CONCURRENCY, async ({ finding, other, state, instructions }) => {
		try {
			return { finding, other, p: await ask(state, instructions) };
		} catch (error) {
			return { finding, other, error };
		}
	});
	const failures = answers.filter((row) => row.error);
	const unanswered = failures.length > 0 && failures.length === answers.length;
	const last = failures.find((row) => row.error instanceof SkipError) ?? failures[0];
	return {
		hints: answers.filter((row) => row.p >= HINT_THRESHOLD),
		failed: failures.map(({ finding, other, error }) => ({ finding, other, cause: causeOf(error) })),
		skipped: unanswered ? causeOf(last.error) : null,
	};
}

/** Parse and validate a findings file. The error names the file and quotes none of its text. */
function parseFindings(text, file) {
	const wrong = () => new UsageError(`not a findings file: ${file}`);
	let input;
	try {
		input = JSON.parse(text);
	} catch {
		throw wrong();
	}
	const { findings, proposals } = input ?? {};
	if (!Array.isArray(findings) || !Array.isArray(proposals)) throw wrong();
	const isFinding = (row) => ["task", "id", "title", "where", "text", "harm"].every((key) => typeof row?.[key] === "string");
	const isIndex = (value) => Number.isInteger(value) && findings[value] !== undefined;
	const isProposal = (row) =>
		isIndex(row?.finding) &&
		Array.isArray(row.skip) &&
		row.skip.every(isIndex) &&
		(row.residual === null || typeof row.residual === "string");
	if (!findings.every(isFinding) || !proposals.every(isProposal)) throw wrong();
	return { findings, proposals };
}

const USAGE = `usage: node jev-check.mjs spec <spec.md> --contract <contract.json>
       node jev-check.mjs findings <file>`;

const cell = (text) => String(text).replace(/\|/g, "\\|").replace(/\s*\n\s*/g, " ");
const formatP = (p) => (p === null ? "-" : p.toFixed(2));

/** Render the flagged rows as a Markdown table, followed by the counts. */
export function renderReport({ coverage, additions }) {
	const rows = [
		...coverage.filter((row) => row.flag !== "covered").map((row) => [row.id, row.flag, formatP(row.p), row.check]),
		...additions.filter((row) => row.flag !== "ok").map((row) => [row.heading, row.flag, formatP(row.p), row.firstLine]),
	];
	const count = (list, flag) => list.filter((row) => row.flag === flag).length;
	const summary = `covered ${count(coverage, "covered")}, missing ${count(coverage, "missing")}, added ${count(additions, "added")}, errors ${count(coverage, "error") + count(additions, "error")}`;
	if (rows.length === 0) return `No flags.\n${summary}\n`;
	const table = [
		"| item or section | flag | p | text |",
		"| --- | --- | --- | --- |",
		...rows.map((row) => `| ${row.map(cell).join(" | ")} |`),
	];
	return `${table.join("\n")}\n\n${summary}\n`;
}

function parseArgs(argv) {
	const [command, inputPath, flag, contractPath, ...rest] = argv;
	if (command === "findings" && inputPath && flag === undefined) return { command, inputPath };
	if (command !== "spec" || !inputPath || flag !== "--contract" || !contractPath || rest.length > 0) {
		throw new UsageError(USAGE);
	}
	return { command, specPath: inputPath, contractPath };
}

const readText = (file) =>
	fs.readFile(file, "utf8").catch((error) => {
		throw new UsageError(`cannot read ${file}: ${error.code ?? error.message}`);
	});

const answersOf = ({ coverage, additions }) => [
	...coverage.map((row) => ({ question: `coverage:${row.id}`, p: row.p, flag: row.flag })),
	...additions.map((row) => ({ question: `addition:${row.heading}`, p: row.p, flag: row.flag })),
];

const execFileAsync = promisify(execFile);

const PROFILE_FILE = "project-profile.yaml";

const gitRoot = async (dir) => {
	try {
		return (await execFileAsync("git", ["-C", dir, "rev-parse", "--show-toplevel"])).stdout.trim();
	} catch {
		return null;
	}
};

const exists = (file) =>
	fs.access(file).then(
		() => true,
		() => false,
	);

/**
 * Require a contract item for every question of the questions file next to the contract.
 * Checks nothing outside a git repository or without a profile at its root.
 */
export async function checkQuestions(contract, contractPath) {
	const root = await gitRoot(path.dirname(path.resolve(contractPath)));
	if (!root || !(await exists(path.join(root, PROFILE_FILE)))) return;
	if (!contractPath.endsWith("-contract.json")) {
		throw new UsageError(`contract path does not end in -contract.json: ${contractPath}`);
	}
	const questionsPath = `${contractPath.slice(0, -"-contract.json".length)}-questions.json`;
	let text;
	try {
		text = await fs.readFile(questionsPath, "utf8");
	} catch {
		throw new UsageError(`questions file missing: ${questionsPath}`);
	}
	let questions;
	try {
		questions = JSON.parse(text)?.questions;
	} catch {}
	if (!Array.isArray(questions)) {
		throw new UsageError(`questions file is not JSON with a questions list: ${questionsPath}`);
	}
	const covered = new Set(contract.items.map((item) => item.question));
	for (const { id } of questions) {
		if (!covered.has(id)) throw new UsageError(`question ${id} has no contract item`);
	}
}

const KEY_LINE = /^\s*(?:export\s+)?JEV_API_KEY=(.*)$/;
const NO_KEY = "no key; set JEV_API_KEY, or JEV_KEY_FILE to a file with the line JEV_API_KEY=<value>";

const unquote = (value) => {
	const text = value.trim();
	return text.length >= 2 && (text[0] === '"' || text[0] === "'") && text.at(-1) === text[0] ? text.slice(1, -1) : text;
};

/** Read JEV_API_KEY from a key file at every call; resolve to { key } or { skip: reason }. */
export async function readKeyFile(file) {
	let text;
	try {
		text = await fs.readFile(file, "utf8");
	} catch (error) {
		if (error.code === "ENOENT") {
			return { skip: `${file} does not exist; create it with the line JEV_API_KEY=<value>, or set JEV_API_KEY` };
		}
		if (error.code === "EACCES" || error.code === "EPERM") {
			return { skip: `cannot read ${file} (no permission); give the owner read access, for example chmod 600 ${file}` };
		}
		return { skip: `cannot read ${file} (${error.code ?? "unknown error"})` };
	}
	for (const line of text.split("\n")) {
		const match = KEY_LINE.exec(line.replace(/\r$/, ""));
		if (match) {
			const key = unquote(match[1]);
			if (key) return { key };
			break;
		}
	}
	return { skip: `no JEV_API_KEY in ${file}; add the line JEV_API_KEY=<value> to that file` };
}

const LOCK_RETRY_MS = 50;
const LOCK_STALE_MS = 30_000;
const LOCK_GIVE_UP_MS = 5000;

/** Append a line to a file under the lock file <logPath>.lock; after 5 seconds without the lock, append without it. */
export async function appendLogLine(logPath, line) {
	const lock = `${logPath}.lock`;
	const deadline = Date.now() + LOCK_GIVE_UP_MS;
	let held = false;
	while (!held && Date.now() < deadline) {
		try {
			await (await fs.open(lock, "wx")).close();
			held = true;
		} catch (error) {
			if (error.code !== "EEXIST") break;
			const age = await fs.stat(lock).then(
				(info) => Date.now() - info.mtimeMs,
				() => 0,
			);
			if (age > LOCK_STALE_MS) await fs.rm(lock, { force: true });
			else await sleep(LOCK_RETRY_MS);
		}
	}
	try {
		await fs.appendFile(logPath, line);
	} finally {
		if (held) await fs.rm(lock, { force: true });
	}
}

const findKey = async (env) => {
	if (env.JEV_API_KEY) return { key: env.JEV_API_KEY };
	return env.JEV_KEY_FILE ? readKeyFile(env.JEV_KEY_FILE) : { skip: NO_KEY };
};

function jevAsk({ key, env, fetchImpl, stderr }, limitOptions) {
	let noticeWritten = false;
	const onSlow = () => {
		if (noticeWritten) return;
		noticeWritten = true;
		stderr.write("jev-check: waiting for Jev\n");
	};
	const ask = createJevClient({ apiKey: key, model: env.JEV_MODEL || DEFAULT_MODEL, fetchImpl, onSlow });
	return withFailureLimit(ask, undefined, limitOptions);
}

/** Run the CLI and resolve to its exit code. */
export async function main(
	argv,
	{ env = process.env, fetchImpl = globalThis.fetch, stdout = process.stdout, stderr = process.stderr, cwd = process.cwd() } = {},
) {
	const logPath = env.JEV_CHECK_LOG || path.join(homedir(), ".claude", "state", "jev-check", "log.jsonl");
	const appendLog = (entry) =>
		fs
			.mkdir(path.dirname(logPath), { recursive: true })
			.then(() => appendLogLine(logPath, `${JSON.stringify(entry)}\n`))
			.catch((error) => stderr.write(`jev-check: log not written: ${error.message}\n`));

	try {
		const { command, inputPath, specPath, contractPath } = parseArgs(argv);
		if (command === "findings") {
			const input = parseFindings(await readText(inputPath), inputPath);
			const { key, skip } = await findKey(env);
			const ask = key
				? jevAsk({ key, env, fetchImpl, stderr }, { countRefused: false })
				: () => Promise.reject(new SkipError(skip));
			stdout.write(`${JSON.stringify(await compareFindings({ ...input, ask }))}\n`);
			return 0;
		}
		const contractText = await readText(contractPath);
		const contract = parseContract(contractText);
		await checkQuestions(contract, contractPath);
		const specText = await readText(specPath);
		const logBase = {
			time: new Date().toISOString(),
			cwd,
			spec: path.resolve(cwd, specPath),
			contract_sha256: createHash("sha256").update(contractText).digest("hex"),
		};
		const skip = async (reason) => {
			stdout.write(`jev-check skipped: ${reason}\n`);
			await appendLog({ ...logBase, skipped: reason });
			return 0;
		};
		const { key, skip: skipReason } = await findKey(env);
		if (!key) return await skip(skipReason);
		const ask = jevAsk({ key, env, fetchImpl, stderr });
		let result;
		try {
			result = await checkSpec({ specText, contract, ask });
		} catch (error) {
			if (error instanceof SkipError) return await skip(error.message);
			throw error;
		}
		stdout.write(renderReport(result));
		await appendLog({ ...logBase, answers: answersOf(result) });
		return 0;
	} catch (error) {
		if (!(error instanceof UsageError)) throw error;
		stderr.write(`jev-check: ${error.message}\n`);
		return 64;
	}
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
	installSandboxHint("jev-check.mjs");
	process.exitCode = await main(process.argv.slice(2));
}
