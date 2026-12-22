import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import {
	ADDITION_INSTRUCTIONS,
	appendLogLine,
	checkQuestions,
	checkSpec,
	chunkText,
	coverageInstructions,
	createJevClient,
	DEFAULT_MODEL,
	JEV_URL,
	JevError,
	main,
	mapLimit,
	parseContract,
	PREAMBLE,
	readNoul,
	renderReport,
	SkipError,
	splitSections,
	UsageError,
	withFailureLimit,
} from "./jev-check.mjs";

const validContract = () => ({
	spec: "2026-10-13-example-design.md",
	request: "Send the report link to Slack.",
	items: [
		{
			id: "R1",
			kind: "requirement",
			source: "Send the report link to Slack.",
			check: "The document specifies that the report link is sent to Slack.",
		},
		{
			id: "D1",
			kind: "decision",
			source: "advisory only",
			check: "The document specifies that the check never blocks.",
		},
	],
});

test("parseContract accepts a valid contract", () => {
	const contract = parseContract(JSON.stringify(validContract()));
	assert.equal(contract.items.length, 2);
	assert.equal(contract.request, "Send the report link to Slack.");
});

test("parseContract rejects text that is not JSON", () => {
	assert.throws(() => parseContract("{"), UsageError);
});

for (const field of ["spec", "request"]) {
	test(`parseContract rejects a contract without ${field}`, () => {
		const contract = validContract();
		delete contract[field];
		assert.throws(() => parseContract(JSON.stringify(contract)), new RegExp(field));
	});
}

test("parseContract rejects an empty item list", () => {
	const contract = { ...validContract(), items: [] };
	assert.throws(() => parseContract(JSON.stringify(contract)), /items/);
});

for (const field of ["id", "kind", "source", "check"]) {
	test(`parseContract rejects an item without ${field}`, () => {
		const contract = validContract();
		delete contract.items[0][field];
		assert.throws(() => parseContract(JSON.stringify(contract)), new RegExp(field));
	});
}

test("parseContract rejects an unknown kind", () => {
	const contract = validContract();
	contract.items[0].kind = "security";
	assert.throws(() => parseContract(JSON.stringify(contract)), /unknown kind "security"/);
});

test("parseContract rejects an id prefix that does not match the kind", () => {
	const contract = validContract();
	contract.items[1].id = "R2";
	assert.throws(() => parseContract(JSON.stringify(contract)), /R2/);
});

test("parseContract rejects a duplicate id", () => {
	const contract = validContract();
	contract.items[1] = { ...contract.items[0] };
	assert.throws(() => parseContract(JSON.stringify(contract)), /duplicate item id "R1"/);
});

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

test("ask uses the given model", async () => {
	const fetchImpl = fakeFetch([answer(0.1)]);
	await createJevClient({ apiKey: "k", model: "jev-test", fetchImpl })({}, "s");
	assert.equal(fetchImpl.calls[0].body.model, "jev-test");
});

test("ask retries once on HTTP 5xx", async () => {
	const fetchImpl = fakeFetch([httpStatus(503), answer(0.2)]);
	assert.equal(await createJevClient({ apiKey: "k", fetchImpl })({}, "s"), 0.2);
	assert.equal(fetchImpl.calls.length, 2);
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

test("ask retries once after a timeout", async () => {
	const fetchImpl = fakeFetch([new DOMException("timed out", "TimeoutError"), answer(0.3)]);
	assert.equal(await createJevClient({ apiKey: "k", fetchImpl })({}, "s"), 0.3);
	assert.equal(fetchImpl.calls.length, 2);
});

test("ask rejects after a second timeout", async () => {
	const timeout = () => new DOMException("timed out", "TimeoutError");
	const fetchImpl = fakeFetch([timeout(), timeout()]);
	await assert.rejects(
		createJevClient({ apiKey: "k", fetchImpl })({}, "s"),
		(error) => error instanceof JevError && error.message === "timeout after 10 s",
	);
});

test("ask rejects after a second HTTP 5xx", async () => {
	const fetchImpl = fakeFetch([httpStatus(500), httpStatus(502)]);
	await assert.rejects(createJevClient({ apiKey: "k", fetchImpl })({}, "s"), JevError);
});

test("ask does not retry on HTTP 4xx", async () => {
	const fetchImpl = fakeFetch([httpStatus(401)]);
	await assert.rejects(createJevClient({ apiKey: "k", fetchImpl })({}, "s"), /HTTP 401/);
	assert.equal(fetchImpl.calls.length, 1);
});

test("readNoul accepts one noul answer in [0, 1]", () => {
	assert.equal(readNoul({ answers: { q: { noul: 0 } } }), 0);
	assert.equal(readNoul({ answers: { q: { noul: 1 } } }), 1);
});

test("readNoul rejects malformed answers", () => {
	assert.equal(readNoul(null), null);
	assert.equal(readNoul({}), null);
	assert.equal(readNoul({ answers: { q: { noul: "0.5" } } }), null);
	assert.equal(readNoul({ answers: { q: { noul: -0.1 } } }), null);
	assert.equal(readNoul({ answers: { q: { choice: "a" } } }), null);
	assert.equal(readNoul({ answers: { q: { noul: 0.5 }, extra: { noul: 0.5 } } }), null);
});

test("withFailureLimit skips from the third consecutive failure on", async () => {
	let calls = 0;
	const ask = withFailureLimit(async () => {
		calls += 1;
		throw new JevError("HTTP 500");
	}, 3);
	await assert.rejects(ask({}, "s"), JevError);
	await assert.rejects(ask({}, "s"), JevError);
	await assert.rejects(ask({}, "s"), SkipError);
	await assert.rejects(ask({}, "s"), SkipError);
	assert.equal(calls, 3);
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

test("mapLimit keeps the input order and the concurrency limit", async () => {
	let active = 0;
	let peak = 0;
	const results = await mapLimit([5, 1, 4, 2, 3], 2, async (value) => {
		active += 1;
		peak = Math.max(peak, active);
		await new Promise((resolve) => setTimeout(resolve, value));
		active -= 1;
		return value * 10;
	});
	assert.deepEqual(results, [50, 10, 40, 20, 30]);
	assert.equal(peak, 2);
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

test("splitSections splits on level-2 headings outside code fences", () => {
	const sections = splitSections(SPEC);
	assert.deepEqual(
		sections.map((section) => section.heading),
		[PREAMBLE, "Delivery", "Extras"],
	);
	assert.match(sections[1].text, /## Not a heading/);
});

test("splitSections returns one preamble section when there is no heading", () => {
	assert.deepEqual(splitSections("Just text.\n\nMore text."), [{ heading: PREAMBLE, text: "Just text.\n\nMore text." }]);
});

test("chunkText keeps short text in one chunk", () => {
	assert.deepEqual(chunkText("a\n\nb", 100), ["a\n\nb"]);
});

test("chunkText groups paragraphs under the limit", () => {
	const paragraph = "x".repeat(30);
	assert.deepEqual(chunkText(`${paragraph}\n\n${paragraph}\n\n${paragraph}`, 20), [
		`${paragraph}\n\n${paragraph}`,
		paragraph,
	]);
});

test("chunkText cuts a paragraph larger than the limit", () => {
	const chunks = chunkText("y".repeat(100), 10);
	assert.deepEqual(
		chunks.map((chunk) => chunk.length),
		[40, 40, 20],
	);
});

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
	const result = await checkSpec({ specText: SPEC, contract: CONTRACT, ask });
	assert.deepEqual(
		result.coverage.map((row) => [row.id, row.flag]),
		[
			["R1", "covered"],
			["R2", "missing"],
			["D1", "covered"],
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
});

test("checkSpec gives the addition question the request and the decisions", async () => {
	const ask = fakeAsk([]);
	await checkSpec({ specText: SPEC, contract: CONTRACT, ask });
	const addition = ask.calls.find((call) => call.instructions === ADDITION_INSTRUCTIONS);
	assert.equal(addition.state.request, CONTRACT.request);
	assert.deepEqual(addition.state.decisions, ["The document specifies that the check never blocks."]);
});

test("checkSpec sends the whole spec when it fits", async () => {
	const ask = fakeAsk([]);
	await checkSpec({ specText: SPEC, contract: CONTRACT, ask });
	const coverage = ask.calls.filter((call) => call.instructions === coverageInstructions(CONTRACT.items[0].check));
	assert.deepEqual(
		coverage.map((call) => call.state.document),
		[SPEC],
	);
});

test("checkSpec checks coverage per section over the limit and keeps the maximum", async () => {
	const longSpec = `${SPEC}\n\n## Padding\n\n${"p".repeat(600)}`;
	const ask = fakeAsk([[isCoverage("R1"), (state) => (state.document.startsWith("## Delivery") ? 0.8 : 0.1)]]);
	const result = await checkSpec({ specText: longSpec, contract: CONTRACT, ask, maxTokens: 150 });
	const coverage = ask.calls.filter((call) => call.instructions === coverageInstructions(CONTRACT.items[0].check));
	assert.ok(coverage.length >= 3);
	assert.equal(result.coverage[0].p, 0.8);
	assert.equal(result.coverage[0].flag, "covered");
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

test("checkSpec passes a SkipError through", async () => {
	const ask = fakeAsk([[() => true, new SkipError("3 consecutive Jev calls failed")]]);
	await assert.rejects(checkSpec({ specText: SPEC, contract: CONTRACT, ask }), SkipError);
});

test("checkSpec rejects a request and decisions over the size limit", async () => {
	const contract = { ...CONTRACT, request: "z".repeat(400) };
	await assert.rejects(checkSpec({ specText: SPEC, contract, ask: fakeAsk([]), maxTokens: 100 }), UsageError);
});

test("checkSpec keeps every addition state inside the size limit", async () => {
	const longSection = `## Long\n\n${"w".repeat(2000)}`;
	const ask = fakeAsk([]);
	await checkSpec({ specText: longSection, contract: CONTRACT, ask, maxTokens: 300 });
	for (const call of ask.calls) {
		assert.ok(Math.ceil((JSON.stringify(call.state) + call.instructions).length / 4) <= 300 + 10);
	}
});

const REPORT = {
	coverage: [
		{ id: "R1", check: "covered item", p: 0.9, flag: "covered" },
		{ id: "R2", check: "The document has a | pipe\nand a break.", p: 0.1, flag: "missing" },
	],
	additions: [
		{ heading: "Delivery", firstLine: "fine", p: 0.2, flag: "ok" },
		{ heading: "Extras", firstLine: "The tool also sends an email.", p: 0.7, flag: "added" },
		{ heading: "Broken", firstLine: "x", p: null, flag: "error" },
	],
};

test("renderReport lists only flags and escapes table characters", () => {
	const report = renderReport(REPORT);
	assert.match(report, /\| R2 \| missing \| 0\.10 \| The document has a \\\| pipe and a break\. \|/);
	assert.match(report, /\| Extras \| added \| 0\.70 \| The tool also sends an email\. \|/);
	assert.match(report, /\| Broken \| error \| - \| x \|/);
	assert.doesNotMatch(report, /\| R1 \|/);
	assert.match(report, /covered 1, missing 1, added 1, errors 1\n$/);
});

test("renderReport says when there are no flags", () => {
	const report = renderReport({ coverage: [REPORT.coverage[0]], additions: [REPORT.additions[0]] });
	assert.equal(report, "No flags.\ncovered 1, missing 0, added 0, errors 0\n");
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

test("main exits 64 on a bad command line", async () => {
	const stderr = sink();
	assert.equal(await main(["plan", "x.md"], { env: {}, stdout: sink(), stderr }), 64);
	assert.match(stderr.text, /usage: node jev-check\.mjs spec <spec\.md> --contract <contract\.json>/);
});

test("main exits 64 on an invalid contract", async () => {
	const ws = await workspace();
	await fs.writeFile(ws.contractPath, "{}");
	const stderr = sink();
	const code = await main(["spec", ws.specPath, "--contract", ws.contractPath], {
		env: { JEV_API_KEY: "k", JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile },
		stdout: sink(),
		stderr,
	});
	assert.equal(code, 64);
	assert.match(stderr.text, /jev-check: contract field "spec"/);
});

test("main exits 64 when the spec file does not exist", async () => {
	const ws = await workspace();
	const code = await main(["spec", path.join(ws.dir, "absent.md"), "--contract", ws.contractPath], {
		env: { JEV_API_KEY: "k", JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile },
		stdout: sink(),
		stderr: sink(),
	});
	assert.equal(code, 64);
});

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

test("main skips with neither JEV_API_KEY nor JEV_KEY_FILE set", async () => {
	const ws = await workspace();
	const stdout = sink();
	const code = await main(["spec", ws.specPath, "--contract", ws.contractPath], {
		env: { JEV_CHECK_LOG: ws.logPath },
		stdout,
		stderr: sink(),
	});
	assert.equal(code, 0);
	assert.equal(
		stdout.text,
		"jev-check skipped: no key; set JEV_API_KEY, or JEV_KEY_FILE to a file with the line JEV_API_KEY=<value>\n",
	);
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

const questionItem = (question) => ({
	id: "R1",
	kind: "requirement",
	source: "Send the report link to Slack.",
	check: "The document specifies that the report link is sent to Slack.",
	question,
});

const questionRepo = async ({ profile = true, questions, contractName = "2026-10-18-x-contract.json", covered = [] } = {}) => {
	const dir = await fs.mkdtemp(path.join(tmpdir(), "jev-questions-"));
	execFileSync("git", ["-C", dir, "init", "-q"]);
	const specs = path.join(dir, "docs", "superpowers", "specs");
	await fs.mkdir(specs, { recursive: true });
	if (profile) await fs.writeFile(path.join(dir, "project-profile.yaml"), "name: x\n");
	const contract = validContract();
	contract.items = covered.map((id, index) => ({ ...questionItem(id), id: `R${index + 1}` }));
	if (contract.items.length === 0) contract.items = validContract().items;
	const contractPath = path.join(specs, contractName);
	await fs.writeFile(contractPath, JSON.stringify(contract));
	if (questions !== undefined) {
		await fs.writeFile(path.join(specs, "2026-10-18-x-questions.json"), questions);
	}
	return { dir, specs, contract, contractPath };
};

const questionsText = (...ids) => JSON.stringify({ questions: ids.map((id) => ({ id })) });

test("jev-check skips the questions check without a profile", async () => {
	const repo = await questionRepo({ profile: false });
	await checkQuestions(repo.contract, repo.contractPath);
});

test("checkQuestions refuses a missing questions file", async () => {
	const repo = await questionRepo();
	await assert.rejects(checkQuestions(repo.contract, repo.contractPath), /questions file missing/);
});

test("checkQuestions refuses a question with no item", async () => {
	const repo = await questionRepo({
		questions: questionsText("repeat:booking", "sees:booking"),
		covered: ["repeat:booking"],
	});
	await assert.rejects(checkQuestions(repo.contract, repo.contractPath), /sees:booking/);
});

test("checkQuestions accepts covered questions", async () => {
	const repo = await questionRepo({
		questions: questionsText("repeat:booking", "sees:booking"),
		covered: ["repeat:booking", "sees:booking"],
	});
	await checkQuestions(repo.contract, repo.contractPath);
});

test("checkQuestions refuses an unusable questions file", async () => {
	const misnamed = await questionRepo({ contractName: "x.json" });
	await assert.rejects(checkQuestions(misnamed.contract, misnamed.contractPath), /-contract\.json/);
	const empty = await questionRepo({ questions: "{}" });
	await assert.rejects(checkQuestions(empty.contract, empty.contractPath), /questions list/);
});

test("main exits 64 on an uncovered question with no Jev key", async () => {
	const repo = await questionRepo({ questions: questionsText("repeat:booking") });
	const specPath = path.join(repo.specs, "2026-10-18-x.md");
	await fs.writeFile(specPath, "# Spec\n");
	const stderr = sink();
	const code = await main(["spec", specPath, "--contract", repo.contractPath], {
		env: { JEV_CHECK_LOG: path.join(repo.dir, "log.jsonl"), JEV_KEY_FILE: path.join(repo.dir, "absent-key") },
		stdout: sink(),
		stderr,
	});
	assert.equal(code, 64);
	assert.match(stderr.text, /question repeat:booking has no contract item/);
});

const runWithKeyFile = async (ws, fileText, { env = {}, fetchImpl = jevFetch(0.9) } = {}) => {
	if (fileText !== null) await fs.writeFile(ws.keyFile, fileText);
	const stdout = sink();
	const stderr = sink();
	const code = await main(["spec", ws.specPath, "--contract", ws.contractPath], {
		env: { JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile, ...env },
		fetchImpl,
		stdout,
		stderr,
	});
	return { code, stdout, stderr, fetchImpl };
};

const exists = (file) =>
	fs.access(file).then(
		() => true,
		() => false,
	);

const bearerOf = (fetchImpl) => fetchImpl.auths[0];
const authFetch = (p) => {
	const fetchImpl = async (_url, init) => {
		fetchImpl.auths.push(init.headers.Authorization);
		return answer(p);
	};
	fetchImpl.auths = [];
	return fetchImpl;
};

for (const fileText of ["JEV_API_KEY=abc", "export JEV_API_KEY=abc", 'JEV_API_KEY="abc"', "export JEV_API_KEY='abc'"]) {
	test(`main reads the key from the key file: ${fileText}`, async () => {
		const ws = await workspace();
		const { code, fetchImpl } = await runWithKeyFile(ws, `${fileText}\n`, { fetchImpl: authFetch(0.9) });
		assert.equal(code, 0);
		assert.equal(bearerOf(fetchImpl), "Bearer abc");
	});
}

test("main prefers JEV_API_KEY from the environment", async () => {
	const ws = await workspace();
	const { fetchImpl } = await runWithKeyFile(ws, "JEV_API_KEY=file-key\n", {
		env: { JEV_API_KEY: "env-key" },
		fetchImpl: authFetch(0.9),
	});
	assert.equal(bearerOf(fetchImpl), "Bearer env-key");
});

const SKIP_ROWS = [
	{ name: "missing file", text: null, reason: (f) => `${f} does not exist; create it with the line JEV_API_KEY=<value>, or set JEV_API_KEY` },
	{ name: "empty file", text: "", reason: (f) => `no JEV_API_KEY in ${f}; add the line JEV_API_KEY=<value> to that file` },
	{ name: "only another variable", text: "OTHER=1\n", reason: (f) => `no JEV_API_KEY in ${f}; add the line JEV_API_KEY=<value> to that file` },
	{ name: "empty value", text: "JEV_API_KEY=\n", reason: (f) => `no JEV_API_KEY in ${f}; add the line JEV_API_KEY=<value> to that file` },
	{ name: "mode 000", text: "JEV_API_KEY=abc\n", mode: 0, reason: (f) => `cannot read ${f} (no permission); give the owner read access, for example chmod 600 ${f}` },
];

for (const row of SKIP_ROWS) {
	test(`main skips on a missing, empty or unreadable key file: ${row.name}`, async () => {
		const ws = await workspace();
		if (row.text !== null) await fs.writeFile(ws.keyFile, row.text);
		if (row.mode !== undefined) await fs.chmod(ws.keyFile, row.mode);
		const { code, stdout } = await runWithKeyFile(ws, null);
		assert.equal(code, 0);
		assert.equal(stdout.text, `jev-check skipped: ${row.reason(ws.keyFile)}\n`);
		const entries = await readLog(ws.logPath);
		assert.equal(entries.at(-1).skipped, row.reason(ws.keyFile));
	});
}

test("main never prints the key value", async () => {
	const ws = await workspace();
	const failing = async () => httpStatus(500);
	const { stdout, stderr } = await runWithKeyFile(ws, "JEV_API_KEY=VALUE-1234567890\n", { fetchImpl: failing });
	const log = await fs.readFile(ws.logPath, "utf8");
	for (const text of [stdout.text, stderr.text, log]) assert.doesNotMatch(text, /VALUE-1234567890/);
});

test("main reads the key file at every run", async () => {
	const ws = await workspace();
	await runWithKeyFile(ws, "JEV_API_KEY=first\n", { fetchImpl: authFetch(0.9) });
	const { fetchImpl } = await runWithKeyFile(ws, "JEV_API_KEY=second\n", { fetchImpl: authFetch(0.9) });
	assert.equal(bearerOf(fetchImpl), "Bearer second");
});

test("main prints the wait notice once", async () => {
	const ws = await workspace();
	const slow = async () => {
		await sleep(3200);
		return answer(0.9);
	};
	const { stderr } = await runWithKeyFile(ws, "JEV_API_KEY=abc\n", { fetchImpl: slow });
	assert.equal(stderr.text.split("jev-check: waiting for Jev\n").length - 1, 1);
});

test("appendLogLine removes a stale lock", async () => {
	const ws = await workspace();
	const lock = `${ws.logPath}.lock`;
	await fs.mkdir(path.dirname(ws.logPath), { recursive: true });
	await fs.writeFile(lock, "");
	const old = new Date(Date.now() - 31_000);
	await fs.utimes(lock, old, old);
	const started = Date.now();
	await appendLogLine(ws.logPath, "line\n");
	assert.ok(Date.now() - started < 1000);
	assert.equal(await fs.readFile(ws.logPath, "utf8"), "line\n");
	assert.equal(await exists(lock), false);
});

test("appendLogLine writes without a held lock after 5 seconds", async () => {
	const ws = await workspace();
	const lock = `${ws.logPath}.lock`;
	await fs.mkdir(path.dirname(ws.logPath), { recursive: true });
	await fs.writeFile(lock, "");
	const started = Date.now();
	await appendLogLine(ws.logPath, "line\n");
	const elapsed = Date.now() - started;
	assert.ok(elapsed >= 5000 && elapsed < 6000, `elapsed ${elapsed}`);
	assert.equal(await fs.readFile(ws.logPath, "utf8"), "line\n");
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
	await fs.writeFile(file, typeof input === "string" ? input : JSON.stringify(input));
	const stdout = sink();
	const stderr = sink();
	const code = await main(["findings", file], {
		env: { JEV_CHECK_LOG: ws.logPath, JEV_KEY_FILE: ws.keyFile, ...env },
		fetchImpl,
		stdout,
		stderr,
	});
	return { ws, file, code, stderr: stderr.text, output: code === 0 ? JSON.parse(stdout.text) : stdout.text };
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
	{ name: "a copy of a skipped finding", others: [finding(2), finding(2, { task: "task-2" })], skip: [1], asked: [] },
	{
		name: "two earlier findings with one title and place",
		others: [finding(2), finding(2, { task: "task-2" })],
		asked: [2],
	},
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
	[0.9, true],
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

test("a refused text leaves out one comparison", async () => {
	const { output } = await runFindings(
		{ findings: findingsUpTo(3), proposals: [proposal(2)] },
		{ fetchImpl: fakeFetch([httpStatus(413), answer(0.9)]) },
	);
	assert.deepEqual(output, {
		hints: [{ finding: 2, other: 1, p: 0.9 }],
		failed: [{ finding: 2, other: 0, cause: "HTTP 413" }],
		skipped: null,
	});
});

test("three refused texts in a row do not end the comparison", async () => {
	// More refused texts than calls in flight, so a later question starts after the third one.
	const responses = [...Array.from({ length: 12 }, () => httpStatus(413)), answer(0.9)];
	const { output } = await runFindings(
		{ findings: findingsUpTo(14), proposals: [proposal(13)] },
		{ fetchImpl: fakeFetch(responses) },
	);
	assert.deepEqual(output.hints, [{ finding: 13, other: 12, p: 0.9 }]);
	assert.equal(output.failed.length, 12);
});

test("findings gives the cause when each text is refused", async () => {
	const { output } = await runFindings(
		{ findings: findingsUpTo(2), proposals: [proposal(1)] },
		{ fetchImpl: fakeFetch([httpStatus(413)]) },
	);
	assert.equal(output.skipped, "HTTP 413");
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

test("the answers from before the end of the comparison stay", async () => {
	const fetchImpl = fakeFetch([answer(0.9), ...Array.from({ length: 6 }, () => httpStatus(500))]);
	const { output } = await runFindings({ findings: findingsUpTo(5), proposals: [proposal(4)] }, { fetchImpl });
	assert.deepEqual(output.hints, [{ finding: 4, other: 0, p: 0.9 }]);
	assert.equal(output.failed.length, 3);
	assert.equal(output.skipped, null);
});

test("a network error leaves out one comparison", async () => {
	const { code, output } = await runFindings(
		{ findings: findingsUpTo(3), proposals: [proposal(2)] },
		{ fetchImpl: fakeFetch([new TypeError("fetch failed"), answer(0.9)]) },
	);
	assert.equal(code, 0);
	assert.deepEqual(output.failed, [{ finding: 2, other: 0, cause: "network error" }]);
	assert.equal(output.hints.length, 1);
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

test("findings with no question skips nothing", async () => {
	const { output } = await runFindings({ findings: findingsUpTo(1), proposals: [proposal(0)] });
	assert.deepEqual(output, { hints: [], failed: [], skipped: null });
});

const validInput = () => ({ findings: findingsUpTo(2), proposals: [proposal(1)] });
const WRONG_FILES = [
	{ name: "text that is not JSON", text: '{"findings": [{"title": "Private words' },
	{ name: "no object", text: "null" },
	{ name: "findings not a list", change: (input) => (input.findings = {}) },
	{ name: "proposals not a list", change: (input) => (input.proposals = {}) },
	{ name: "a finding that is null", change: (input) => (input.findings[0] = null) },
	...["task", "id", "title", "where", "text", "harm"].map((field) => ({
		name: `a finding without ${field}`,
		change: (input) => delete input.findings[0][field],
	})),
	{ name: "a proposal that is null", change: (input) => (input.proposals[0] = null) },
	{ name: "an unknown finding index", change: (input) => (input.proposals[0].finding = 2) },
	{ name: "a finding index that is text", change: (input) => (input.proposals[0].finding = "1") },
	{ name: "skip not a list", change: (input) => (input.proposals[0].skip = 0) },
	{ name: "an unknown index in skip", change: (input) => (input.proposals[0].skip = [-1]) },
	{ name: "a residual that is a number", change: (input) => (input.proposals[0].residual = 1) },
];

for (const row of WRONG_FILES) {
	test(`a wrong file quotes no text: ${row.name}`, async () => {
		const input = validInput();
		row.change?.(input);
		const { code, file, stderr, output } = await runFindings(row.text ?? input);
		assert.equal(code, 64);
		assert.ok(stderr.includes(file));
		assert.doesNotMatch(stderr, /Private|title 1|text 1/);
		assert.equal(output, "");
	});
}

test("findings writes no log", async () => {
	const { ws } = await runFindings(validInput(), { fetchImpl: fakeFetch([answer(0.9)]) });
	assert.equal(await exists(ws.logPath), false);
});

test("main names both commands in the usage text", async () => {
	const stderr = sink();
	assert.equal(await main(["findings"], { env: {}, stdout: sink(), stderr }), 64);
	assert.match(stderr.text, /node jev-check\.mjs findings <file>/);
});

test("findings takes one file", async () => {
	const stderr = sink();
	assert.equal(await main(["findings", "a.json", "b.json"], { env: {}, stdout: sink(), stderr }), 64);
	assert.match(stderr.text, /usage:/);
});
