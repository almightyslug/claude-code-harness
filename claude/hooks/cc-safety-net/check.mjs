// Read {command, cwd} from stdin and print the decision of cc-safety-net as JSON.
import { readFileSync } from "node:fs";
import { checkCommand } from "./package/dist/api.js";

const { command, cwd } = JSON.parse(readFileSync(0, "utf8"));
// The program skips a rulebook that it cannot read and gives no error.
if (checkCommand({ command: "gh pr merge 1", cwd }).kind !== "deny") {
  throw new Error("the rulebook of the harness did not load");
}
console.log(JSON.stringify(checkCommand({ command, cwd })));
