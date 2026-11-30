#!/usr/bin/python3
"""Table tests for guard_git.py. Run: /usr/bin/python3 hooks/claude-code/test_guard_git.py"""
import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_git  # noqa: E402

BLOCKED_ANYWHERE = [
    # A redirect of output on a push, commit or merge: the shell writes the file before git starts.
    "git commit -m fix > -m",
    "git commit > log -m fix",
    'git commit -m "fix: >note" > log.txt',
    'git commit -m fix > ">log"',
    "git push origin feature > out.txt",
    "git push origin feature 2> err.txt",
    "git push origin feature >> out.txt",
    "git merge topic >/dev/null",
    "git push --force",
    "git push -f origin feature",
    "git push -fu origin feature",
    "git push --force-with-lease origin feature",
    "git push --force-with-lease=feature:abc origin feature",
    "git push origin +feature",
    "git push --mirror",
    "git push origin master",
    "git push origin main",
    "git push origin HEAD:master",
    "git push origin HEAD:refs/heads/master",
    "git push origin feature:refs/heads/main",
    "git push origin :master",
    "git push origin --delete master",
    "git push --all origin",
    "git push origin 'refs/heads/*:refs/heads/*'",
    "git push origin master 2>&1 | tail -5",
    "git -c core.quotepath=off push origin master",
    "git push -ofoo origin master",
    "git push --force-w origin feature",
    "git push --push-o --dry-run --force origin feature:feature",
    "git push --mirr",
    "git push origin --del master",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=push.default GIT_CONFIG_VALUE_0=matching git push origin",
    'git -c core.hooksPath=/tmp/none commit -m "fix: x"',
    'git -c trailer.credit.key=Co-Authored-By commit -m "fix: x"',
    'git --config-env=core.editor=E commit -m "fix: x"',
    'GIT_CONFIG_COUNT=1 git commit -m "fix: x"',
    "git merge --no-verify topic",
    "git merge -qsort --no-verify --no-ff --no-edit topic",
    "git push -vofoo origin main",
    "git -c remote.origin.push=foreign:master push origin",
    "git --config-env=push.default=P push origin feature",
    "git -c remote.origin.push=foreign:master push origin",
    "git --config-env=push.default=P push origin feature",
    "/usr/bin/git push -f",
    "FOO=1 git push -f",
    "env FOO=1 git push -f",
    "command git push -f",
    "echo ok; git push origin master",
    "git status && git push -f",
    "git status\ngit push -f",
    "(cd /tmp && git push -f)",
    "echo $(git push -f)",
    'bash -c "git push -f"',
    "zsh -lc 'git status && git push origin master'",
    "eval git push -f",
    "echo don't; git push -f",
    "bash <<EOF\ngit push -f\nEOF",
    "/bin/zsh -s <<EOF\ngh pr merge 1\nEOF",
    "bash<<EOF\ngit push -f\nEOF",
    "sh<<'EOF'\ngit push -f\nEOF",
    '"bash" <<EOF\ngit push -f\nEOF',
    "'/bin/sh' <<EOF\ngit push -f\nEOF",
    "cd /tmp && sh <<'EOF'\ngit push origin master\nEOF",
    "gh pr merge 12",
    "gh pr merge --squash --auto",
    "gh -R owner/repo pr merge 1",
    "gh pr --repo owner/repo merge 1",
    "GH_TOKEN=x gh pr merge 1",
    "gh api -X PUT repos/o/r/pulls/1/merge",
    "git push origin :",
    "{ git push --force origin feature; }",
    "{ git push origin master; }",
    "echo master | xargs git push origin",
    "printf 'master\\n' | xargs -n 1 git push --force origin",
    "xargs git push origin <<EOF\nmaster\nEOF",
    'git commit --no-verify -m "fix: x"',
    'git commit -n -m "fix: x"',
    'git commit -anm "fix: x"',
    'git commit --no-v -m "fix: x"',
    'git commit -mtrim --no-verify',
    'git commit -m fix 2>&1 --no-verify',
    "git commit -m --dry-run -n --allow-empty",
    "if git push --force origin feature; then echo ok; fi",
    "while git push origin master; do :; done",
    "git commit -u -n",
    "git commit -S -n -m x",
    "xargs env git push origin <<EOF\nmaster\nEOF",
    "xargs --max-args 1 git push --force origin",
    "printf master | xargs -I{} sh -c 'git push origin {}'",
    "echo 1 | xargs -I {} gh pr merge {}",
    "gh api --method PUT repos/o/r/pulls/1/merge",
    "gh api repos/o/r/merges -f base=master -f head=develop",
    "gh api graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
]

ALLOWED_ANYWHERE = [
    "git push origin feature",
    "git push -u origin wave-1",
    "git push origin develop",
    "git push origin HEAD:develop",
    "git push origin feature-master",
    "git push origin master-notes",
    "git push --no-force-with-lease origin feature",
    "git push -ofleet origin feature",
    "git push -o fleet origin feature",
    "git push -vo fleet origin feature",
    "git push --push-o fleet origin feature",
    "git push --push-option=fleet origin feature",
    "git push -ofoo origin feature",
    "git push -vofoo origin feature",
    "git merge topic",
    "git merge --no-ff -m 'merge topic' topic",
    "git merge -n topic",
    "git merge -qsort topic",
    "git commit -m fix 2>&1 | tail -1",
    'git commit -m "fix: display comments posted by an agent"',
    'git -c user.name="Brandon Perfetti" commit -m "fix: x"',
    'git -c core.quotepath=off commit -m "fix: x"',
    "git push origin feature 2>&1 | tail -5",
    "git push --dry-run origin master",
    "git push -n --force origin feature",
    'git commit -m "docs: never git push --force"',
    "git commit -mn",
    'git commit -am "fix: -n"',
    'git commit -uno -m "fix: x"',
    "echo xargs git",
    "git log --grep='gh pr merge'",
    'echo "git push -f"',
    "echo git push -f",
    "grep -r 'git push --force' .",
    "git fetch origin master",
    "git pull origin master",
    "git branch -f topic",
    "gh pr view 12",
    "gh pr list --state merged",
    'gh pr create --title "gh pr merge" --body "git push -f"',
    "gh api repos/o/r/pulls/1/merge",
    "gh api repos/o/r/pulls/1",
    "git commit -F - <<'EOF'\nfix: don't run this\ngit push --force\ngh pr merge 1\nEOF",
    "cat <<EOF > notes.md\ngit push origin master\nEOF",
    "./scripts/check.sh && git commit -F - <<'EOF'\nfix: x\n\ngh pr merge 3\nEOF",
    "./scripts/a.sh; ./b.zsh && git commit -F - <<'EOF'\nfix: x\ngit push -f\nEOF",
    "ls -la",
    "",
]


# (command, part of the reason, the next step the refusal names)
SHAPE_REFUSALS = [
    ("echo pushing && git push origin feature", "after another command", "Run the push as its own call"),
    ("git -C /nonexistent-checkout push", "could not be resolved", "git push <remote> <branch>"),
    ("GIT_DIR=/tmp/elsewhere/.git; git push origin feature", "configuration setting", "Name the remote and the branch"),
    ("git push origin feature &> out.txt", "with &>", "Write 2>&1 in its place"),
    ("git push origin feature > out.txt", "output redirected to a file", "without the redirect"),
    ("# note \\\ng\\\nit push origin feature", "continues onto the next", "Put the command on one line"),
    ("# note \\\ngit push origin feature", "continues onto the next", "Put the command on one line"),
    ("echo hi; git nosuchalias", "alias or unknown git command", "run it as its own call"),
    ("git send-pack origin HEAD:refs/heads/feature", "plumbing", "Use git push"),
    ("git -c alias.lg='!git log' lg", "shell alias (lg)", "Write the git command out in full"),
    ("git push origin " + " ".join(["wave-1"] * 21), "more than 20 branches", "Push fewer branches"),
    ("git --no-such-option push origin feature", "does not know (--no-such-option)", "without that option"),
    ("HOME=/tmp/elsewhere git push origin feature", "HOME set on the command", "without setting that variable"),
    ("XDG_CONFIG_HOME=/tmp/elsewhere git commit -m x", "XDG_CONFIG_HOME set on the command", "without setting that variable"),
    ("HOME=/tmp/elsewhere; git merge topic", "HOME set on the command", "without setting that variable"),
    # #298
    ("git status & git push origin feature", "in the background (&)", "join the commands with &&"),
    ("git push origin feature & git status", "in the background (&)", "join the commands with &&"),
    ("git commit -m fix & >log echo -n ok", "in the background (&)", "join the commands with &&"),
    ("git status &\ngit merge topic", "in the background (&)", "join the commands with &&"),
    ("bash -c 'git status & git push origin feature'", "in the background (&)", "join the commands with &&"),
    ("git status & bash -c 'git push origin feature'", "in the background (&)", "join the commands with &&"),
    ("git push -n --no-dry-run origin feature", "both a dry-run flag and --no-dry-run", "one of the two"),
    ("git push -n --no-dry-run -o --dry-run origin feature", "both a dry-run flag and --no-dry-run", "one of the two"),
    ("git push --dry-run --no-dry origin -o -n feature", "both a dry-run flag and --no-dry-run", "one of the two"),
    # #306: a & after a # is still the operator, but the refusal says to drop the comment.
    ("git commit -m fix # R&D", "after a # on its line", "drop the comment"),
    ("git status && git merge topic # R&D", "after a # on its line", "drop the comment"),
    ("bash -c 'git merge topic # R&D'", "after a # on its line", "drop the comment"),
    # A & before any # on its line, or on another line, is the background & the earlier rule names.
    ("git commit -m x # R&D\ngit status & git push origin feature", "in the background (&)", "join the commands with &&"),
    # The released reader reads a `bash -c` body on its own first, so this body is worded by its
    # own # and &; the advice names both next steps.
    ("git status & bash -c 'git commit -m x # R&D'", "after a # on its line", "join the commands with &&"),
]


def make_repo(root, name, branch, email=guard_git.AUTHOR_EMAIL):
    path = os.path.join(root, name)
    subprocess.run(["git", "init", "-q", "-b", branch, path], check=True)
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", email)
    git(path, "config", "core.hooksPath", os.path.join(path, ".no-hooks"))  # fixtures commit trailers on purpose
    git(path, "config", "commit.gpgsign", "false")
    # A resolvable HEAD and the branches the push shapes name: the guard reads real history now.
    git(path, "-c", "user.email=" + guard_git.AUTHOR_EMAIL, "commit", "-q", "--allow-empty", "-m", "init")
    for other in ("develop", "wave-1", "feature-master", "master-notes"):
        if other != branch:
            git(path, "branch", other)
    return path


def git(path, *args):
    subprocess.run(["git", "-C", path] + list(args), check=True, capture_output=True)


def commit_as(path, email):
    git(path, "-c", "user.email=" + email, "commit", "-q", "--allow-empty", "-m", "test")


# guard_git.py at v2026.11.17.2 with one line changed: BANNED's footer phrase as words (#280).
RELEASED_SHA256 = "ff1d54c6424d3b14c082acaef4d47030b7734bc5cdb09f69b302a2df2d201c13"
MARKER = "# ==== additional refusals (#236): everything above this line is the guard as released ====\n"
RELEASED_TAIL = 'if __name__ == "__main__":\n    main()\n'


def assert_refused(case, mark, command, directory):
    """The guard refuses the call; where the released guard alone would admit it, for this reason."""
    reason = guard_git.check_command(command, directory)
    case.assertIsNotNone(reason, command)
    if guard_git.released_check(command, directory) is None:
        case.assertIn(mark, reason)


unittest.TestCase.assertRefused = assert_refused


def setUpModule():
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import store_check  # scratch never goes in a store (#326)
    store_check.refuse_store_scratch()


class InvariantTest(unittest.TestCase):
    """The guard is the released guard plus refusals: it never admits what the released one refuses."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard_git.py"), encoding="utf-8") as handle:
            cls.source = handle.read()

    def test_the_released_text_is_unchanged(self):
        """Everything above the marker, with the two lines that closed the released file, is the
        pinned text: that file byte for byte but for #280's one line. An edit to it fails here."""
        self.assertEqual(self.source.count(MARKER), 1)
        released, _, added = self.source.partition(MARKER)
        self.assertEqual(hashlib.sha256((released + RELEASED_TAIL).encode("utf-8")).hexdigest(), RELEASED_SHA256)
        self.assertTrue(added.endswith(RELEASED_TAIL))

    def test_nothing_added_rebinds_a_released_name(self):
        """The released functions look their helpers up by name when they run, so a name bound
        again below the marker would change them. Only check_command and main are wrapped."""
        released, _, _ = self.source.partition(MARKER)
        first_added = released.count("\n") + 1

        def bound(node):
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                return {node.name}
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                return {(alias.asname or alias.name).split(".")[0] for alias in node.names}
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []
            return {name.id for target in targets for name in ast.walk(target) if isinstance(name, ast.Name)}

        before, after = set(), set()
        for node in ast.parse(self.source).body:
            (after if node.lineno > first_added else before).update(bound(node))
        self.assertEqual(before & after, {"check_command", "main"})
        # And nothing below the marker reaches into the module to rebind by another route, but in main.
        _, _, added = self.source.partition(MARKER)
        self.assertNotIn("globals()", added)
        self.assertEqual(added.count("module.check_command"), 2)  # main: set for the released printer, then restored

    def test_what_the_released_guard_refuses_is_refused(self):
        """Over every command in this file's tables: a refusal by the released guard is a refusal.
        The differential test holds the same over its rows, on real fixtures."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repos = [make_repo(tmp.name, "inv-" + branch, branch) for branch in ("master", "feature")]
        with mock.patch.object(guard_git, "gh_read", return_value="develop"):
            for command in BLOCKED_ANYWHERE + ALLOWED_ANYWHERE + [row[0] for row in SHAPE_REFUSALS]:
                for repo in repos:
                    if guard_git.released_check(command, repo) is not None:
                        with self.subTest(command=command):
                            self.assertIsNotNone(guard_git.check_command(command, repo))

    def test_a_released_refusal_keeps_the_released_wording(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard_git.py")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = make_repo(tmp.name, "wording", "feature")

        def said(command):
            payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": repo}
            out = subprocess.run(["/usr/bin/python3", "-I", script], input=json.dumps(payload), capture_output=True, text=True, check=True).stdout
            return json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]

        self.assertEqual(said("git push --force origin feature"), "Blocked by ~/.claude/hooks/guard_git.py: this is a force-push. The working agreements keep that with Brandon; hand it back rather than routing around this.")
        self.assertIn("RULE ZERO is checked by the commit-msg hook", said("git commit --no-verify -m x"))
        # A refusal reached only by reading the command as git will: still the released wording.
        git(repo, "config", "alias.p", "push")
        self.assertEqual(said("git p --force origin feature"), said("git push --force origin feature"))
        self.assertEqual(said("git --attr-source HEAD push origin master"), said("git push origin master"))
        # One released refusal is worded below the marker with its next step (#302); the verdict stays the released one.
        for command in (r"find . \( -name a -o -name b \) -print", "git log -S '(' --oneline"):
            with self.subTest(command=command):
                self.assertIsNotNone(guard_git.released_check(command, repo))
                reason = said(command)
                self.assertIn("a segment begins with an option. Rewrite it so no option follows", reason)
                self.assertIn('"A refusal that is not a broken setup"', reason)
                self.assertNotIn("hand it back", reason)
        for command in ("git log --oneline -S '('", "git grep -n '[(]' -- src", "find . -name a -print -o -name b -print"):
            with self.subTest(command=command):  # the forms the advice and the README name pass
                self.assertIsNone(guard_git.check_command(command, repo))
        # A reason that only quotes those words (a malformed Agent: line) keeps its own advice.
        git(repo, "commit", "-q", "--allow-empty", "-m", "fix: x\n\nAgent: a segment begins with an option")
        quoted = said("git push origin feature")
        self.assertIn("RULE ZERO: at most one Agent:", quoted)
        self.assertNotIn("Rewrite it so", quoted)


class GuardTest(unittest.TestCase):
    def setUp(self):
        # Every PR merge here reads as one into develop; MergeBaseTest varies the base.
        patcher = mock.patch.object(guard_git, "gh_read", return_value="develop")
        patcher.start()
        self.addCleanup(patcher.stop)

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.on_master = make_repo(cls.tmp.name, "on-master", "master")
        cls.on_main = make_repo(cls.tmp.name, "on-main", "main")
        cls.on_feature = make_repo(cls.tmp.name, "on-feature", "feature")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_blocked(self):
        for command in BLOCKED_ANYWHERE:
            with self.subTest(command=command):
                self.assertIsNotNone(guard_git.check_command(command, self.on_feature))

    def test_allowed(self):
        for command in ALLOWED_ANYWHERE:
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.on_feature))

    def test_bare_push_reads_the_current_branch(self):
        for command in ("git push", "git push origin", "git push origin HEAD", "git push origin @"):
            with self.subTest(command=command):
                self.assertIsNotNone(guard_git.check_command(command, self.on_master))
                self.assertIsNotNone(guard_git.check_command(command, self.on_main))
                self.assertIsNone(guard_git.check_command(command, self.on_feature))

    def test_cd_and_dash_c_change_the_checkout(self):
        for command in (
            "cd {} && git push".format(self.on_master),
            "git -C {} push".format(self.on_master),
            "cd ../on-master && git push",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(guard_git.check_command(command, self.on_feature))

    def test_pickup_probe_survives_on_a_base_branch(self):
        command = "git push --dry-run origin HEAD"
        self.assertIsNone(guard_git.check_command(command, self.on_master))

    def test_what_may_come_before_a_push(self):
        """#236: the guard reads the repository before the call runs, so only commands that cannot
        change where a push goes may precede it. Everything else is refused, never interpreted."""
        here = os.path.realpath(self.on_feature)
        for before in ("git add -A", "git commit -m x", "git status --short", "FOO=1", "export FOO=1", "cd .", "cd " + here, "cd .git"):
            with self.subTest(before=before):
                self.assertIsNone(guard_git.check_command(before + " && git push origin feature", self.on_feature))
        for before in ("git checkout master", "git switch develop", "git config push.default matching", "git branch -u origin/master",
                       "git fetch", "git fetch --set-upstream origin master", "git pull", "git merge topic", "git remote set-url origin elsewhere",
                       "git symbolic-ref HEAD refs/heads/master", "git checkout -b topic", "git switch -c topic", "git tag v1",
                       "git --no-optional-locks status", "git -C . commit -m x", "git push origin wave-1",
                       "pushd ../on-master", "cd ../on-master", "cd -- .", "cd -P .", "cd -", "cd", "cd ~", "cd $HOME", "cd on-*",
                       "cd /nonexistent-dir", "cd ./missing/..", "cd . .", "export -n FOO", "# a note", "echo pushing", "make release", "./script.sh",
                       "bash -c 'git status'", "eval git status", "x=${x:- #}", "true"):
            with self.subTest(before=before):
                for joiner in (" && ", "; ", "\n"):
                    self.assertRefused("after another command", before + joiner + "git push origin feature", self.on_feature)
        # A dry run and whatever follows the push are not limited.
        self.assertIsNone(guard_git.check_command("make release && git push --dry-run origin master", self.on_feature))
        self.assertIsNone(guard_git.check_command("git push origin feature && git checkout master", self.on_feature))
        # What is Brandon's is still named first.
        self.assertEqual(guard_git.check_command("make release && git push --force origin feature", self.on_feature), "a force-push")

    def test_a_cd_the_guard_would_have_to_interpret_is_not_followed(self):
        link = os.path.join(self.tmp.name, "link-to-feature")
        os.symlink(self.on_feature, link)
        for command in ("cd {} && git push origin HEAD".format(link), "cd ../link-to-feature && git push origin HEAD",
                        "cd ../on-feature/missing/..; git push origin HEAD", "cd ../on-feature/missing/.. || git push origin HEAD"):
            with self.subTest(command=command):
                self.assertIsNotNone(guard_git.check_command(command, self.on_master))
        with mock.patch.dict(os.environ, {"CDPATH": self.tmp.name}):
            self.assertRefused("after another command", "cd on-master && git push origin feature", self.on_feature)
        self.assertRefused("after another command", "CDPATH=/x; cd . && git push origin feature", self.on_feature)
        self.assertRefused("after another command", "export CDPATH=/x; cd . && git push origin feature", self.on_feature)

    def test_a_shape_the_agent_can_fix_says_what_to_do_next(self):
        """A refusal of a call's shape names the next step and never says to hand it back."""
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard_git.py")
        for command, reason, step in SHAPE_REFUSALS:
            with self.subTest(command=command):
                payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.on_feature}
                out = subprocess.run(["/usr/bin/python3", "-I", script], input=json.dumps(payload), capture_output=True, text=True, check=True).stdout
                text = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
                self.assertIn(reason, text)
                self.assertIn(step, text)
                self.assertNotIn("hand it back", text)

    def test_a_negated_dry_run_is_read_as_a_real_push(self):
        for command in ("git push --dry-run --no-dry-run origin master", "git push -n --no-dry origin master",
                        "git push -n --no-dry-run --force origin feature", "git push --no-dry-run -n origin master"):
            with self.subTest(command=command):
                self.assertIsNotNone(guard_git.check_command(command, self.on_feature))
        # With both flags the push is refused whatever it names: which one git obeys is not worked out (#298).
        self.assertRefused("both a dry-run flag", "git push -n --no-dry-run origin feature", self.on_feature)
        for command in ("git push -n origin master", "git push --dry-run -o --no-dry-run origin master", "git push --no-dry-run origin feature",
                        "git status & git push --dry-run origin master", "git status && git commit -m 'fix: this & that'",
                        # A quoted & is data, not the operator: these stay ordinary calls.
                        "git add -- '&' && git commit -m 'fix: track a literal symbol filename'", "printf '%s\n' '&' && git commit --allow-empty -m 'fix: ordinary'",
                        "git commit --message='this & that'", "git add -- '&' && git commit -m 'fix: x' && git push origin feature",
                        "git add -- '&' && git commit --message='fix: track & file'", 'git add -- "a & b" \\& && git commit -m "fix: R&D \\" & more"'):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.on_feature))
        # #306: a & in a later shell's quoted body is read when that body is reached. A commit
        # before it has finished first, and passes, as the README says; one after it is refused.
        for command in ("git commit -m fix; bash -c 'true & wait'", "git commit -m fix && eval 'true & wait'"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.on_feature))
        for command in ("bash -c 'true & wait'; git commit -m fix", "git commit -m fix; bash -c 'true & wait'; git commit -m again"):
            with self.subTest(command=command):
                self.assertRefused("in the background (&)", command, self.on_feature)

    def test_a_push_git_sends_elsewhere_than_the_command_says_names_the_next_step(self):
        """#298, shapes 4 and 5: the destination under push.default=upstream, and the remote of a
        bare push, are git's to choose from configuration; the refusal says what to name."""
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard_git.py")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        def said(command, repo):
            payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": repo}
            out = subprocess.run(["/usr/bin/python3", "-I", script], input=json.dumps(payload), capture_output=True, text=True, check=True).stdout
            return json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"] if out else None

        upstream = make_repo(tmp.name, "upstream", "feature")
        git(upstream, "config", "push.default", "upstream")
        for command in ("git push origin feature", "git push origin wave-1 feature:feature", "git push -u origin refs/heads/feature"):
            with self.subTest(command=command):
                text = said(command, upstream)
                self.assertIn("without its destination under push.default=upstream", text)
                self.assertIn("where git may take it from branch.<name>.merge", text)  # #306: only where one is set
                self.assertIn("Name the destination: git push <remote> <src>:<dst>.", text)
                self.assertNotIn("hand it back", text)
        git(upstream, "config", "push.default", "tracking")  # the same mode by its older name
        self.assertRefused("without its destination", "git push origin feature", upstream)
        for command in ("git push origin feature:feature", "git push origin HEAD", "git push origin HEAD:develop", "git push --dry-run origin feature"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, upstream))
        git(upstream, "config", "push.default", "simple")
        self.assertIsNone(guard_git.check_command("git push origin feature", upstream))

        elsewhere = make_repo(tmp.name, "elsewhere", "feature")
        git(elsewhere, "config", "push.default", "current")
        git(elsewhere, "config", "branch.feature.remote", "other")
        for command in ("git push", "git push -v", "git push --follow-tags"):
            with self.subTest(command=command):
                text = said(command, elsewhere)
                self.assertIn("goes to other, a remote the author scan does not read", text)
                self.assertIn("git push <remote> <branch>", text)
                self.assertNotIn("hand it back", text)
        # #306: a tags-only push is told to name the remote and keep --tags, not to push a branch.
        text = said("git push --tags", elsewhere)
        self.assertIn("a push of --tags that names no remote and goes to other", text)
        self.assertIn("Name the remote on the command: git push <remote> --tags.", text)
        self.assertNotIn("<branch>", text)
        self.assertIsNone(guard_git.check_command("git push other --tags", elsewhere))  # the advice, followed, passes
        self.assertIsNone(guard_git.check_command("git push other feature", elsewhere))  # the remote named: the scan reads it
        self.assertIsNone(guard_git.check_command("git push --dry-run", elsewhere))
        git(elsewhere, "update-ref", "refs/remotes/other/feature", "HEAD")
        git(elsewhere, "config", "remote.other.url", "/nonexistent-remote")
        git(elsewhere, "config", "remote.other.fetch", "+refs/heads/*:refs/remotes/other/*")
        self.assertIsNone(guard_git.check_command("git push", elsewhere))  # @{push} names other: the scan read it
        git(elsewhere, "config", "branch.feature.pushRemote", "third")  # read by the released scan itself
        self.assertIsNone(guard_git.check_command("git push", elsewhere))

    def test_git_global_options_are_read_or_refused(self):
        for command in ("git --attr-source HEAD push origin master", "git --attr-source=HEAD push origin master", "git --shallow-file x push --force origin feature",
                        "git --no-pager -P --no-optional-locks push origin master", "git --exec-path=/x push origin master",
                        "git --attr-source HEAD commit --no-verify -m x"):
            with self.subTest(command=command):
                self.assertRegex(guard_git.check_command(command, self.on_feature) or "", "release branch|force-push|commit-msg hook")
        for command in ("git --no-such-option push origin feature", "git --super-prefix x push origin feature", "git --no-such-option status"):
            with self.subTest(command=command):
                self.assertIn("does not know", guard_git.check_command(command, self.on_feature) or "")
        for command in ("git --no-pager log", "git -p --no-replace-objects status", "git --version", "git --attr-source HEAD push origin feature",
                        "git --version --build-options", "git -v --build-options", "git --help --all", "git -h -a"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.on_feature))

    def test_a_push_of_many_branches_is_refused_before_it_is_read(self):
        many = "git push origin " + " ".join("wave-1" for _ in range(21))
        self.assertIn("more than 20 branches", guard_git.check_command(many, self.on_feature) or "")
        self.assertIsNone(guard_git.check_command("git push origin " + " ".join("wave-1" for _ in range(20)), self.on_feature))
        self.assertIsNone(guard_git.check_command("git push origin " + " ".join("wave-1:wave-1" for _ in range(40)), self.on_feature))

    def test_an_alias_is_read_through_its_expansion(self):
        """Brandon's own config has `alias.ci = commit -v`: `git ci --no-verify` must not skip the hook."""
        repo = make_repo(self.tmp.name, "aliased", "feature")
        for name, body in (("ci", "commit -v"), ("p", "push"), ("pf", "!git push --force origin feature"), ("loop", "loop"),
                           ("mg", "merge --no-verify"), ("st", "status"), ("odd", "push 'origin"), ("lg", "!git log --oneline"),
                           ("gc", "push --force origin feature"), ("one", "two"), ("two", "three"), ("three", "log --oneline")):
            git(repo, "config", "alias." + name, body)
        for command, reason in (
            ("git ci --no-verify -m x", "skips the commit-msg hook"),
            ("git p origin master", "release branch"),
            ("git P origin master", "release branch"),
            ("git p --force origin feature", "force-push"),
            ("git mg topic", "skips the commit-msg hook"),
            ("git loop", "cannot follow"),
            ("git odd", "cannot follow"),
            ("git pf", "shell alias (pf)"),
            ("git lg", "shell alias (lg)"),
            ("git -c core.hooksPath=/nonexistent pf", "shell alias (pf)"),
            ("git -c alias.x=push x origin master", "configuration setting"),
        ):
            with self.subTest(command=command):
                self.assertIn(reason, guard_git.check_command(command, repo) or "")
        # After a command the guard does not read, the alias may no longer be what it was.
        self.assertRefused("alias or unknown git command (st)", "git st\ngit st", repo)
        # `gc` is git's own command, so the alias of that name is never used.
        for command in ("git ci -m x", "git st", "git p origin feature", "git nosuchcommand", "git log", "git gc", "git one -1",
                        "git status && git st"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, repo))

    def test_a_batch_of_git_reads_costs_one_alias_read(self):
        """A thousand reads of a subcommand outside the guard's list must not cost a thousand
        lookups: the hook has ten seconds."""
        calls = []
        real = guard_git.git_lines

        def counting(*args, **kwargs):
            calls.append(args)
            return real(*args, **kwargs)

        with mock.patch.object(guard_git, "git_lines", counting):
            batch = "\n".join("git check-ref-format --branch feature/sample-{:04d}".format(n) for n in range(1000))
            self.assertIsNone(guard_git.check_command(batch, self.on_feature))
        self.assertLessEqual(len(calls), 2)  # the aliases, and this git's own commands

    def test_a_push_by_another_name_is_read_or_refused(self):
        for command, reason in (
            ("/usr/libexec/git-core/git-push origin master", "release branch"),
            ("git-push --force origin feature", "force-push"),
            ("/usr/libexec/git-core/git-commit --no-verify -m x", "skips the commit-msg hook"),
            ("git send-pack origin HEAD:refs/heads/feature", "plumbing (send-pack)"),
            ("git-send-pack origin HEAD:refs/heads/feature", "plumbing (send-pack)"),
            ("git http-push https://example.invalid/r.git feature", "plumbing (http-push)"),
        ):
            with self.subTest(command=command):
                self.assertIn(reason, guard_git.check_command(command, self.on_feature) or "")
        for command in ("git-push origin feature", "git-lfs status", "git-credential-osxkeychain get"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.on_feature))

    def test_the_review_of_the_narrowed_rules(self):
        for command, reason in (
            ("# note \\\ngit push origin feature", "continues onto the next"),
            ('git commit -m "fix #12" \\\n  --no-verify', "continues onto the next"),
            ("CDPATH=/tmp cd . && git push origin feature", "after another command"),
            ("git status > out.txt; git push origin feature", "after another command"),
            ("git add -A 2> err.txt && git push origin feature", "after another command"),
            ("X=1 > out.txt; git push origin feature", "after another command"),
            ("echo hi; git nosuchalias", "alias or unknown git command (nosuchalias)"),
            ("git config alias.zz push; git zz origin feature", "alias or unknown git command (zz)"),
            ("git commit --dry-run --no-dry-run --no-verify -m x", "skips the commit-msg hook"),
        ):
            with self.subTest(command=command):
                self.assertRefused(reason, command, self.on_feature)
        for command in ("echo hi \\\n  there", "git log \\\n  --oneline", "git status 2>&1 && git push origin feature", "echo hi; git log; git diff",
                        "git commit --dry-run -m x", "git nosuchalias", "git status && git nosuchalias"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.on_feature))

    def test_a_redirect_that_writes_nothing_passes(self):
        for command in ("git push origin feature 2>&1 | tee out.txt", "git push origin feature < /dev/null", "git push origin feature 2>&1",
                        "git commit -F - <<'EOF'\nfix: x\nEOF", "git status < /dev/null && git push origin feature", "git log > out.txt", "git status > out.txt"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.on_feature))

    def test_the_preflight_findings(self):
        here, other = os.path.realpath(self.on_feature), os.path.realpath(self.on_master)
        for command, reason in (
            ("(cd {}); git push origin HEAD".format(here), "after another command"),
            ("(cd {})\ngit push origin HEAD".format(here), "after another command"),
            ("X=$(pwd); git push origin feature", "after another command"),
            ("git push origin feature &> out.txt", "with &>"),
            ("git commit -m x &>> out.txt", "with &>"),
        ):
            with self.subTest(command=command):
                self.assertIn(reason, guard_git.check_command(command, self.on_master if "cd" in command else self.on_feature) or "")
        for command in ("git push origin feature && (echo done)", "(git log)", "echo a &> out.txt", "git push origin feature >&2 2>&1"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.on_feature))
        self.assertIsNotNone(guard_git.check_command("cd {} && git push origin HEAD".format(other), self.on_feature))

    def test_the_stand_in_findings(self):
        for command, reason in (
            ("git add `git checkout master` && git push origin feature", "after another command"),
            ("git status `true`; git push origin feature", "after another command"),
            ("echo 'unclosed; git status && git push origin feature", "unbalanced quotes"),
        ):
            with self.subTest(command=command):
                self.assertRefused(reason, command, self.on_feature)
        for command in ("echo `date`", "git log `git rev-parse HEAD`", "echo it's fine", "git push origin feature && echo `date`"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.on_feature))

    def test_the_pr_round_findings(self):
        bare = make_repo(self.tmp.name, "no-origin", "feature")
        git(bare, "remote", "add", "backup", os.path.join(self.tmp.name, "backup.git"))
        self.assertRefused("no origin", "git push", bare)
        for name in ("Origin", "origin.backup"):  # other remotes, whatever their names resemble
            other = make_repo(self.tmp.name, "no-origin-" + name, "feature")
            git(other, "remote", "add", name, os.path.join(self.tmp.name, "backup.git"))
            with self.subTest(remote=name):
                self.assertRefused("no origin", "git push", other)
        git(bare, "config", "alias.zp", '"pu\\sh" origin master')
        git(bare, "config", "alias.p", "push")
        self.assertRefused("cannot follow (zp)", "git zp", bare)
        with mock.patch.object(guard_git, "git_lines", return_value=None):  # every read fails
            self.assertRefused("could not be read", "git p origin master", bare)
        for command, reason in (
            ("bash -c 'git commit -m x' > out.txt", "output redirected to a file"),
            ("eval git push origin feature > out.txt", "output redirected to a file"),
            ("GIT_DIR=/tmp/elsewhere/.git; git push origin feature", "configuration setting"),
            ("GIT_WORK_TREE=/tmp/elsewhere\ngit commit -m x", "configuration setting"),
            ("cd . | cat; git push origin feature", "after another command"),
            ("git status | cat; git push origin feature", "after another command"),
        ):
            with self.subTest(command=command):
                self.assertIn(reason, guard_git.check_command(command, self.on_feature) or "")
        for command in ("git push origin feature 2>&1 | tail -3", "NOTE=1; git push origin feature", "bash -c 'git log' > out.txt",
                        "bash -c 'git status' > out.txt; git commit -m x", "git log | head -3", "true || git push origin feature --dry-run"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.on_feature))

    def test_hook_output_is_a_deny(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard_git.py")

        def run(command):
            payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.on_feature}
            return subprocess.run(
                ["/usr/bin/python3", "-I", script],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                check=True,
            ).stdout

        # `--help` is denied with no lookup, so no real gh call decides this test.
        decision = json.loads(run("gh pr merge --help"))["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertEqual(run("git status"), "")


SHA = "0123456789abcdef0123456789abcdef01234567"
EXACT = "gh pr merge 7 --repo o/r --merge --match-head-commit {} --author-email {}".format(
    SHA, guard_git.AUTHOR_EMAIL
)


class RouteFormTest(unittest.TestCase):
    """Into develop only the delegated route's one form passes; it is a form check, not eligibility
    (review-findings.md, Base merges). Releases and unknown bases stay refused in every form."""

    PASSES = (
        EXACT,
        "gh pr merge 7 -R o/r -m --match-head-commit {} -A {}".format(SHA, guard_git.AUTHOR_EMAIL),
        "gh pr merge --repo=o/r --merge --match-head-commit={} --author-email={} 7".format(SHA, guard_git.AUTHOR_EMAIL),
        "gh -R o/r pr merge 7 --merge --match-head-commit {} --author-email {}".format(SHA, guard_git.AUTHOR_EMAIL),
        "gh pr merge 7 -mR o/r --match-head-commit {} -A {}".format(SHA, guard_git.AUTHOR_EMAIL),
        "gh pr merge --repo o/r --merge --match-head-commit {} --author-email {} -- 7".format(SHA, guard_git.AUTHOR_EMAIL),
        "  " + EXACT + "  ",
    )

    REFUSED = (
        # A flag missing.
        "gh pr merge 7 --repo o/r --match-head-commit {} --author-email {}".format(SHA, guard_git.AUTHOR_EMAIL),
        "gh pr merge 7 --repo o/r --merge --author-email {}".format(guard_git.AUTHOR_EMAIL),
        "gh pr merge 7 --repo o/r --merge --match-head-commit {}".format(SHA),
        "gh pr merge 7 --merge --match-head-commit {} --author-email {}".format(SHA, guard_git.AUTHOR_EMAIL),
        "GH_REPO=o/r gh pr merge 7 --merge --match-head-commit {} --author-email {}".format(SHA, guard_git.AUTHOR_EMAIL),
        # Duplicated or conflicting values: gh keeps the last, the guard reads none.
        EXACT + " -m",
        EXACT + " --match-head-commit {}".format(SHA),
        EXACT + " --match-head-commit " + "f" * 40,
        EXACT + " -A {}".format(guard_git.AUTHOR_EMAIL),
        EXACT + " --author-email other@example.com",
        EXACT + " -R o/r",
        EXACT + " --repo x/y",
        EXACT.replace("--merge", "--merge=false"),
        EXACT.replace("--merge", "--merge=true"),
        EXACT.replace("--merge", "--merge="),
        EXACT.replace("--merge", "-m=false"),
        # Another method, a bypass, a later merge, a branch deletion or a custom message.
        EXACT + " --squash",
        EXACT + " -s",
        EXACT + " --rebase",
        EXACT + " -r",
        EXACT + " --admin",
        EXACT + " --auto",
        EXACT + " --disable-auto",
        EXACT + " --delete-branch",
        EXACT + " -d",
        EXACT.replace("--merge", "-ms"),
        EXACT.replace("--merge", "-md"),
        EXACT + " --body 'Co-authored-by: x <x@example.com>'",
        EXACT + " -b x",
        EXACT + " --body-file msg.txt",
        EXACT + " -F msg.txt",
        EXACT + " --subject x",
        EXACT + " -t x",
        # A head that is not a full lowercase SHA, another identity, a repository or PR not named plainly.
        EXACT.replace(SHA, SHA[:12]),
        EXACT.replace(SHA, SHA.upper()),
        EXACT.replace(SHA, SHA + "8"),
        EXACT.replace(SHA, "g" * 40),
        EXACT.replace(guard_git.AUTHOR_EMAIL, "Brandon@brandonperfetti.com"),
        EXACT.replace(guard_git.AUTHOR_EMAIL, "other@example.com"),
        EXACT.replace("--repo o/r", "--repo o"),
        EXACT.replace("--repo o/r", "--repo https://github.com/o/r"),
        EXACT.replace("merge 7", "merge"),
        EXACT.replace("merge 7", "merge '#7'"),
        EXACT.replace("merge 7", "merge https://github.com/o/r/pull/7"),
        EXACT.replace("merge 7", "merge feature-branch"),
        EXACT.replace("merge 7", "merge 7 8"),
        EXACT.replace("merge 7", "merge 07"),
        EXACT.replace("merge 7", "merge \u0667"),
        # Not plain: a prefix, wrapper, path, quote, redirect or grouping changes what the guard reads.
        "GH_TOKEN=x " + EXACT,
        "env GH_PROMPT_DISABLED=1 " + EXACT,
        "env -u GH_REPO " + EXACT,
        "sudo -u root " + EXACT,
        "/usr/local/bin/" + EXACT,
        EXACT.replace("o/r", "'o/r'"),
        EXACT + " 2>&1",
        EXACT + " >out.txt 2>&1",
        "{ " + EXACT + "; }",
        "(" + EXACT + ")",
        # Flags hidden behind a redirect still reach gh (focused review H1).
        EXACT + " 2>&1 --merge=false --squash",
        EXACT + " 2>&1 --admin",
        EXACT + " 2>&1 --auto",
        EXACT + " 2>&1 --author-email other@example.com",
        EXACT + " 2>&1 --match-head-commit " + "f" * 40,
        EXACT + " 2>&1 -R x/y",
        EXACT + " 1>&2 --merge=false --rebase",
        EXACT + " 2>&1 --help",
        # A substitution or heredoc runs in the same call and can retarget the PR (focused review H2).
        'X="$(gh pr edit 7 --repo o/r --base master)" ' + EXACT,
        EXACT + ' >"$(gh pr edit 7 --repo o/r --base master; printf /dev/null)"',
        "gh pr merge 7 <<EOF\n$(gh pr edit 7 --base master)\nEOF",
        EXACT + " `true`",
        # Not a command on its own: something beside it could retarget the PR after the base read.
        "gh pr edit 7 --base master && " + EXACT,
        "gh pr edit 7 --base master; " + EXACT,
        EXACT + "; echo done",
        EXACT + " | cat",
        "echo $(" + EXACT + ")",
        "eval " + EXACT,
        "bash -c '" + EXACT + "'",
        "zsh -lc '" + EXACT + "'",
        "echo 7 | xargs " + EXACT.replace(" 7 ", " "),
        "(" + EXACT + ") && gh pr edit 7 --base master",
        EXACT + " &",
        "nohup " + EXACT + " &",
        EXACT + " & gh pr edit 7 --base master",
        EXACT + "\ngh pr edit 7 --base master",
        # The API stays refused into develop, whatever head precondition it carries.
        "gh api -X PUT repos/o/r/pulls/7/merge -f sha={} -f merge_method=merge".format(SHA),
        "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\", expectedHeadOid: \"%s\"}) { clientMutationId } }'" % SHA,
        # The live probe stays a refusal.
        "gh pr merge --help",
        EXACT + " --help",
        EXACT + " -h",
    )

    def check(self, command, base):
        with mock.patch.object(guard_git, "gh_read", return_value=base) as read:
            return guard_git.check_command(command, "/tmp"), read

    def test_the_exact_form_into_develop_passes(self):
        for command in self.PASSES:
            with self.subTest(command=command):
                self.assertIsNone(self.check(command, "develop")[0])

    def test_every_other_form_into_develop_is_refused(self):
        for command in self.REFUSED:
            with self.subTest(command=command):
                self.assertIsNotNone(self.check(command, "develop")[0])

    def test_the_exact_form_into_a_release_or_unknown_base_is_refused(self):
        for base in ("main", "master", None):
            for command in self.PASSES:
                with self.subTest(base=base, command=command):
                    reason, _ = self.check(command, base)
                    self.assertIsNotNone(reason)
                    self.assertIn(base or "could not be read", reason)

    def test_the_lookup_reads_the_named_pr_and_repository(self):
        _, read = self.check(EXACT, "develop")
        self.assertEqual(
            read.call_args[0][0],
            ["pr", "view", "7", "--repo", "o/r", "--json", "baseRefName", "--jq", ".baseRefName"],
        )

    def test_a_refusal_names_the_form(self):
        payload = json.dumps({"tool_input": {"command": EXACT + " --squash"}, "cwd": "/tmp"})
        with mock.patch.object(guard_git, "gh_read", return_value="develop"), mock.patch(
            "sys.stdin", __import__("io").StringIO(payload)
        ), mock.patch("builtins.print") as printed:
            guard_git.main()
        decision = json.loads(printed.call_args[0][0])["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn("--match-head-commit <40-hex head>", decision["permissionDecisionReason"])


class AnyBaseMergeTest(unittest.TestCase):
    """Shapes the guard cannot read are refused whatever base the lookup returns (focused review
    H2-H4, 2026-11-12): a base read before a same-call retarget, the wrong repository, a wrapper."""

    REFUSED = (
        "gh pr merge 7 --repo o/r -R x/y --squash",
        "gh pr merge 7 -R x/y --repo o/r",
        "gh pr merge 7 --repo o/r --repo x/y",
        'X="$(gh pr edit 7 --base master)" gh pr merge 7 --squash',
        'gh pr merge 7 --squash >"$(gh pr edit 7 --base master; printf /dev/null)"',
        "env -u GH_REPO gh pr merge 7 --squash",
        "env -i gh pr merge 7 --squash",
        "sudo -u root gh pr merge 7 --squash",
        "env -S 'gh pr merge 7 --squash'",
        "env '-Sgh pr merge 7 --repo o/r --squash'",
        "env '-S/usr/bin/gh pr merge 7 --squash'",
        "env --split-string='gh pr merge 7 --squash'",
        "sudo -u root git push --force origin feature",
        # Focused re-review at 01f5204, R1-R6: whatever is beside a merge can retarget it, hide its
        # repository or hide the merge itself, so a merge is read only as one simple gh command.
        "X=`gh pr edit 7 --repo o/r --base master` gh pr merge 7 --repo o/r --squash",
        "gh pr edit 7 --repo o/r --base master && gh pr merge 7 --repo o/r --squash",
        "gh pr edit 7 --repo o/r --base develop; gh pr merge 7 --repo o/r --admin --squash",
        "gh api -X PATCH repos/o/r/pulls/7 -f base=master && gh pr merge 7 --repo o/r",
        "gh pr merge 7 --body '>note' --repo x/y --squash 2>&1 -R x/y",
        "env -S'gh pr merge 7 --repo o/r --squash'",
        "bash -ce 'gh pr merge 7 --repo o/r --squash'",
        "bash -cE 'gh pr merge 7 --repo o/r --squash'",
        "gh pr \\\nmerge 7 --repo o/r --squash",
        "gh pr mer\\\nge 7 --repo o/r --squash",
        "g\\\nh pr merge 7 --repo o/r --squash",
        "gh pr 'mer'ge 7 --body x\n--squash",
        "env GH_TOKEN=x gh pr merge 7 --squash",
        "command gh pr merge 7 --squash",
        'gh pr merge 7 --body "$(cat notes)"',
        "gh pr merge 7 --squash | cat",
        "git log --oneline && gh pr merge 7",
        "git -c alias.x='!gh pr merge 7' x",
        "gh pr merge --squash -- --comments=false",
        "gh pr merge --squash -- '--comments=false'",
        "gh pr merge --squash -- -h",
        "bash -ce 'git push --force origin feature'",
        "git push \\\n--force origin feature",
    )
    PASSES = (
        "gh pr merge 7 --squash",
        "gh pr merge 7 -R o/r --squash 2>&1",
        "GH_TOKEN=x gh pr merge 7 --squash",
        "/usr/local/bin/gh pr merge 7 --squash",
        "gh pr merge 7 --squash --body 'a >note, ; & | text'",
        "gh pr view 7 --json mergeable",
        "git log --grep='gh pr merge'",
        'git commit -m "docs: name the gh pr merge form"',
    )

    def test_a_repository_after_a_redirect_is_the_one_read(self):
        # gh takes the last repository in argv; words after `2>&1` are still its argv (Spec review).
        bases = {"o/r": "feature", "x/y": "master"}

        def read(args, directory, env):
            return bases.get(args[args.index("--repo") + 1]) if "--repo" in args else None

        for command in (
            "gh pr merge 7 --repo o/r --squash 2>&1 -R x/y",
            "gh pr merge 7 --repo o/r --squash 1>&2 --repo x/y",
            "gh pr merge 7 --squash 2>&1 -R x/y",
        ):
            with self.subTest(command=command):
                with mock.patch.object(guard_git, "gh_read", side_effect=read):
                    self.assertIsNotNone(guard_git.check_command(command, "/tmp"))

    def test_a_quoted_value_that_looks_like_a_redirect_keeps_the_repository_after_it(self):
        bases = {"o/r": "feature", "x/y": "master"}

        def read(args, directory, env):
            return bases.get(args[args.index("--repo") + 1], "feature") if "--repo" in args else "feature"

        for command in ("gh pr merge 7 --body '>note' --repo x/y --squash", "gh pr merge 7 --subject '<note' -R x/y --merge"):
            with self.subTest(command=command):
                with mock.patch.object(guard_git, "gh_read", side_effect=read):
                    self.assertIn("master", guard_git.check_command(command, "/tmp"))

    def test_a_unicode_space_stays_part_of_the_selector(self):
        # bash keeps U+00A0 in the word; gh then reads branch `7\u00a0`, not PR 7 (focused review at 12315c1).
        def read(args, directory, env):
            return "feature" if args[:3] == ["pr", "view", "7"] else "master"

        for suffix in ("\u00a0", "\u2003", "\u0085", "\r"):
            for command in ("gh pr merge --squash 7" + suffix, EXACT + suffix):
                with self.subTest(command=command):
                    with mock.patch.object(guard_git, "gh_read", side_effect=read):
                        self.assertIsNotNone(guard_git.check_command(command, "/tmp"))

    def test_an_attached_empty_value_takes_no_next_word(self):
        # pflag reads `-b=` as the body `=`, so `7` or `--repo x/y` after it stays gh's (focused review at c033b4f).
        def read(args, directory, env):
            return "master" if args[2] in ("7", "https://github.com/x/y/pull/7") else "feature"

        for command in ("gh pr merge -b= 7 --squash", "gh pr merge '-b=' 7 --squash", "gh pr merge -t= 7 --squash",
                        "gh pr merge -b= --repo x/y 7 --squash", "gh pr merge -b= https://github.com/x/y/pull/7 --squash"):
            with self.subTest(command=command):
                with mock.patch.object(guard_git, "gh_read", side_effect=read):
                    self.assertIn("master", guard_git.check_command(command, "/tmp"))

    def test_an_equals_inside_a_short_cluster_is_read_as_pflag_reads_it(self):
        # `-d=f` sets the Boolean -d and `-iX=PUT` sets -X (focused review at de35d47, G3 and G4).
        def read(args, directory, env):
            return "master" if args[:5] == ["pr", "view", "7", "--repo", "x/y"] or args[:2] == ["api", "repos/x/y/pulls/7"] else "feature"

        for command in ("gh pr merge -d=f 7 --squash --repo x/y", "gh pr merge -d=F --repo x/y 7 --squash",
                        "gh api -iX=PUT repos/x/y/pulls/7/merge", "gh pr merge -sR=x/y 7"):
            with self.subTest(command=command):
                with mock.patch.object(guard_git, "gh_read", side_effect=read):
                    self.assertIn("master", guard_git.check_command(command, "/tmp"))

    def test_the_last_method_in_argv_is_the_one_read(self):
        # gh keeps the last of -X and --method (focused review at 688a37e, G5): a final GET reads.
        for command in ("gh api -X PUT --method GET repos/x/y/pulls/7/merge", "gh api --method PUT -X GET repos/x/y/pulls/7/merge",
                        "gh api -XPUT -XGET repos/x/y/pulls/7/merge", "gh api -iX=PUT --method=GET repos/x/y/pulls/7/merge"):
            with self.subTest(command=command):
                with mock.patch.object(guard_git, "gh_read", return_value="master") as read:
                    self.assertIsNone(guard_git.check_command(command, "/tmp"))
                read.assert_not_called()
        for command in ("gh api --method GET -X PUT repos/x/y/pulls/7/merge", "gh api -XGET --method=PUT repos/x/y/pulls/7/merge"):
            with self.subTest(command=command):
                with mock.patch.object(guard_git, "gh_read", return_value="master"):
                    self.assertIn("master", guard_git.check_command(command, "/tmp"))

    def test_an_attached_empty_value_keeps_the_repository_after_it(self):
        with mock.patch.object(guard_git, "gh_read", return_value="feature") as read:
            guard_git.check_command("gh pr merge -b= --repo x/y 7 --squash", "/tmp")
        self.assertEqual(read.call_args[0][0][:5], ["pr", "view", "7", "--repo", "x/y"])

    def test_a_quoted_final_redirect_is_the_selector_read(self):
        # A quoted `2>&1` is a branch selector gh reads, not a redirect (Spec review at 12315c1).
        def read(args, directory, env):
            return "master" if args[:3] == ["pr", "view", "2>&1"] else "feature"

        for command in ("gh pr merge --squash '2>&1'", 'gh pr merge --squash "2>&1"', "gh pr merge --squash 2'>&'1", "gh pr merge --squash '2>&1' 2>&1"):
            with self.subTest(command=command):
                with mock.patch.object(guard_git, "gh_read", side_effect=read):
                    self.assertIn("master", guard_git.check_command(command, "/tmp"))

    def test_unreadable_shapes_are_refused_into_a_feature_base(self):
        for command in self.REFUSED:
            with self.subTest(command=command):
                with mock.patch.object(guard_git, "gh_read", return_value="feature"):
                    self.assertIsNotNone(guard_git.check_command(command, "/tmp"))

    def test_readable_merges_into_a_feature_base_pass(self):
        for command in self.PASSES:
            with self.subTest(command=command):
                with mock.patch.object(guard_git, "gh_read", return_value="feature"):
                    self.assertIsNone(guard_git.check_command(command, "/tmp"))

    def test_a_short_repository_value_drops_pflags_equals(self):
        with mock.patch.object(guard_git, "gh_read", return_value="feature") as read:
            guard_git.check_command("gh pr merge 7 -R=o/r", "/tmp")
        self.assertEqual(read.call_args[0][0][:4], ["pr", "view", "7", "--repo"])
        self.assertEqual(read.call_args[0][0][4], "o/r")


class MergeBaseTest(unittest.TestCase):
    """Merges into develop, main or master stay with Brandon outside the route's one form; others
    pass (2026-10-30; the develop form, 2026-11-12)."""

    MERGES = (
        "gh pr merge 12",
        "gh pr merge --squash",
        "gh -R owner/repo pr merge 1",
        "gh api -X PUT repos/o/r/pulls/1/merge",
        "gh api -X put repos/o/r/pulls/1/merge",
    )

    def check(self, command, base):
        with mock.patch.object(guard_git, "gh_read", return_value=base) as read:
            return guard_git.check_command(command, "/tmp"), read

    def test_protected_or_unknown_base_is_blocked(self):
        for base in ("develop", "main", "master", None):
            for command in self.MERGES:
                with self.subTest(base=base, command=command):
                    reason, _ = self.check(command, base)
                    self.assertIsNotNone(reason)
                    self.assertIn(base or "could not be read", reason)

    def test_feature_base_passes(self):
        for base in ("feat/claude-code-hooks", "wave-2", "wave-2-lane-a", "develop-notes"):
            for command in self.MERGES:
                with self.subTest(base=base, command=command):
                    self.assertIsNone(self.check(command, base)[0])

    def test_the_lookup_reads_the_pr_the_merge_names(self):
        jq = ["--json", "baseRefName", "--jq", ".baseRefName"]
        for command, args in (
            ("gh pr merge 7 --squash", ["pr", "view", "7"] + jq),
            ("gh pr merge", ["pr", "view"] + jq),
            ("gh -R owner/repo pr merge 7", ["pr", "view", "7", "--repo", "owner/repo"] + jq),
            ("gh pr merge --repo=o/r 7", ["pr", "view", "7", "--repo", "o/r"] + jq),
            ("gh pr merge --body 'merge 12' -t subj 7", ["pr", "view", "7"] + jq),
            ("gh pr merge -sb 42 7", ["pr", "view", "7"] + jq),
            ("gh pr merge -sb42 7", ["pr", "view", "7"] + jq),
            ("gh pr merge -dR o/r 7", ["pr", "view", "7", "--repo", "o/r"] + jq),
            ("gh pr merge -- 7", ["pr", "view", "7"] + jq),
            ("gh api -X PUT repos/o/r/pulls/3/merge", ["api", "repos/o/r/pulls/3", "--jq", ".base.ref"]),
            ("gh api -XPUT /repos/o/r/pulls/3/merge", ["api", "/repos/o/r/pulls/3", "--jq", ".base.ref"]),
            (
                "gh api -X PUT -f commit_title=repos/o/r/pulls/2/merge repos/o/r/pulls/1/merge",
                ["api", "repos/o/r/pulls/1", "--jq", ".base.ref"],
            ),
            (
                "gh api --hostname ghe.example.com --method=PUT repos/o/r/pulls/4/merge",
                ["api", "repos/o/r/pulls/4", "--hostname", "ghe.example.com", "--jq", ".base.ref"],
            ),
        ):
            with self.subTest(command=command):
                _, read = self.check(command, "feature")
                self.assertEqual(read.call_args[0][0], args)

    def test_env_prefix_reaches_the_lookup(self):
        for command, env in (
            ("GH_TOKEN=x gh pr merge 1", {"GH_TOKEN": "x"}),
            ("GH_REPO=o/r GH_HOST=h gh pr merge 3", {"GH_REPO": "o/r", "GH_HOST": "h"}),
        ):
            with self.subTest(command=command):
                _, read = self.check(command, "feature")
                self.assertEqual(read.call_args[0][2], env)

    def test_a_merge_beside_another_command_is_refused_without_a_lookup(self):
        for command in (
            "export GH_REPO=o/r && gh pr merge 3",
            "export GH_REPO=o/r; GH_HOST=h gh pr merge 3",
            "export GH_REPO=o/r; eval gh pr merge 3",
            "GH_REPO=o/r bash -c 'gh pr merge 3'",
        ):
            with self.subTest(command=command):
                reason, read = self.check(command, "feature")
                self.assertIsNotNone(reason)
                read.assert_not_called()

    def test_probe_and_unresolvable_merges_stay_blocked_without_a_lookup(self):
        for command in (
            "gh pr merge --help",
            "gh pr merge -h",
            "gh pr merge --auto --squash 7",
            "gh api graphql -f query='mutation { mergeBranch(input: {}) { clientMutationId } }'",
            "gh api graphql -f query='mutation { enqueuePullRequest(input: {}) { clientMutationId } }'",
            "gh api -X PUT -f x=repos/o/r/pulls/1/merge repos/o/r/pulls/1/merged",
            "gh api graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
            "gh api repos/o/r/merges -f base=feature -f head=other",
            "gh api -X PUT /pulls/1/merge",
        ):
            with self.subTest(command=command):
                reason, read = self.check(command, "feature")
                self.assertIsNotNone(reason)
                read.assert_not_called()

    def test_a_failed_read_is_none(self):
        self.assertIsNone(guard_git.gh_read(["definitely-not-a-gh-command"], "/tmp", {}))


class AuthorTest(unittest.TestCase):
    """RULE ZERO: commits and pushes carry Brandon's author email."""

    OTHER = "someone@example.com"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mine = make_repo(self.tmp.name, "mine", "feature")
        self.other = make_repo(self.tmp.name, "other", "feature", self.OTHER)
        remote = os.path.join(self.tmp.name, "remote.git")
        subprocess.run(["git", "init", "-q", "--bare", remote], check=True)
        git(self.mine, "remote", "add", "origin", remote)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_dangling_or_option_like_value_is_refused(self):
        for command in ("git commit -m > /dev/null -m --no-verify", 'git commit -m >"some log" -m --no-verify', 'git commit -m ">note" -n',
                        "git commit -F >msg -n", 'git commit -m "<subject" -n', 'git merge -m ">merge" --no-verify topic',
                        'git commit -m "> note" --no-verify', 'git merge -m "> merge" --no-verify topic', 'git commit -m "<subject" > log.txt',
                        ">log git commit -m '> note' --no-verify", 'git commit -m "2>1 is true"', "git commit -m"):
            with self.subTest(command=command):
                self.assertIn("option values cannot be read", guard_git.check_command(command, self.mine) or "")

    def test_commit_identity_is_the_hooks_to_read(self):
        # The commit-msg hook reads the author git resolves; the guard predicts nothing and so never
        # false-denies `--author=Brandon` or a repo-local identity it cannot see.
        for directory, command in (
            (self.other, 'git commit -m "fix: x"'),
            (self.mine, 'git commit --author="X <{}>" -m x'.format(self.OTHER)),
            (self.mine, "git commit --author=Brandon -m x"),
            (self.other, "git commit --dry-run"),
        ):
            with self.subTest(directory=os.path.basename(directory), command=command):
                self.assertIsNone(guard_git.check_command(command, directory))
        for command in ("git commit -n -- file",
                        "git commit -m fix > -m --no-verify", "git commit -m fix 2> -F -n",
                        'echo ">" & git commit -m fix -n', 'echo ok & >log git commit -m fix -n'):
            with self.subTest(command=command):
                self.assertIn("commit-msg hook", guard_git.check_command(command, self.mine) or "")
        for command in ("git commit -m -- -n --allow-empty", 'git commit --author -- -n -m x', "git commit --pathspec-from-file --dry-run -n -m x",
                        "git commit -m --no-verify", "git commit -m --author -m clean"):
            with self.subTest(command=command):
                self.assertTrue(guard_git.check_command(command, self.mine))  # refused or denied: never allowed
        self.assertIsNone(guard_git.check_command("git commit -m x -- -n", self.mine))  # after `--`, `-n` is a path

    def test_push_reads_every_unpushed_author_and_message(self):
        commit_as(self.mine, self.OTHER)  # an older foreign commit under a clean tip
        commit_as(self.mine, guard_git.AUTHOR_EMAIL)
        self.assertIn(self.OTHER, guard_git.check_command("git push origin feature", self.mine) or "")
        git(self.mine, "branch", "-q", "tag")  # a branch called tag is a source, not the `tag <name>` marker
        self.assertIn(self.OTHER, guard_git.check_command("git push origin tag:topic", self.mine) or "")
        self.assertIn(self.OTHER, guard_git.check_command("git push origin tag", self.mine) or "")
        git(self.mine, "tag", "tag")  # and a tag called tag, pushed with the marker, is scanned too
        self.assertIn(self.OTHER, guard_git.check_command("git push origin tag tag", self.mine) or "")
        git(self.mine, "config", "remote.origin.push", "feature:topic")
        self.assertIn("chosen by", guard_git.check_command("git push origin", self.mine) or "")
        self.assertIn("chosen by", guard_git.check_command("git push origin feature", self.mine) or "")
        self.assertIn(self.OTHER, guard_git.check_command("git push origin feature:feature", self.mine) or "")  # explicit: read as written
        git(self.mine, "config", "--unset", "remote.origin.push")
        git(self.mine, "config", "push.default", "matching")
        self.assertIn("chosen by", guard_git.check_command("git push origin", self.mine) or "")
        git(self.mine, "config", "push.default", "simple")

    def test_push_destination_and_remote_are_the_ones_git_would_use(self):
        commit_as(self.mine, self.OTHER)
        # Known only to another remote: still new to origin, so still scanned.
        other_remote = os.path.join(self.tmp.name, "fork.git")
        subprocess.run(["git", "init", "-q", "--bare", other_remote], check=True)
        git(self.mine, "remote", "add", "fork", other_remote)
        git(self.mine, "push", "-q", "fork", "feature")
        self.assertIn(self.OTHER, guard_git.check_command("git push origin feature:topic", self.mine) or "")
        self.assertIsNone(guard_git.check_command("git push fork feature", self.mine))  # fork has it
        for command in ("git push {} feature".format(other_remote), "git push --repo=origin feature", "git push git@github.com:o/r.git feature"):
            with self.subTest(command=command):
                self.assertIn("named by URL", guard_git.check_command(command, self.mine) or "")
        for spelling in ("true", "yes", "1", "on"):
            git(self.mine, "config", "remote.origin.mirror", spelling)
            self.assertIn("mirror", guard_git.check_command("git push origin", self.mine) or "")
        git(self.mine, "config", "--unset", "remote.origin.mirror")
        subprocess.run(["git", "-C", self.mine, "config", "--add", "remote.origin.mirror", ""], check=False)  # valueless: true to git
        # a valueless key is written as `mirror` with no `=`; git --bool reads it as true
        with open(os.path.join(self.mine, ".git", "config"), "a") as handle:
            handle.write("[remote \"origin\"]\n\tmirror\n")
        self.assertIn("mirror", guard_git.check_command("git push origin", self.mine) or "")
        git(self.mine, "config", "--unset-all", "remote.origin.mirror")
        # The remote a bare push uses: pushRemote, then pushDefault, before @{push} or origin.
        git(self.mine, "config", "branch.feature.pushRemote", "fork")
        self.assertIsNone(guard_git.check_command("git push", self.mine))  # fork already has feature
        git(self.mine, "config", "branch.feature.pushRemote", other_remote)
        self.assertIn("named by URL", guard_git.check_command("git push", self.mine) or "")
        git(self.mine, "config", "--unset", "branch.feature.pushRemote")
        git(self.mine, "config", "remote.pushDefault", "fork")
        self.assertIsNone(guard_git.check_command("git push", self.mine))
        git(self.mine, "config", "--unset", "remote.pushDefault")
        # push.default=upstream with the feature branch tracking the release branch: the bare push lands on master.
        git(self.mine, "push", "-q", "origin", "feature:master")
        git(self.mine, "fetch", "-q", "origin")
        git(self.mine, "branch", "-q", "--set-upstream-to=origin/master", "feature")
        git(self.mine, "config", "push.default", "upstream")
        self.assertIn("release branch", guard_git.check_command("git push", self.mine) or "")
        git(self.mine, "config", "push.default", "simple")
        git(self.mine, "branch", "-q", "--unset-upstream", "feature")
        # Tags only: the tainted HEAD is not sent, a clean tag is.
        git(self.mine, "commit", "-q", "--allow-empty", "--amend", "--reset-author", "-m", "fix: clean")
        git(self.mine, "tag", "v-clean")
        commit_as(self.mine, self.OTHER)  # a tainted HEAD above the tag
        self.assertIsNone(guard_git.check_command("git push --tags origin", self.mine))
        self.assertIn(self.OTHER, guard_git.check_command("git push origin feature", self.mine) or "")
        git(self.mine, "commit", "-q", "--allow-empty", "--amend", "--reset-author", "-m", "fix: x\n\nCo-Authored-By: A <a@b>")
        git(self.mine, "push", "-q", "origin", "HEAD~1:refs/heads/other")  # the foreign commit is now on a remote
        self.assertIn("attribution rule", guard_git.check_command("git push origin feature", self.mine) or "")
        git(self.mine, "commit", "-q", "--allow-empty", "--amend", "-m", "fix: clean")
        self.assertIsNone(guard_git.check_command("git push origin feature", self.mine))

    def test_a_bare_push_redirected_by_configuration_is_denied(self):
        """#236: a push with no refspec goes where git config sends it, so the guard reads that."""
        commit_as(self.mine, guard_git.AUTHOR_EMAIL)
        git(self.mine, "push", "-q", "origin", "feature:master")  # master on the remote
        git(self.mine, "branch", "-q", "master")  # and locally
        git(self.mine, "fetch", "-q", "origin")
        git(self.mine, "branch", "-q", "--set-upstream-to=origin/master", "feature")
        # Each redirect given with -c: denied, whatever it names.
        for setting in ("push.default=upstream", "remote.origin.push=HEAD:master", "push.default=matching"):
            with self.subTest(setting=setting):
                self.assertRefused("configuration setting", "git -c {} push".format(setting), self.mine)
        # The same three, set in the repository's config instead.
        git(self.mine, "config", "push.default", "upstream")
        self.assertIn("release branch (master)", guard_git.check_command("git push", self.mine) or "")
        git(self.mine, "config", "push.default", "matching")
        self.assertIn("chosen by", guard_git.check_command("git push", self.mine) or "")
        git(self.mine, "config", "--unset", "push.default")
        git(self.mine, "config", "remote.origin.push", "HEAD:master")
        self.assertIn("chosen by", guard_git.check_command("git push", self.mine) or "")
        git(self.mine, "config", "--unset", "remote.origin.push")
        # Under the default (simple), a bare push from a feature branch passes and is still scanned.
        git(self.mine, "branch", "-q", "--unset-upstream", "feature")
        self.assertIsNone(guard_git.check_command("git push", self.mine))
        commit_as(self.mine, self.OTHER)
        self.assertIn(self.OTHER, guard_git.check_command("git push", self.mine) or "")
        # A destination git cannot name (a detached HEAD) is denied and says so.
        git(self.mine, "checkout", "-q", "--detach")
        self.assertIn("could not be resolved", guard_git.check_command("git push", self.mine) or "")

    def test_push_scan_reads_each_commits_declaration(self):
        declared = "Agent: Claude Code \u00b7 claude-opus-5-5 \u00b7 medium"
        for _ in range(2):  # one declaration in each of two commits: one per commit, not one per push
            git(self.mine, "commit", "-q", "--allow-empty", "-m", "fix: x\n\n" + declared)
        self.assertIsNone(guard_git.check_command("git push origin feature", self.mine))
        git(self.mine, "commit", "-q", "--allow-empty", "-m", "fix: x\n\n" + declared + "\n" + declared)
        self.assertIn("one Agent: line per commit", guard_git.check_command("git push origin feature", self.mine) or "")
        git(self.mine, "commit", "-q", "--allow-empty", "--amend", "-m", "fix: x\n\nAgent: Claude Code")
        self.assertIn("an Agent: line reads exactly", guard_git.check_command("git push origin feature", self.mine) or "")
        git(self.mine, "commit", "-q", "--allow-empty", "--amend", "-m", "fix: x\n\n" + declared + "\nGenerated with Claude Code")
        self.assertIn("attribution rule", guard_git.check_command("git push origin feature", self.mine) or "")
        git(self.mine, "commit", "-q", "--allow-empty", "--amend", "-m", "fix: x\n\nFiles were regenerated with new defaults.\n\n" + declared)
        self.assertIsNone(guard_git.check_command("git push origin feature", self.mine))  # a longer word is prose (#280)
        git(self.mine, "commit", "-q", "--allow-empty", "--amend", "-m", "fix: x\n\n_Generated with_ Claude Code\n\n" + declared)
        self.assertIn("attribution rule", guard_git.check_command("git push origin feature", self.mine) or "")  # emphasis is not a word
        git(self.mine, "commit", "-q", "--allow-empty", "--amend", "-m", "fix: x\n\n" + declared)
        self.assertIsNone(guard_git.check_command("git push origin feature", self.mine))
        git(self.mine, "config", "i18n.logOutputEncoding", "ISO-8859-1")  # the scan asks for UTF-8 whatever the config says
        self.assertIsNone(guard_git.check_command("git push origin feature", self.mine))

    def test_the_attribution_advice_names_the_declaration(self):
        git(self.mine, "commit", "-q", "--allow-empty", "-m", "fix: x\n\nAgent: Claude Code")
        payload = json.dumps({"tool_input": {"command": "git push origin feature"}, "cwd": self.mine})
        result = subprocess.run(["/usr/bin/python3", "-I", guard_git.__file__], input=payload, capture_output=True, text=True, check=True)
        reason = json.loads(result.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("Agent: <client> \u00b7 <model> \u00b7 <effort>", reason)
        self.assertIn("Co-Authored-By", reason)

    def test_push_scan_reads_the_repository_the_command_selects(self):
        commit_as(self.other, self.OTHER)  # `other` holds a foreign commit; cwd is the clean repo
        git(self.other, "remote", "add", "origin", os.path.join(self.tmp.name, "remote.git"))
        for command in (
            "GIT_DIR={0}/.git GIT_WORK_TREE={0} git push origin feature".format(self.other),
            "git --git-dir={0}/.git --work-tree={0} push origin feature".format(self.other),
            "git --git-dir {0}/.git push origin feature".format(self.other),
        ):
            with self.subTest(command=command):
                self.assertIn(self.OTHER, guard_git.check_command(command, self.mine) or "")
        git(self.other, "branch", "-q", "master")
        self.assertIn("release branch", guard_git.check_command("git --git-dir={0}/.git push origin HEAD:master".format(self.other), self.mine) or "")
        git(self.other, "checkout", "-q", "master")
        self.assertIn("release branch", guard_git.check_command("GIT_DIR={0}/.git GIT_WORK_TREE={0} git push origin".format(self.other), self.mine) or "")
        sentinel = os.path.join(self.tmp.name, "must-not-write")
        self.assertTrue(guard_git.check_command("git push -- origin --output={} feature".format(sentinel), self.mine))
        self.assertFalse(os.path.exists(sentinel))

    def test_a_failed_push_scan_denies(self):
        with mock.patch.object(guard_git, "git_lines", return_value=None):
            self.assertRefused("could not be read", "git push origin feature", self.mine)

    def test_push_reads_the_authors_of_unpushed_commits(self):
        commit_as(self.mine, guard_git.AUTHOR_EMAIL)
        self.assertIsNone(guard_git.check_command("git push -u origin feature", self.mine))
        commit_as(self.mine, self.OTHER)
        for command in ("git push", "git push origin feature", "git push origin HEAD:develop"):
            with self.subTest(command=command):
                self.assertIn(self.OTHER, guard_git.check_command(command, self.mine))
        for command in ("git push --dry-run origin feature", "git push origin --delete old"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.mine))

    def test_tags_push_reads_commits_only_a_tag_reaches(self):
        commit_as(self.mine, guard_git.AUTHOR_EMAIL)
        git(self.mine, "push", "-q", "origin", "feature")
        git(self.mine, "checkout", "-q", "-b", "side")
        commit_as(self.mine, self.OTHER)
        git(self.mine, "tag", "v-other")
        git(self.mine, "checkout", "-q", "feature")
        git(self.mine, "branch", "-q", "-D", "side")
        self.assertIsNone(guard_git.check_command("git push origin feature", self.mine))
        for command in (
            "git push --tags",
            "git push --tags origin feature",
            "git push origin v-other",
            "git push origin tag v-other",
        ):
            with self.subTest(command=command):
                self.assertIn(self.OTHER, guard_git.check_command(command, self.mine) or "")

    def test_release_tag_is_pushed_in_its_own_call(self):
        # AGENTS.md "Release tags": the push is read before the command runs, so a tag the same
        # call creates is unreadable; once it exists, an annotated tag on a pushed commit passes.
        commit_as(self.mine, guard_git.AUTHOR_EMAIL)
        git(self.mine, "push", "-q", "origin", "feature")
        written = "git push --no-follow-tags origin refs/tags/v2026.11.17:refs/tags/v2026.11.17"
        chained = 'git tag -a v2026.11.17 -m "In force: x" && ' + written
        self.assertIn("could not be read", guard_git.check_command(chained, self.mine) or "")
        self.assertRefused("could not be read", written, self.mine)
        self.assertIsNone(guard_git.check_command('git tag -a v2026.11.17 -m "In force: x"', self.mine))
        git(self.mine, "tag", "-a", "v2026.11.17", "-m", "In force: x")
        for command in (written, "git push origin v2026.11.17", "git push origin tag v2026.11.17"):
            with self.subTest(command=command):
                self.assertIsNone(guard_git.check_command(command, self.mine))

    def test_commits_a_remote_already_has_pass(self):
        commit_as(self.mine, self.OTHER)
        git(self.mine, "push", "-q", "origin", "feature")
        git(self.mine, "fetch", "-q", "origin")
        commit_as(self.mine, guard_git.AUTHOR_EMAIL)
        self.assertIsNone(guard_git.check_command("git push origin feature", self.mine))


if __name__ == "__main__":
    unittest.main()
