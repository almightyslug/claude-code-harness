import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import {
	ADDITION_INSTRUCTIONS,
	checkSpec,
	coverageInstructions,
	createJevClient,
	DEFAULT_MODEL,
	JEV_URL,
	JevError,
	main,
	PREAMBLE,
	withFailureLimit,
} from "./jev-check.mjs";

const answer = (p) => ({ status: 200, ok: true, json: async () => ({ answers: { q: { noul: p } } }) });
const httpStatus = (code) => ({ status: code, ok: false, json: async () => ({}) });

function fakeFetch(responses) {
	const calls = [];
	const fetchImpl = async (url, init) => {
		calls.push({ url, headers: init.headers, body: JSON.parse(init.body) });
		const next = responses.shift();
		if (next instanceof Error) throw next;
		return next;
	};
	fetchImpl.calls = calls;
	return fetchImpl;
}

test("ask sends the model, the state and one noul question", async () => {
	const fetchImpl = fakeFetch([answer(0.7)]);
	const ask = createJevClient({ apiKey: "test-key", fetchImpl });
	assert.equal(await ask({ document: "x" }, "Statement: s"), 0.7);
	const [call] = fetchImpl.calls;
	assert.equal(call.url, JEV_URL);
	assert.equal(call.headers.Authorization, "Bearer test-key");
	assert.deepEqual(call.body, {
		model: DEFAULT_MODEL,
		state: { document: "x" },
		questions: { q: { type: "noul", instructions: "Statement: s" } },
	});
});

test("ask retries once on an invalid answer", async () => {
	const fetchImpl = fakeFetch([answer(1.5), answer(0.4)]);
	assert.equal(await createJevClient({ apiKey: "k", fetchImpl })({}, "s"), 0.4);
});

test("each call has a 10 second bound", async () => {
	const recorded = [];
	const original = AbortSignal.timeout;
	AbortSignal.timeout = (ms) => {
		recorded.push(ms);
		return original.call(AbortSignal, ms);
	};
	try {
		await createJevClient({ apiKey: "k", fetchImpl: fakeFetch([answer(0.5)]) })({}, "s");
	} finally {
		AbortSignal.timeout = original;
	}
	assert.deepEqual(recorded, [10000]);
});

test("withFailureLimit resets the count after a success", async () => {
	const results = [new JevError("a"), new JevError("b"), 0.3, new JevError("c"), new JevError("d"), 0.6];
	const ask = withFailureLimit(async () => {
		const next = results.shift();
		if (next instanceof Error) throw next;
		return next;
	}, 3);
	await assert.rejects(ask({}, "s"), JevError);
	await assert.rejects(ask({}, "s"), JevError);
	assert.equal(await ask({}, "s"), 0.3);
	await assert.rejects(ask({}, "s"), JevError);
	await assert.rejects(ask({}, "s"), JevError);
	assert.equal(await ask({}, "s"), 0.6);
});

const SPEC = [
	"# Example design",
	"",
	"Intro text.",
	"",
	"## Delivery",
	"",
	"The report link goes to Slack.",
	"",
	"```md",
	"## Not a heading",
	"```",
	"",
	"## Extras",
	"",
	"The tool also sends an email.",
].join("\n");

const CONTRACT = {
	spec: "example.md",
	request: "Send the report link to Slack.",
	items: [
		{ id: "R1", kind: "requirement", source: "s", check: "The document specifies that the link goes to Slack." },
		{ id: "R2", kind: "requirement", source: "s", check: "The document specifies a retry." },
		{ id: "D1", kind: "decision", source: "s", check: "The document specifies that the check never blocks." },
	],
};

function fakeAsk(rules) {
	const calls = [];
	const ask = async (state, instructions) => {
		calls.push({ state, instructions });
		for (const [match, result] of rules) {
			if (match(state, instructions)) {
				if (result instanceof Error) throw result;
				return typeof result === "function" ? result(state) : result;
			}
		}
		return 0;
	};
	ask.calls = calls;
	return ask;
}

const isCoverage = (id) => (_state, instructions) =>
	instructions === coverageInstructions(CONTRACT.items.find((item) => item.id === id).check);
const isAddition = (heading) => (state, instructions) =>
	instructions === ADDITION_INSTRUCTIONS && state.section.startsWith(heading);

test("checkSpec flags missing items below 0.3 and added sections at 0.5", async () => {
	const ask = fakeAsk([
		[isCoverage("R1"), 0.3],
		[isCoverage("R2"), 0.29],
		[isCoverage("D1"), 0.9],
		[isAddition("## Extras"), 0.5],
		[isAddition("## Delivery"), 0.49],
	]);
	const added = { id: "A1", kind: "addition", source: "s", check: "The document specifies an email." };
	const contract = { ...CONTRACT, items: [...CONTRACT.items, added] };
	const result = await checkSpec({ specText: SPEC, contract, ask });
	assert.deepEqual(
		result.coverage.map((row) => [row.id, row.flag]),
		[
			["R1", "covered"],
			["R2", "missing"],
			["D1", "covered"],
			["A1", "missing"],
		],
	);
	assert.deepEqual(
		result.additions.map((row) => [row.heading, row.flag]),
		[
			[PREAMBLE, "ok"],
			["Delivery", "ok"],
			["Extras", "added"],
		],
	);
	assert.equal(result.additions[2].firstLine, "The tool also sends an email.");
	const addition = ask.calls.find((call) => call.instructions === ADDITION_INSTRUCTIONS);
	assert.equal(addition.state.request, CONTRACT.request);
	assert.deepEqual(addition.state.decisions, ["The document specifies that the check never blocks.", added.check]);
});

test("checkSpec checks coverage per section over the limit and keeps the maximum", async () => {
	const longSpec = `${SPEC}\n\n## Padding\n\n${"p".repeat(600)}`;
	const ask = fakeAsk([[isCoverage("R1"), (state) => (state.document.startsWith("## Delivery") ? 0.8 : 0.1)]]);
	const result = await checkSpec({ specText: longSpec, contract: CONTRACT, ask, maxTokens: 150 });
	const coverage = ask.calls.filter((call) => call.instructions === coverageInstructions(CONTRACT.items[0].check));
	assert.ok(coverage.length >= 3);
	assert.equal(result.coverage[0].p, 0.8);
	assert.equal(result.coverage[0].flag, "covered");
	for (const call of ask.calls) {
		assert.ok(Math.ceil((JSON.stringify(call.state) + call.instructions).length / 4) <= 150 + 10);
	}
});

test("checkSpec marks a failed question as error and keeps the other rows", async () => {
	const ask = fakeAsk([
		[isCoverage("R2"), new Error("HTTP 500")],
		[isCoverage("R1"), 0.9],
	]);
	const result = await checkSpec({ specText: SPEC, contract: CONTRACT, ask });
	assert.deepEqual(
		result.coverage.map((row) => [row.id, row.flag, row.p]),
		[
			["R1", "covered", 0.9],
			["R2", "error", null],
			["D1", "missing", 0],
		],
	);
});

const sink = () => ({
	text: "",
	write(chunk) {
		this.text += chunk;
	},
});

async function workspace() {
	const dir = await fs.mkdtemp(path.join(tmpdir(), "jev-check-"));
	const contractPath = path.join(dir, "contract.json");
	const specPath = path.join(dir, "spec.md");
	const contractText = JSON.stringify(CONTRACT);
	await fs.writeFile(contractPath, contractText);
	await fs.writeFile(specPath, SPEC);
	const logPath = path.join(dir, "state", "log.jsonl");
	const keyFile = path.join(dir, "key");
	return { dir, contractPath, specPath, contractText, logPath, keyFile };
}

const readLog = async (logPath) =>
	(await fs.readFile(logPath, "utf8"))
		.trim()
		.split("\n")
		.map((line) => JSON.parse(line));

const jevFetch = (p) => {
	const fetchImpl = async (_url, init) => {
		fetchImpl.models.push(JSON.parse(init.body).model);
		return answer(p);
	};
	fetchImpl.models = [];
	return fetchImpl;
};

for (const [name, contract, cause] of [
	["a missing field", {}, /jev-check: contract field "spec"/],
	["a duplicate id", { ...CONTRACT, items: [CONTRACT.items[0], CONTRACT.items[0]] }, /jev-check: duplicate item id "R1"/],
]) {
	test(`main exits 64 on an invalid contract: ${name}`, async () => {
		const ws = await workspace();
		await fs.writeFile(ws.contractPath, JSON.stringify(contract));
		const stderr = sink();
		const code = await main(["spec", ws.specPath, "--contract", ws.contractPath], {
			env: { JEV_API_KEY: "k", JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile },
			stdout: sink(),
			stderr,
		});
		assert.equal(code, 64);
		assert.match(stderr.text, cause);
	});
}

test("main skips without a key and logs the skip", async () => {
	const ws = await workspace();
	const stdout = sink();
	const code = await main(["spec", ws.specPath, "--contract", ws.contractPath], {
		env: { JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile },
		stdout,
		stderr: sink(),
	});
	assert.equal(code, 0);
	const reason = `${ws.keyFile} does not exist; create it with the line JEV_API_KEY=<value>, or set JEV_API_KEY`;
	assert.equal(stdout.text, `jev-check skipped: ${reason}\n`);
	const [entry] = await readLog(ws.logPath);
	assert.equal(entry.skipped, reason);
});

test("main prints the report and writes one log line with the contract hash", async () => {
	const ws = await workspace();
	const stdout = sink();
	const fetchImpl = jevFetch(0.9);
	const code = await main(["spec", ws.specPath, "--contract", ws.contractPath], {
		env: { JEV_API_KEY: "k", JEV_MODEL: "jev-test", JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile },
		fetchImpl,
		stdout,
		stderr: sink(),
	});
	assert.equal(code, 0);
	assert.match(stdout.text, /^\| Extras \| added \| 0\.90 \| The tool also sends an email\. \|$/m);
	assert.match(stdout.text, /covered 3, missing 0, added 3, errors 0/);
	assert.ok(fetchImpl.models.every((model) => model === "jev-test"));
	const entries = await readLog(ws.logPath);
	assert.equal(entries.length, 1);
	assert.equal(entries[0].contract_sha256, createHash("sha256").update(ws.contractText).digest("hex"));
	assert.equal(entries[0].spec, path.resolve(ws.specPath));
	assert.equal(entries[0].answers.length, 3 + 3);
	assert.deepEqual(entries[0].answers[0], { question: "coverage:R1", p: 0.9, flag: "covered" });
});

test("main skips after three consecutive failed calls", async () => {
	const ws = await workspace();
	const stdout = sink();
	const code = await main(["spec", ws.specPath, "--contract", ws.contractPath], {
		env: { JEV_API_KEY: "k", JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile },
		fetchImpl: async () => httpStatus(500),
		stdout,
		stderr: sink(),
	});
	assert.equal(code, 0);
	assert.match(stdout.text, /^jev-check skipped: 3 consecutive Jev calls failed/);
});

test("main exits 64 when the request alone exceeds the size limit", async () => {
	const ws = await workspace();
	await fs.writeFile(ws.contractPath, JSON.stringify({ ...CONTRACT, request: "z".repeat(120_000) }));
	const stderr = sink();
	const code = await main(["spec", ws.specPath, "--contract", ws.contractPath], {
		env: { JEV_API_KEY: "k", JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile },
		fetchImpl: jevFetch(0.9),
		stdout: sink(),
		stderr,
	});
	assert.equal(code, 64);
	assert.match(stderr.text, /exceed the Jev size limit/);
});

const runWithKeyFile = async (ws, fileText, fetchImpl) => {
	await fs.writeFile(ws.keyFile, fileText);
	const stdout = sink();
	const stderr = sink();
	const code = await main(["spec", ws.specPath, "--contract", ws.contractPath], {
		env: { JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile },
		fetchImpl,
		stdout,
		stderr,
	});
	return { code, stdout, stderr };
};

const authFetch = (p) => {
	const fetchImpl = async (_url, init) => {
		fetchImpl.auths.push(init.headers.Authorization);
		return answer(p);
	};
	fetchImpl.auths = [];
	return fetchImpl;
};

for (const fileText of ["JEV_API_KEY=abc", "export JEV_API_KEY='abc'"]) {
	test(`main reads the key from the key file: ${fileText}`, async () => {
		const ws = await workspace();
		const fetchImpl = authFetch(0.9);
		const { code } = await runWithKeyFile(ws, `${fileText}\n`, fetchImpl);
		assert.equal(code, 0);
		assert.equal(fetchImpl.auths[0], "Bearer abc");
	});
}

test("main never prints the key value", async () => {
	const ws = await workspace();
	const failing = async () => httpStatus(500);
	const { stdout, stderr } = await runWithKeyFile(ws, "JEV_API_KEY=VALUE-1234567890\n", failing);
	const log = await fs.readFile(ws.logPath, "utf8");
	for (const text of [stdout.text, stderr.text, log]) assert.doesNotMatch(text, /VALUE-1234567890/);
});

const finding = (n, extra = {}) => ({
	task: "task-1",
	id: `F${n}`,
	title: `title ${n}`,
	where: `file.py:${n}`,
	text: `text ${n}`,
	harm: `harm ${n}`,
	...extra,
});
const findingsUpTo = (n) => Array.from({ length: n }, (_, index) => finding(index + 1));
const proposal = (index, extra = {}) => ({ finding: index, skip: [], residual: null, ...extra });
const contentOf = ({ title, text, harm }) => ({ title, text, harm });

async function runFindings(input, { fetchImpl = fakeFetch([]), env = { JEV_API_KEY: "k" } } = {}) {
	const ws = await workspace();
	const file = path.join(ws.dir, "findings.json");
	await fs.writeFile(file, JSON.stringify(input));
	const stdout = sink();
	const code = await main(["findings", file], {
		env: { JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile, ...env },
		fetchImpl,
		stdout,
		stderr: sink(),
	});
	return { code, output: JSON.parse(stdout.text) };
}

const timeoutError = () => new DOMException("timed out", "TimeoutError");

test("findings sends the title, the text and the harm only", async () => {
	const findings = ["spec", "quality", "security"].map((kind, index) =>
		finding(index + 1, { kind, task: "project-x", where: "src/secret-place.py:1" }),
	);
	const fetchImpl = fakeFetch([answer(0), answer(0), answer(0)]);
	await runFindings({ findings, proposals: [proposal(2, { residual: "a second caller" })] }, { fetchImpl });
	const later = contentOf(findings[2]);
	assert.deepEqual(
		fetchImpl.calls.map((call) => [call.body.state, call.body.questions.q.instructions]),
		[
			...[0, 1].map((index) => [
				{ earlier: contentOf(findings[index]), later },
				"Statement: state.earlier and state.later are caused by the same underlying mechanism in the code, so that one general fix of this mechanism would remove both defects.",
			]),
			[
				{ finding: later, residual: "a second caller" },
				"Statement: state.residual describes a case in which the harm of state.finding can still happen after the fix.",
			],
		],
	);
	assert.doesNotMatch(JSON.stringify(fetchImpl.calls.map((call) => call.body)), /secret-place|project-x/);
});

const PAIR_ROWS = [
	{ name: "same task and id", others: [finding(1, { title: "other", where: "other.py:1" })], asked: [] },
	{ name: "same title and place in another task", others: [finding(1, { task: "task-2", id: "F9" })], asked: [] },
	{ name: "an index in skip", others: [finding(2)], skip: [1], asked: [] },
	{
		name: "the same id in another task with another title",
		others: [finding(1, { task: "task-2", title: "other" })],
		asked: [1],
	},
];

for (const row of PAIR_ROWS) {
	test(`findings leaves out the same finding: ${row.name}`, async () => {
		const fetchImpl = fakeFetch([answer(0.9)]);
		const { output } = await runFindings(
			{ findings: [finding(1), ...row.others], proposals: [proposal(0, { skip: row.skip ?? [] })] },
			{ fetchImpl },
		);
		assert.deepEqual(
			output.hints.map((hint) => hint.other),
			row.asked,
		);
		assert.equal(fetchImpl.calls.length, row.asked.length);
		assert.equal(output.skipped, null);
	});
}

for (const [p, kept] of [
	[0.49, false],
	[0.5, true],
]) {
	test(`findings keeps the answers from 0.5 on: ${p}`, async () => {
		const { output } = await runFindings(
			{ findings: findingsUpTo(2), proposals: [proposal(1, { residual: "r" })] },
			{ fetchImpl: fakeFetch([answer(p), answer(p)]) },
		);
		assert.deepEqual(output, {
			hints: kept
				? [
						{ finding: 1, other: 0, p },
						{ finding: 1, other: null, p },
					]
				: [],
			failed: [],
			skipped: null,
		});
	});
}

test("three refused texts in a row do not end the comparison", async () => {
	// More refused texts than calls in flight, so a later question starts after the third one.
	const responses = [...Array.from({ length: 12 }, () => httpStatus(413)), answer(0.9)];
	const { output } = await runFindings(
		{ findings: findingsUpTo(14), proposals: [proposal(13)] },
		{ fetchImpl: fakeFetch(responses) },
	);
	assert.deepEqual(output.hints, [{ finding: 13, other: 12, p: 0.9 }]);
	assert.equal(output.failed.length, 12);
	assert.deepEqual(output.failed[0], { finding: 13, other: 0, cause: "HTTP 413" });
});

test("a timeout is tried once more", async () => {
	const fetchImpl = fakeFetch([timeoutError(), answer(0.9)]);
	const { output } = await runFindings({ findings: findingsUpTo(2), proposals: [proposal(1)] }, { fetchImpl });
	assert.equal(output.hints.length, 1);
	assert.equal(fetchImpl.calls.length, 2);
});

test("three failures in a row end the comparison", async () => {
	let requests = 0;
	const fetchImpl = async () => {
		requests += 1;
		return httpStatus(500);
	};
	const { code, output } = await runFindings({ findings: findingsUpTo(13), proposals: [proposal(12)] }, { fetchImpl });
	assert.equal(code, 0);
	assert.match(output.skipped, /^3 consecutive Jev calls failed/);
	assert.equal(output.failed.length, 12);
	assert.equal(requests, 16);
});

test("findings without a key sends no request", async () => {
	const fetchImpl = fakeFetch([]);
	const { code, output } = await runFindings(
		{ findings: findingsUpTo(2), proposals: [proposal(1)] },
		{ fetchImpl, env: { JEV_KEY_FILE: undefined } },
	);
	assert.equal(code, 0);
	assert.equal(output.skipped, "no key; set JEV_API_KEY, or JEV_KEY_FILE to a file with the line JEV_API_KEY=<value>");
	assert.equal(fetchImpl.calls.length, 0);
});
