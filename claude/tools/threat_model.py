#!/usr/bin/env python3
"""Print the threat model of a project: for each component its entries, the data in reach and the accepted limits.

The components, flows and zones come from project-profile.yaml in the checkout. The facts that rate a finding
(gives, input_by, accepted) count from the merge base with the default branch.

Exit 0: a model, or a project with no profile. Exit 1: a broken profile, no merge base or a missing Python
package. Exit 2: no git repository, or a file that cannot be written. With --out, each state of the profile exits 0.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from _accepted_limits import LimitChange, changed_limits, limits  # noqa: E402
from _findings_log import one_line, write_log  # noqa: E402
from _progress import progress  # noqa: E402
from profile_check import (  # noqa: E402
    BLOCKS, HARNESS_SCHEMA, SCHEMA_NAME, access_of, check_profile, load_profile, load_schema, missing_library,
    parse_profile, tool_view,
)

PROFILE_NAME = "project-profile.yaml"
ABSENT = "not in the profile"
RUN_AGAIN = "then run threat_model.py again."
NO_MODEL = "There is no threat model: "
LIFETIMES = {"service": "runs all the time", "datastore": "runs all the time",
             "job": "ends after its work", "llm": "ends after its work"}
TEXT_FIELDS = ("access", "class", "gives", "kind", "zone", "from", "to", "auth", "description")
LIST_FIELDS = ("keeps", "carries", "writes", "input_by")
REMOTE_BRANCHES = ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master")
LOCAL_BRANCHES = ("refs/heads/main", "refs/heads/master")


class NoModel(Exception):
    """The project gives no model: kind is absent, broken or no-base; the text is the last line of the output."""

    def __init__(self, kind: str, line: str, defects: list[str] | None = None):
        super().__init__(line)
        self.kind = kind
        self.defects = defects or []


class Model:
    """The structure of the checkout with the facts of the merge base."""

    def __init__(self, profile: dict, base: dict, takes_limits: bool):
        self.takes_limits = takes_limits
        self._profile = profile
        self._now = _readable(profile)
        self._base = base

    def components(self) -> list[str]:
        """Return the name of each component of the checkout."""
        return list(self._now["components"])

    def missing(self, component: str) -> list[str]:
        """Return the facts of a component that the merge base lacks; an empty list means complete facts."""
        if component not in self._base["components"]:
            return [f"the component {component}"]
        lacking = [f"input_by of {component}"] if self._lacks_input(component) else []
        return lacking + [f"gives of {item}" for item in self._in_reach(component) if not self._gives(item)]

    def accepted(self, component: str) -> dict[str, str]:
        """Return the accepted limits of a component that are in effect."""
        return {name: text for (owner, name), text in limits(self._base).items() if owner == component}

    def base_flows(self) -> set[str]:
        """Return the names of the flows at the merge base."""
        return set(self._base["flows"])

    def flows_to(self, component: str) -> set[str]:
        """Return the names of the flows of the checkout that go to a component."""
        return set(self._flows(component, "to"))

    def proposed(self) -> list[LimitChange]:
        """Return the accepted limits that the checkout adds or changes; they have no effect."""
        return [change for change in changed_limits(self._base, self._profile) if change.new is not None]

    def _component(self, name: str) -> dict:
        return self._now["components"].get(name, {})

    def _sections(self) -> list[str]:
        return [name for name in self.components() if self._component(name).get("kind") != "external"]

    def _lacks_input(self, component: str) -> bool:
        return (self._component(component).get("kind") != "datastore"
                and "input_by" not in self._base["components"].get(component, {}))

    def _gives(self, item: str) -> str | None:
        return self._base["data"].get(item, {}).get("gives")

    def _flows(self, component: str, *ends: str) -> dict[str, dict]:
        return {name: flow for name, flow in self._now["flows"].items()
                if component in [flow.get(end) for end in ends]}

    def _written(self, component: str) -> list[str]:
        flows = self._flows(component, "from", "to").values()
        return list(dict.fromkeys(target for flow in flows for target in flow.get("writes", [])))

    def _in_reach(self, component: str) -> list[str]:
        flows = self._flows(component, "from", "to").values()
        items = [*self._component(component).get("keeps", []),
                 *(item for flow in flows for item in flow.get("carries", [])),
                 *(item for store in self._written(component) for item in self._component(store).get("keeps", []))]
        return list(dict.fromkeys(items))

    def _index_line(self, name: str) -> str:
        description = one_line(self._component(name).get("description", ABSENT))
        return _bullet(f"{name}: {re.split(r'(?<=[.!?]) ', description)[0]}")

    def _content_by(self, name: str) -> str:
        versions = [side["components"].get(name, {}).get("input_by") for side in (self._now, self._base)]
        if versions == [None, None]:
            return ABSENT
        sources = dict.fromkeys(source for version in versions for source in version or [])
        return ", ".join(sources) or "only files of the developer"

    def _limits_without_section(self) -> list[str]:
        """Return each component with a limit and no section: it is external, or the branch removes it."""
        owners = [*(owner for owner, _ in limits(self._base)), *(change.component for change in self.proposed())]
        return [name for name in dict.fromkeys(owners) if name not in self._sections()]

    def _limit_lines(self, name: str) -> list[str]:
        proposed = [f"{change.name}: {change.new}" for change in self.proposed() if change.component == name]
        return [*_group("accepted", [f"{limit}: {text}" for limit, text in self.accepted(name).items()]),
                *(_group("proposed in this branch, no effect", proposed) if proposed else [])]

    def _section(self, name: str) -> list[str]:
        component = self._component(name)
        kind = component.get("kind", ABSENT)
        entries = [f"{flow}: from {fields.get('from', ABSENT)}, "
                   f"access {access_of(self._now, fields.get('from')) or ABSENT}, auth: {fields.get('auth', ABSENT)}, "
                   f"carries: {', '.join(fields.get('carries', [ABSENT]))}"
                   for flow, fields in self._flows(name, "to").items()]
        data = [f"{item}: class {self._now['data'].get(item, {}).get('class', ABSENT)}, "
                f"gives: {self._gives(item) or ABSENT}" for item in self._in_reach(name)]
        missing = self.missing(name)
        return [
            f"## {one_line(name)}", "",
            _bullet(f"kind: {kind}, {LIFETIMES.get(kind, f'lifetime: {ABSENT}')}"),
            _bullet(f"zone: {component.get('zone', ABSENT)}, who can send: {access_of(self._now, name) or ABSENT}"),
            *_group("entries", entries),
            _bullet(f"content by: {self._content_by(name)}"),
            *_group("goes to", [f"{flow}: to {fields.get('to', ABSENT)}"
                                for flow, fields in self._flows(name, "from").items()]),
            _bullet(f"writes: {', '.join(self._written(name)) or 'none'}"),
            *_group("data in reach", data),
            *self._limit_lines(name),
            _bullet(f"facts: incomplete: {', '.join(missing)}" if missing else "facts: complete"), "",
        ]


def render(model: Model) -> str:
    """Return the whole output: the index, a section for each component that is not external, and the last line.

    Each other component with an accepted limit has a section with its limits only.
    """
    lines = ["# Components", "", *map(model._index_line, model.components()), ""]
    for name in model._sections():
        lines += model._section(name)
    for name in model._limits_without_section():
        lines += [f"## {one_line(name)}", "", *model._limit_lines(name), ""]
    return "\n".join([*lines, last_line(model)]) + "\n"


def last_line(model: Model) -> str:
    """Return the line that names each fact that the default branch lacks, and the ones that this branch adds."""
    components = [name for name in model._sections() if model._lacks_input(name)]
    in_reach = dict.fromkeys(item for name in model._sections() for item in model._in_reach(name))
    data = [item for item in in_reach if not model._gives(item)]
    if not components and not data:
        return "The profile has all facts."
    names = [f"{label} {', '.join(found)}" for label, found in (("components", components), ("data", data)) if found]
    added = [f"input_by of {name}" for name in components if "input_by" in model._component(name)]
    added += [f"gives of {item}" for item in data if model._now["data"].get(item, {}).get("gives")]
    line = (f"The profile of the default branch lacks input_by for {len(components)} components "
            f"and gives for {len(data)} data items: {'; '.join(names)}.")
    return one_line(line + (f" This branch adds: {', '.join(added)}." if added else ""))


def load_model(repo: Path) -> Model:
    """Build the model of the repository that holds the folder repo.

    Raises NoModel when the profile gives no model, RuntimeError with the install line when a Python package is
    missing, and OSError when git finds no work tree.
    """
    library = missing_library()
    if library:
        raise RuntimeError(library)
    root = _root(repo)
    path = root / PROFILE_NAME
    if not path.exists():
        raise NoModel("absent", f"This project has no {PROFILE_NAME}. Make one with the skill project-profile, {RUN_AGAIN}")
    profile, defects = load_profile(path)
    schema_path = root / SCHEMA_NAME
    schema, schema_defects = load_schema(schema_path if schema_path.exists() else HARNESS_SCHEMA)
    defects = defects or schema_defects or check_profile(profile, schema)
    if defects:
        shown = [one_line(line.removeprefix(f"{root}{os.sep}")) for line in defects]
        raise NoModel("broken", f"{NO_MODEL}{PROFILE_NAME} has {len(shown)} defects. Correct the lines above, "
                                f"{RUN_AGAIN}", shown)
    return Model(profile, _base_profile(root), _takes_limits(schema))


def _git(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="surrogateescape")


def _root(folder: Path) -> Path:
    found = _git(folder, "rev-parse", "--show-toplevel")
    if found.returncode:
        raise OSError(one_line(found.stderr) + "; give the folder of a git repository")
    return Path(found.stdout.removesuffix("\n"))


def _base_profile(root: Path) -> dict:
    """Return the tool view of the profile at the merge base; it is empty when that profile cannot be read."""
    return tool_view(parse_profile(_base_text(root), PROFILE_NAME)[0])[0]


def _base_text(root: Path) -> str:
    """Return the text of the profile at the merge base with the default branch, or "" when there is none.

    Raises NoModel for a repository with a remote and no merge base.
    """
    has_remote = bool(_git(root, "remote").stdout.strip())
    branch = next((ref for ref in (REMOTE_BRANCHES if has_remote else LOCAL_BRANCHES)
                   if _git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}").returncode == 0), None)
    found = _git(root, "merge-base", "HEAD", branch) if branch else None
    if found and found.returncode == 0:
        return _git(root, "show", f"{found.stdout.strip()}:{PROFILE_NAME}").stdout
    if not has_remote:
        return ""
    name = _git(root, "rev-parse", "--abbrev-ref", branch).stdout.strip() if branch else "the default branch of origin"
    raise NoModel("no-base", f"{NO_MODEL}git finds no common commit of this branch and {name}. "
                             f"Run git fetch origin, {RUN_AGAIN}")


def _takes_limits(node: object) -> bool:
    """Tell whether a schema, or a part of it, defines the field accepted."""
    if isinstance(node, dict):
        fields = node.get("properties")
        return (isinstance(fields, dict) and "accepted" in fields) or any(map(_takes_limits, node.values()))
    return isinstance(node, list) and any(map(_takes_limits, node))


def _readable(profile: dict) -> dict[str, dict[str, dict]]:
    """Return the objects of each block with the fields that have the form of the harness schema.

    The schema of a project can permit other values and forms, so an object stays without the field.
    """
    blocks = {block: profile.get(block) for block in BLOCKS}
    return {block: {str(name): _fields(fields) for name, fields in objects.items()}
            if isinstance(objects, dict) else {} for block, objects in blocks.items()}


def _fields(fields: object) -> dict:
    if not isinstance(fields, dict):
        return {}
    texts = {key: fields[key] for key in TEXT_FIELDS if isinstance(fields.get(key), str)}
    lists = {key: [item for item in fields[key] if isinstance(item, str)]
             for key in LIST_FIELDS if isinstance(fields.get(key), list)}
    return texts | lists


def _bullet(text: str, indent: str = "") -> str:
    # A text of the profile with a line break stays on its line, so it cannot imitate another part of the model.
    return f"{indent}- {one_line(text)}"


def _group(title: str, items: list[str]) -> list[str]:
    if not items:
        return [_bullet(f"{title}: none")]
    return [_bullet(f"{title}:"), *(_bullet(item, "  ") for item in items)]


def _output(error: NoModel, saved: bool) -> str:
    if saved:
        return NO_MODEL + "; ".join(error.defects) if error.defects else str(error)
    return "\n".join([*error.defects, str(error)])


def main(argv: list[str]) -> int:
    """Print the model of the repository, or write it to the file of --out; return the exit code."""
    parser = argparse.ArgumentParser(prog="threat_model.py", description="Print the threat model of a project.")
    parser.add_argument("repository", nargs="?", type=Path, default=Path("."),
                        help="a folder of the repository, default the current folder")
    parser.add_argument("--out", type=Path, help="write the output to this file; a broken profile then exits 0 too")
    args = parser.parse_args(argv)
    code = 0
    try:
        with progress("Reading the profile and the git history..."):
            try:
                text = render(load_model(args.repository))
            except NoModel as error:
                text = _output(error, saved=args.out is not None) + "\n"
                code = 0 if args.out or error.kind == "absent" else 1
        if args.out:
            write_log(args.out, text)
        else:
            print(text, end="")
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1
    except OSError as error:
        print(f"threat_model.py: {one_line(str(error))}", file=sys.stderr)
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
