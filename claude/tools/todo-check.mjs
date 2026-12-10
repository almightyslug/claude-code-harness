// Finds the open TODO.md items that name a file of a plan and that the plan does not answer.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";

const ITEM = /^- (.*?\([^()]*\)): /;
const TAKE = /^[-*\s]*\**TODO:\**\s*(.*?)\s*$/;
const SKIP = /^[-*\s]*\**Skips TODO:\**\s*(.*?\([^()]*\)):\s*(\S.*)$/;

function unfencedLines(lines) {
	let inFence = false;
	return lines.filter((line) => {
		if (line.startsWith("```")) inFence = !inFence;
		return !inFence && !line.startsWith("```");
	});
}

function wherePaths(line) {
	const where = line.slice(line.lastIndexOf(" Where: ") + " Where: ".length).replace(/\.\s*$/, "");
	return where
		.split(";")
		.map((p) => p.trim().replace(/^`|`$/g, "").replace(/:\d+(?:[-,]\d+)*$/, ""))
		.filter((p) => p && !p.startsWith("~") && !path.isAbsolute(p));
}

/** Returns the open items of the TODO.md at the top of the repository of planPath, or [] without one. */
export function openItems(planPath) {
	let text;
	try {
		const root = execFileSync("git", ["rev-parse", "--show-toplevel"], {
			cwd: path.dirname(path.resolve(planPath)),
			encoding: "utf8",
			timeout: 10_000,
			stdio: ["ignore", "pipe", "ignore"],
		}).trim();
		text = readFileSync(path.join(root, "TODO.md"), "utf8");
	} catch {
		return [];
	}
	return text
		.split("\n")
		.filter((line) => ITEM.test(line) && line.includes(" Where: "))
		.map((line) => ({ title: line.match(ITEM)[1], paths: wherePaths(line) }));
}

/** Returns the plan lines before the first task heading that is outside a code fence. */
export function planHead(text) {
	const lines = text.split("\n");
	let inFence = false;
	for (let i = 0; i < lines.length; i++) {
		if (lines[i].startsWith("```")) inFence = !inFence;
		else if (!inFence && /^### Task \d+:/.test(lines[i])) return lines.slice(0, i);
	}
	return lines;
}

const names = (item, file) => item.paths.some((p) => p === file || (p.endsWith("/") && file.startsWith(p)));

/**
 * Returns the defects of the TODO: and Skips TODO: lines of a plan.
 * head is the line list before the first task; tasks hold number, lines and files.
 */
export function todoDefects(items, head, tasks) {
	const titles = new Set(items.map((i) => i.title));
	const defects = [];
	const answered = new Set();
	for (const line of unfencedLines(head)) {
		const skip = line.match(SKIP);
		if (!skip) continue;
		answered.add(skip[1]);
		if (!titles.has(skip[1]))
			defects.push(`Plan head: Skips TODO: "${skip[1]}" is not an open item of TODO.md`);
	}
	for (const task of tasks) {
		for (const line of unfencedLines(task.lines)) {
			const take = line.match(TAKE);
			if (!take) continue;
			answered.add(take[1]);
			if (!titles.has(take[1]))
				defects.push(`Task ${task.number}: TODO: "${take[1]}" is not an open item of TODO.md`);
			if (!task.files.includes("TODO.md"))
				defects.push(`Task ${task.number}: TODO: line, but TODO.md is not in the file list`);
		}
	}
	for (const item of items) {
		if (answered.has(item.title)) continue;
		const task = tasks.find((t) => t.files.some((f) => names(item, f)));
		if (!task) continue;
		const file = task.files.find((f) => names(item, f));
		defects.push(
			`Task ${task.number}: changes ${file}, named by the open TODO.md item "${item.title}": add "TODO: ${item.title}" to the task that fixes it and removes the item from TODO.md, or "Skips TODO: ${item.title}: <reason>" to the plan head`,
		);
		answered.add(item.title);
	}
	return defects;
}
