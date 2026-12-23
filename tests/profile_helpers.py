"""Shared helpers for the tests of the project profile."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from tests.helpers import GIT_ENV, REPO

COPY_NAME = "project-profile.schema.json"
SOURCE_SCHEMA = REPO / "claude" / "skills" / "project-profile" / COPY_NAME
PROFILE_TEXT = (
    "# yaml-language-server: $schema=project-profile.schema.json\n"
    "schema: 2\n"
    "name: demo\n"
    "description: A test project.\n"
    "languages: [en]\n"
    "zones: {}\npeople: {}\ndata: {}\ncomponents: {}\nflows: {}\n"
)


def write_schema_copy(folder):
    shutil.copyfile(SOURCE_SCHEMA, Path(folder) / COPY_NAME)


def git(repo, *args):
    env = {**os.environ, **GIT_ENV}
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


def commit_file(repo, name, text):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", f"change {name}")
