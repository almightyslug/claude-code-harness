from __future__ import annotations

import sys
import unittest

from tests.helpers import HOOKS

sys.path.insert(0, str(HOOKS))

from _shell import (  # noqa: E402
    ParseError,
    command_word,
    expand,
    normalize,
    parse,
    resolve_cwd,
    substitutions,
)


def words(command: str) -> list[list[str]]:
    return [seg.argv for seg in parse(command)]


class ParseTest(unittest.TestCase):
    def test_separators(self):
        self.assertEqual(
            words("a 1 && b || c ; d | e\nf & g"),
            [["a", "1"], ["b"], ["c"], ["d"], ["e"], ["f"], ["g"]],
        )

    def test_quotes(self):
        seg, = parse("echo 'a b' \"c $X\" d\\ e")
        self.assertEqual(seg.argv, ["echo", "a b", "c $X", "d e"])
        self.assertEqual(seg.raw_argv, ["echo", "'a b'", '"c $X"', "d\\ e"])

    def test_quoted_separator_is_data(self):
        self.assertEqual(words('grep -rn "rm -rf; x" .'), [["grep", "-rn", "rm -rf; x", "."]])

    def test_command_substitution_is_one_word(self):
        self.assertEqual(words("echo $(ls a; ls b) x"), [["echo", "$(ls a; ls b)", "x"]])

    def test_heredoc_inside_substitution_is_not_split(self):
        command = "git commit -m \"$(cat <<'EOF'\nline; git push --force\nEOF\n)\""
        seg, = parse(command)
        self.assertEqual(seg.argv[:3], ["git", "commit", "-m"])
        self.assertEqual(len(seg.argv), 4)
        self.assertIn("git push --force", seg.argv[3])
        self.assertIsNone(seg.heredoc)

    def test_heredoc_body_with_parenthesis_inside_substitution(self):
        seg, = parse("git commit -m \"$(cat <<'EOF'\nitem 1) done\nEOF\n)\"")
        self.assertEqual(len(seg.argv), 4)

    def test_heredoc_attached_to_segment(self):
        first, second = parse("bash -s <<'EOF'\nrm -rf /; ls\nEOF\necho done")
        self.assertEqual(first.argv, ["bash", "-s"])
        self.assertEqual(first.heredoc, "rm -rf /; ls\n")
        self.assertEqual(second.argv, ["echo", "done"])

    def test_heredoc_dash_strips_tabs(self):
        seg, = parse("cat <<-EOF\n\tone\n\tEOF\n")
        self.assertEqual(seg.heredoc, "one\n")

    def test_herestring_is_heredoc(self):
        seg, = parse('bash <<< "rm -rf x"')
        self.assertEqual(seg.argv, ["bash"])
        self.assertEqual(seg.heredoc, "rm -rf x")

    def test_redirects(self):
        seg, = parse("cat < in.txt > out.txt 2>>err.log 2>&1 &>\"$T/all\"")
        self.assertEqual(seg.argv, ["cat"])
        self.assertEqual(
            seg.redirects,
            [("<", "in.txt"), (">", "out.txt"), (">>", "err.log"), (">", '"$T/all"')],
        )

    def test_pattern_that_directly_follows_a_word_is_kept(self):
        for command, glued in (
            ("touch a(b)/c", "(b)/c"), ("touch 'a'(b|c)", "(b|c)"), ("echo >a(b)", "(b)"),
            ("touch a<->/c", "<->/c"), ("touch a<1-9>", "<1-9>"), ("touch a<->;ls", "<->;ls"), ("touch <-5>a", "<-5>a"),
            ("touch a", ""), ("touch a;(b)", ""), ("touch a (b)", ""), ("touch a>b", ""), ("touch a<b", ""),
            ("touch a<-", ""), ("touch 'a(b)<->'", ""), ("touch a >(b)", ""),
        ):
            with self.subTest(command=command):
                self.assertEqual(parse(command)[0].glued, glued)

    def test_assignments(self):
        first, second = parse('T=$(mktemp -d) && rm -rf "$T"')
        self.assertEqual(first.assigns, {"T": "$(mktemp -d)"})
        self.assertEqual(first.argv, [])
        self.assertEqual(second.argv, ["rm", "-rf", "$T"])
        self.assertEqual(second.raw_argv[2], '"$T"')

    def test_assignment_after_command_word_is_argument(self):
        seg, = parse("make X=1")
        self.assertEqual(seg.argv, ["make", "X=1"])
        self.assertEqual(seg.assigns, {})

    def test_raw_text_of_segment(self):
        first, second = parse("ls  -la   &&  echo 'a  b'")
        self.assertEqual(first.raw, "ls  -la")
        self.assertEqual(second.raw, "echo 'a  b'")

    def test_reserved_words_and_subshells_reach_command_position(self):
        self.assertIn(["rm", "-rf", "x"], words("if true; then rm -rf x; fi"))
        self.assertEqual(words("(cd a && rm -rf b)"), [["cd", "a"], ["rm", "-rf", "b"]])
        self.assertIn(["rm", "-rf", "y"], words("{ rm -rf y; }"))

    def test_comment_is_skipped(self):
        self.assertEqual(words("ls # rm -rf x\npwd"), [["ls"], ["pwd"]])

    def test_unterminated_quote_raises(self):
        with self.assertRaises(ParseError):
            parse('echo "unterminated')

    def test_unterminated_substitution_raises(self):
        with self.assertRaises(ParseError):
            parse("echo $(ls")


class CommandWordTest(unittest.TestCase):
    def first(self, command: str) -> list[str]:
        return command_word(parse(command)[0])

    def test_rtk_proxy(self):
        self.assertEqual(self.first("rtk proxy git push"), ["git", "push"])

    def test_rtk(self):
        self.assertEqual(self.first("rtk git push --force"), ["git", "push", "--force"])

    def test_sudo_env_xargs_with_options(self):
        self.assertEqual(self.first("sudo -u root env -i FOO=1 rm -rf x"), ["rm", "-rf", "x"])
        self.assertEqual(self.first("xargs -n 1 -0 rm -f"), ["rm", "-f"])

    def test_bsd_env_options_with_argument(self):
        self.assertEqual(self.first("env -P /usr/bin rm -rf ~"), ["rm", "-rf", "~"])
        self.assertEqual(self.first("env -U root rm -rf ~"), ["rm", "-rf", "~"])

    def test_sudo_options_with_argument(self):
        self.assertEqual(self.first("sudo -R /chroot rm -rf ~"), ["rm", "-rf", "~"])
        self.assertEqual(self.first("sudo -c class rm -rf ~"), ["rm", "-rf", "~"])

    def test_sudo_assignment(self):
        self.assertEqual(self.first("sudo FOO=1 rm -rf ~"), ["rm", "-rf", "~"])

    def test_env_split_string(self):
        self.assertEqual(self.first('env -S "rm -rf ~"'), ["rm", "-rf", "~"])
        self.assertEqual(self.first("env --split-string='rm -rf ~' -v"), ["rm", "-rf", "~", "-v"])


class NormalizeTest(unittest.TestCase):
    def test_rtk_prefix_removed(self):
        self.assertEqual(normalize("rtk git push --force"), "git push --force")

    def test_every_segment_and_whitespace(self):
        self.assertEqual(
            normalize("  rtk proxy git   status &&\trtk git push "),
            "git status && git push",
        )

    def test_whitespace_inside_quotes_kept(self):
        self.assertNotEqual(normalize("echo 'a  b'"), normalize("echo 'a b'"))

    def test_parse_error_falls_back_to_words(self):
        self.assertEqual(normalize('rtk  echo "x'), 'echo "x')


class ResolveCwdTest(unittest.TestCase):
    def test_leading_cd_folded(self):
        self.assertEqual(resolve_cwd("cd '/r/w' && rm -rf x", "/r"), ("/r/w", "rm -rf x"))

    def test_relative_cd(self):
        self.assertEqual(resolve_cwd("cd sub && ls", "/r"), ("/r/sub", "ls"))

    def test_no_cd(self):
        self.assertEqual(resolve_cwd("rm -rf x", "/r"), ("/r", "rm -rf x"))

    def test_cd_with_unresolved_variable_not_folded(self):
        self.assertEqual(resolve_cwd('cd "$X" && ls', "/r"), ("/r", 'cd "$X" && ls'))


class ExpandTest(unittest.TestCase):
    def test_assigned_temp_variable(self):
        self.assertEqual(expand('"$T"', {"T": "<TMP>"}), "<TMP>")
        self.assertEqual(expand('"${T}/sub"', {"T": "<TMP>"}), "<TMP>/sub")

    def test_mktemp_substitution_is_temp_marker(self):
        self.assertEqual(expand("$(mktemp -d)", {}), "<TMP>")
        self.assertEqual(expand('"$(mktemp -d -t x)"', {}), "<TMP>")

    def test_mktemp_with_second_command_is_unresolved(self):
        self.assertIsNone(expand("$(mktemp -d\necho /Users/x)", {}))
        self.assertIsNone(expand("`mktemp -d\necho /Users/x`", {}))
        self.assertIsNone(expand("$(mktemp -d # )", {}))

    def test_single_quotes_stay_literal(self):
        self.assertEqual(expand("'$T'", {"T": "<TMP>"}), "$T")

    def test_home_and_tmpdir(self):
        env = {"HOME": "/h", "TMPDIR": "/t/"}
        self.assertEqual(expand("~/x", env), "/h/x")
        self.assertEqual(expand("$HOME/x", env), "/h/x")
        self.assertEqual(expand('"$TMPDIR"y', env), "/t/y")

    def test_unresolved(self):
        self.assertIsNone(expand("$UNKNOWN/x", {}))
        self.assertIsNone(expand("$(ls)", {}))
        self.assertIsNone(expand("~other/x", {"HOME": "/h"}))
        self.assertIsNone(expand("${T:-/}", {"T": "/x"}))


class SubstitutionsTest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(substitutions('"$(ls a)"x`pwd`'), ["ls a", "pwd"])
        self.assertEqual(substitutions(">(tee log)"), ["tee log"])

    def test_nested_outermost_first(self):
        self.assertEqual(substitutions("$(echo $(rm -rf /))"), ["echo $(rm -rf /)", "rm -rf /"])

    def test_single_quotes_are_literal(self):
        self.assertEqual(substitutions("'$(rm -rf /)'"), [])

    def test_redirect_target(self):
        seg, = parse("cat < <(rm -rf /)")
        self.assertEqual(substitutions(seg.redirects[0][1]), ["rm -rf /"])

    def test_assign_value(self):
        seg, = parse("X=$(rm -rf /)")
        self.assertEqual(substitutions(seg.assigns["X"]), ["rm -rf /"])

    def test_quoted_heredoc_in_substitution_hides_inner_text(self):
        seg, = parse("git commit -m \"$(cat <<'EOF'\n$(rm -rf /)\nEOF\n)\"")
        self.assertEqual(substitutions(seg.raw_argv[3]), ["cat <<'EOF'\n$(rm -rf /)\nEOF\n"])


if __name__ == "__main__":
    unittest.main()
