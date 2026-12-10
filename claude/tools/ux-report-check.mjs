#!/usr/bin/env node
// Checks the output format of a ux-spec-review report. Usage: ux-report-check.mjs <report.md>
import { readFileSync } from "node:fs";

const SECTIONS = ["Tasks walked", "Findings", "Checks with no findings"];
const COLUMNS = 7;

function splitRow(line) {
	return line
		.trim()
		.replace(/^\||\|$/g, "")
		.split(/(?<!\\)\|/)
		.map((cell) => cell.trim());
}

function findingsRows(text) {
	const start = text.split("\n").findIndex((l) => l.trim() === "## Findings");
	if (start < 0) return [];
	const rows = [];
	for (const line of text.split("\n").slice(start + 1)) {
		if (/^## /.test(line)) break;
		if (!line.trim().startsWith("|")) continue;
		rows.push(splitRow(line));
	}
	return rows.slice(2);
}

function checkRow(cells, index, previousSev) {
	const at = `Row ${index + 1}`;
	if (cells.length !== COLUMNS) {
		return { defects: [`${at}: ${cells.length} columns, expected ${COLUMNS}`] };
	}
	const [num, , quote, rule, sev, , flag] = cells;
	const defects = [];
	if (!/^\d+$/.test(num)) defects.push(`${at}: # "${num}" is not an integer`);
	if (!quote.startsWith('"') && !quote.startsWith("silent:")) {
		defects.push(`${at}: spec quote must start with " or silent:`);
	}
	if (rule === "") defects.push(`${at}: Rule is empty`);
	const sevValue = /^[1-4]$/.test(sev) ? Number(sev) : null;
	if (sevValue === null) {
		defects.push(`${at}: Sev "${sev}" is not 1 to 4`);
	} else if (previousSev !== null && sevValue > previousSev) {
		defects.push(`${at}: Sev ${sevValue} is higher than the row above`);
	}
	if (flag !== "yes" && flag !== "no") {
		defects.push(`${at}: last column "${flag}" is not yes or no`);
	}
	return { defects, sev: sevValue };
}

const file = process.argv[2];
if (!file) {
	console.error("usage: ux-report-check.mjs <report.md>");
	process.exit(2);
}
const text = readFileSync(file, "utf8");
const defects = [];
for (const name of SECTIONS) {
	if (!new RegExp(`^## ${name}\\s*$`, "m").test(text)) {
		defects.push(`Missing section: ## ${name}`);
	}
}
let previousSev = null;
findingsRows(text).forEach((cells, index) => {
	const result = checkRow(cells, index, previousSev);
	defects.push(...result.defects);
	if (result.sev != null) previousSev = result.sev;
});
if (defects.length > 0) console.log(defects.join("\n"));
process.exit(defects.length > 0 ? 1 : 0);
