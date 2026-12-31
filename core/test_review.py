"""Real CLI, Git and process boundaries with disposable offline harnesses."""
import json
import os
from pathlib import Path
import pty
import subprocess
import sys
import tempfile
import time
import unittest

CLI = [sys.executable, str(Path(__file__).with_name("boxstep.py").resolve()), "review"]

IMPLEMENT = """
import os, subprocess, sys, time
from pathlib import Path
assert sys.argv[1:] == ["-p", "--output-format", "text"]
assert os.environ["BOXSTEP_REVIEW_RUN"]
with (Path.home() / 'prompts').open('a') as log:
    print(sys.stdin.read(), file=log)
if os.getenv('STALL'):
    time.sleep(60)
if os.getenv('FAIL'):
    sys.exit(2)
with open('feature', 'a') as f:
    print('revision', file=f)
subprocess.run(['git', 'add', 'feature'], check=True)
subprocess.run(['git', 'commit', '-qm', 'implement'], check=True)
print('tested')
"""

INSPECT = """
import json, os, subprocess, sys
from pathlib import Path
args = sys.argv
assert args[args.index('--sandbox') + 1] == 'read-only'
assert '--ephemeral' in args
spec = json.loads(Path(args[args.index('--output-schema') + 1]).read_text())
assert 'findings' in spec['required']
prompt = sys.stdin.read()
head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
assert 'git diff ' + os.environ['BASE'] + ' ' + head + ' --' in prompt
if os.getenv('DRIFT'):
    subprocess.run(['git', 'commit', '--allow-empty', '-qm', 'drift'], check=True)
answer = Path(args[args.index('--output-last-message') + 1])
findings = ['feature:1 fix the boundary'] if len(Path('feature').read_text().splitlines()) <= int(os.getenv('ROUNDS', 1)) else []
verdict = 'changes_requested' if findings and not os.getenv('INVALID') else 'clean'
answer.write_text(json.dumps(dict(verdict=verdict, findings=findings)))
print('progress, not a verdict')
"""


class Review(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.repo = self.home / 'checkout'
        self.repo.mkdir()
        self.env = dict(HOME=tmp.name, PATH=tmp.name + ':/usr/bin:/bin')
        for name, program in [('claude', IMPLEMENT), ('codex', INSPECT)]:
            binary = self.home / name
            binary.write_text('#!' + sys.executable + '\n' + program)
            binary.chmod(0o700)
        self.git('init', '-qb', 'feature')
        self.git('config', 'user.name', 'Local')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('commit', '--allow-empty', '-qm', 'base')
        self.env['BASE'] = self.git('rev-parse', 'HEAD')

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo, env=self.env, text=True).strip()

    def cli(self, *args, code=0, approve=False, **env):
        master, slave = pty.openpty()
        try:
            if approve:
                os.write(master, b'approve\n')
            p = subprocess.run(CLI + list(args), cwd=self.repo, env=dict(self.env, **env),
                               stdin=slave if approve else subprocess.DEVNULL,
                               text=True, capture_output=True, timeout=15)
        finally:
            os.close(master)
            os.close(slave)
        self.assertEqual(p.returncode, code, p.stderr + p.stdout)
        return json.loads(p.stdout) if p.stdout else p.stderr

    def test_automatic_revisions_then_human_approval(self):
        run = self.cli('start', 'handle a boundary', ROUNDS='2')
        self.assertEqual(run['state'], 'awaiting_approval')
        self.assertEqual(run['revisions'], 2)
        self.assertEqual([r['commit'] for r in run['reviews']],
                         [i['commit'] for i in run['implementations']])
        self.assertEqual((self.home / 'prompts').read_text().count('fix the boundary'), 2)
        self.assertNotIn('approval', run)
        self.cli('approve', run['id'], run['base'], approve=True, code=3)
        args = ('approve', run['id'], run['head'])
        self.cli(*args, code=3)
        self.cli(*args, approve=True, CLAUDE_CODE_SESSION_ID='actor', code=3)
        self.cli(*args, approve=True, BOXSTEP_REVIEW_RUN='actor', code=3)
        result = self.cli(*args, approve=True)
        self.assertEqual(result['approval']['commit'], self.git('rev-parse', 'HEAD'))
        self.cli(*args, approve=True, code=3)
        self.assertEqual(self.cli('show', run['id']), result)

    def test_limit_and_explicit_override(self):
        run = self.cli('start', 'task', '--max-revisions', '1', ROUNDS='10')
        self.assertEqual(run['state'], 'limit_reached')
        self.assertEqual(len(run['reviews']), 2)
        self.assertEqual(run['revisions'], 1)
        self.cli('retry', run['id'], code=3)
        self.cli('start', 'other', code=3)
        args = ('approve', run['id'], run['head'])
        self.cli(*args, approve=True, code=3)
        self.assertTrue(self.cli(*args, '--accept-findings', approve=True)['approval']['accepted_findings'])

    def test_existing_diff_and_zero_budget(self):
        (self.repo / 'feature').write_text('first')
        self.git('add', 'feature')
        self.git('commit', '-qm', 'ready')
        (self.home / 'claude').unlink()
        run = self.cli('start', '--base', 'HEAD~1', '--max-revisions', '0', 'inspect')
        self.assertFalse((self.home / 'prompts').exists())
        self.assertEqual(run['state'], 'limit_reached')
        self.assertEqual(self.cli('cancel', run['id'])['state'], 'cancelled')
        self.cli('retry', run['id'], code=3)

    def test_bad_answer_retries_review_only(self):
        run = self.cli('start', 'task', INVALID='1', code=3)
        self.assertEqual(run['state'], 'failed')
        self.assertFalse(run['reviews'])
        done = self.cli('retry', run['id'], ROUNDS='0')
        self.assertEqual(done['state'], 'awaiting_approval')
        self.assertEqual(done['head'], run['head'])
        self.assertEqual(len(done['implementations']), 1)

    def test_refuse_drift_and_dirty_worktrees(self):
        self.cli('start', 'task', '--max-revisions', '-1', code=3)
        (self.repo / 'dirty').touch()
        self.cli('start', 'task', code=3)
        (self.repo / 'dirty').unlink()
        run = self.cli('start', 'task', DRIFT='1', code=3)
        self.assertFalse(run['reviews'])
        self.cli('retry', run['id'], code=3)
        self.cli('cancel', run['id'])
        self.env["BASE"] = self.git("rev-parse", "HEAD")
        run = self.cli('start', 'task', ROUNDS='0')
        self.git('commit', '--allow-empty', '-qm', 'change')
        self.cli('approve', run['id'], run['head'], approve=True, code=3)

    def test_failed_revision_keeps_findings_and_budget(self):
        run = self.cli('start', 'task', INVALID='1', code=3)
        failed = self.cli('retry', run['id'], FAIL='1', code=3)
        self.assertEqual((failed['phase'], failed['revisions']), ('revise', 0))
        done = self.cli('retry', run['id'])
        self.assertEqual((done['state'], done['revisions']), ('awaiting_approval', 1))

    def test_no_edits_without_a_reviewer(self):
        (self.home / 'codex').unlink()
        self.assertIn("missing from PATH", self.cli('start', 'task', code=3))
        self.assertFalse((self.home / 'prompts').exists())

    def test_live_cancellation_and_single_runner(self):
        with subprocess.Popen(CLI + ['start', 'task'], cwd=self.repo, env=dict(self.env, STALL='1'),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as runner:
            try:
                for _ in range(100):
                    if (self.home / 'prompts').exists():
                        break
                    time.sleep(.05)
                run = self.cli('status')
                self.cli('retry', run['id'], code=3)
                self.cli('cancel', run['id'])
                runner.communicate(timeout=5)
                self.assertEqual(runner.returncode, 3)
                self.assertEqual(self.cli('status')['state'], 'cancelled')
                self.assertEqual(self.git('rev-parse', 'HEAD'), self.env['BASE'])
            finally:
                if runner.poll() is None:
                    runner.kill()
