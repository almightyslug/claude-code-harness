# Third-party licenses

The MIT license of the repository root does not apply to third-party code.
The table names every third-party dependency of the repository with its
license. The skills `security-audit` and `test-audit` are copied into the
repository: each folder keeps the license of its source, `third-party-skills.json`
names the source and pins the files with a SHA-256, and the license texts are in
this folder. The two program files of `cc-safety-net` and its `package.json` are copied
unchanged from the npm package. The other
dependencies are installed from their own sources and are not copied.

| Name | Source | Use | License | Text |
|---|---|---|---|---|
| `security-audit` | https://github.com/cloudflare/security-audit-skill | Copied to `claude/skills/security-audit` | MIT | `security-audit-skill.txt` |
| `test-audit` | https://github.com/openclaw/openclaw/tree/main/.agents/skills/test-audit | Copied to `claude/skills/test-audit` | MIT | `test-audit-skill.txt` |
| `cc-safety-net` 2.10.0 | https://www.npmjs.com/package/cc-safety-net | Copied to `claude/hooks/cc-safety-net/package` | MIT | `cc-safety-net.txt` |
| `superpowers` | https://github.com/obra/superpowers | Claude Code plugin | MIT | |
| `rtk` | https://github.com/rtk-ai/rtk | Installed by `install.sh` with Homebrew | Apache-2.0 | |
| `jscpd` | https://www.npmjs.com/package/jscpd | npm development dependency of the copy check | MIT | |
| `tree-sitter` | https://pypi.org/project/tree-sitter/ | PyPI development dependency of the copy check | MIT | |
| `tree-sitter-python` | https://pypi.org/project/tree-sitter-python/ | PyPI development dependency of the copy check | MIT | |
| `tree-sitter-rust` | https://pypi.org/project/tree-sitter-rust/ | PyPI development dependency of the copy check | MIT | |
| `tree-sitter-javascript` | https://pypi.org/project/tree-sitter-javascript/ | PyPI development dependency of the copy check | MIT | |
| `tree-sitter-typescript` | https://pypi.org/project/tree-sitter-typescript/ | PyPI development dependency of the copy check | MIT | |
| `tree-sitter-bash` | https://pypi.org/project/tree-sitter-bash/ | PyPI development dependency of the copy check | MIT | |
