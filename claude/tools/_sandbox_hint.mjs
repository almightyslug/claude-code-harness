import { realpathSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";

const realOrSelf = (p) => {
	try {
		return realpathSync(p);
	} catch {
		return path.resolve(p);
	}
};

function underConfig(file) {
	const abs = path.resolve(file);
	const resolved = path.join(realOrSelf(path.dirname(abs)), path.basename(abs));
	const root = realOrSelf(process.env.CLAUDE_CONFIG_DIR || path.join(homedir(), ".claude"));
	return resolved === root || resolved.startsWith(root + path.sep);
}

/** Make an uncaught permission error under the config folder print the bare-command hint. */
export function installSandboxHint(tool) {
	const handle = (error) => {
		const denied = error?.code === "EPERM" || error?.code === "EACCES";
		if (denied && typeof error.path === "string" && underConfig(error.path)) {
			process.stderr.write(
				`${tool}: cannot write ${error.path}: the command ran inside the sandbox. ` +
					"Call the tool as one bare command, with no cd, ;, &&, |, >, loop or $(...).\n",
			);
		} else {
			process.stderr.write(`${error?.stack ?? error}\n`);
		}
		process.exit(1);
	};
	process.on("uncaughtException", handle);
	process.on("unhandledRejection", handle);
}
