import os
import unittest

import yaml

import recover

HERE = os.path.dirname(os.path.abspath(__file__))
WORKFLOWS = os.path.join(HERE, '..', '.github/workflows')
PICK, RECOVER = (yaml.safe_load(open(os.path.join(WORKFLOWS, name), encoding='utf-8'))
                 for name in ('pick-runner.yml', 'recover-runner.yml'))
ENV = {'GH_TOKEN': 't', 'GITHUB_API_URL': 'https://api.example.test', 'GITHUB_REPOSITORY': 'octo/mod', 'RUN_ID': '9'}
BASE = 'https://api.example.test/repos/octo/mod'
BILLING = {'message': recover.REFUSED + '.'}


def job(id, name='build', conclusion='failure', steps=0):
    return {'id': id, 'name': name, 'conclusion': conclusion, 'steps': [{'name': 's'}] * steps}


def run(jobs, notes):
    """Return (message, posted urls) for one recover call over fake API answers."""
    posted = []

    def get(url):
        if '/annotations' in url:
            return notes.get(int(url.split('/check-runs/')[1].split('/')[0]), [])
        return {'jobs': jobs}

    message = recover.recover(ENV, get, posted.append)
    return message, posted


class RecoverTest(unittest.TestCase):
    def test_billing_refused_job_reruns_the_run_once(self):
        message, posted = run([job(1), job(2, steps=3, conclusion='success')], {1: [BILLING]})
        self.assertEqual(posted, [f'{BASE}/actions/runs/9/rerun'])
        self.assertIn('billing refused: build', message)

    def test_real_failure_with_steps_stays_failed(self):
        message, posted = run([job(1, steps=2)], {1: [BILLING]})
        self.assertEqual(posted, [])
        self.assertIn('stays failed', message)

    def test_no_step_failure_without_a_billing_note_stays_failed(self):
        self.assertEqual(run([job(1)], {1: [{'message': 'The runner lost contact'}]})[1], [])

    def test_refused_pick_job_alone_reruns_the_run_once(self):
        # The picker ran no code, so nothing fell back (Craftworld PR 182: every job after it was skipped or refused).
        message, posted = run([job(1, name='pick / Pick the runner'), job(2, conclusion='skipped')], {1: [BILLING]})
        self.assertEqual(posted, [f'{BASE}/actions/runs/9/rerun'])
        self.assertIn('pick / Pick the runner', message)

    def test_refused_pick_job_and_payload_rerun_once(self):
        jobs = [job(1, name='pick / Pick the runner'), job(2)]
        message, posted = run(jobs, {1: [BILLING], 2: [BILLING]})
        self.assertEqual(posted, [f'{BASE}/actions/runs/9/rerun'])
        self.assertIn('pick / Pick the runner, build', message)

    def test_refused_pick_job_beside_a_successful_job_reruns_the_run_once(self):
        # A metadata check passed, the picker was refused, and the build that needs the picker was skipped.
        jobs = [job(1, name='meta', conclusion='success', steps=2), job(2, name='pick / Pick the runner'),
                job(3, conclusion='skipped')]
        message, posted = run(jobs, {2: [BILLING]})
        self.assertEqual(posted, [f'{BASE}/actions/runs/9/rerun'])
        self.assertIn('pick / Pick the runner', message)

    def test_refused_pick_job_with_an_ordinary_failure_stays_failed(self):
        # The job after the picker ran on the caller's fallback and its tests failed: that failure is real.
        message, posted = run([job(1, name='pick / Pick the runner'), job(2, steps=2)], {1: [BILLING]})
        self.assertEqual(posted, [])
        self.assertIn('stays failed', message)

    def test_successful_run_is_never_rerun(self):
        self.assertEqual(run([job(1, conclusion='success', steps=2)], {})[1], [])


class WorkflowShapeTest(unittest.TestCase):
    """The permissions and the gates of the recover workflow, which only the workflow file holds."""

    def test_recover_asks_for_write_only_in_its_own_file(self):
        job = RECOVER['jobs']['recover']
        self.assertEqual(job['permissions'], {'actions': 'write', 'checks': 'read'})
        self.assertEqual(RECOVER['permissions'], {})
        # GitHub checks permissions of every job in a called file, so pick callers need `actions: read` only.
        self.assertEqual(PICK['jobs']['pick']['permissions'], {'actions': 'read'})
        self.assertNotIn('recover', PICK['jobs'])

    def test_recover_gates_one_rerun_of_the_same_repository(self):
        gate = RECOVER['jobs']['recover']['if']
        for part in ("github.event_name == 'workflow_run'", "conclusion == 'failure'", 'run_attempt < 2',
                     'head_repository.full_name == github.repository'):
            self.assertIn(part, gate)


if __name__ == '__main__':
    unittest.main()
