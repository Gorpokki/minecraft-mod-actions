import datetime
import glob
import json
import os
import unittest

import pick_runner

HERE = os.path.dirname(os.path.abspath(__file__))
NOW = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.timezone.utc)
BASE = '/repos/octo/mod/actions'
HOSTED, FALLBACK = ['ubuntu-24.04'], ['self-hosted', 'linux']
ENV = {'GITHUB_REPOSITORY': 'octo/mod', 'GITHUB_API_URL': 'https://api.example.test', 'HOSTED_RUNNER': 'ubuntu-24.04',
       'FALLBACK_RUNNER': json.dumps(FALLBACK), 'WINDOW_HOURS': '6', 'MAX_RUNS': '10', 'GH_TOKEN': 't',
       'GITHUB_RUN_ID': '500', 'GITHUB_RUN_ATTEMPT': '1'}


def job(labels=HOSTED, conclusion='success', steps=1, runner_id=7, started='2026-11-29T10:00:00Z', status='completed'):
    return {'status': status, 'conclusion': conclusion, 'labels': labels, 'runner_id': runner_id,
            'started_at': started, 'steps': [{'name': 's'}] * steps}


def refused(started='2026-11-29T10:05:00Z'):
    return job(conclusion='failure', steps=0, runner_id=0, started=started)


def runs(*ids):
    return {'workflow_runs': [{'id': i} for i in ids]}


class FakeApi:
    """Answers by URL path like the REST API and records every call."""

    def __init__(self, api):
        self.api, self.calls = api, []

    def __call__(self, url):
        path = url.split('example.test', 1)[1].split('?', 1)[0]
        self.calls.append(url)
        if path not in self.api:
            raise pick_runner.Unreadable(f'{path}: not found')
        return self.api[path]


def picked(api, **env):
    fake = FakeApi(api)
    runner, label, message = pick_runner.pick({**ENV, **env}, fake, NOW)
    return runner, label, message, fake


class DecisionTest(unittest.TestCase):
    def test_refused_newest_hosted_job_falls_back(self):
        runner, label, _, _ = picked({BASE + '/runs': runs(1), BASE + '/runs/1/jobs': {'jobs': [refused()]}})
        self.assertEqual((runner, label), ('["self-hosted","linux"]', 'linux'))

    def test_available_hosted_job_keeps_the_hosted_runner(self):
        runner, label, _, _ = picked({BASE + '/runs': runs(1), BASE + '/runs/1/jobs': {'jobs': [job()]}})
        self.assertEqual((runner, label), ('"ubuntu-24.04"', 'ubuntu-24.04'))

    def test_newest_started_job_decides(self):
        old_refusal = refused(started='2026-11-29T09:00:00Z')
        runner, _, _, _ = picked({BASE + '/runs': runs(1), BASE + '/runs/1/jobs': {'jobs': [old_refusal, job()]}})
        self.assertEqual(runner, '"ubuntu-24.04"')

    def test_no_hosted_job_among_recent_runs_uses_hosted(self):
        runner, _, message, _ = picked({BASE + '/runs': runs()})
        self.assertEqual(runner, '"ubuntu-24.04"')
        self.assertIn('no refused hosted job', message)

    def test_skipped_and_cancelled_jobs_are_not_evidence(self):
        skipped, cancelled = job(conclusion='skipped'), job(conclusion='cancelled')
        runner, _, _, _ = picked({BASE + '/runs': runs(1), BASE + '/runs/1/jobs': {'jobs': [skipped, cancelled]}})
        self.assertEqual(runner, '"ubuntu-24.04"')

    def test_all_fallback_jobs_are_ignored_and_the_search_goes_on(self):
        self_hosted_refusal = job(labels=['self-hosted', 'x'], conclusion='failure', steps=0, runner_id=0)
        fallback_label = job(labels=['linux'], conclusion='failure', steps=0, runner_id=0)
        api = {BASE + '/runs': runs(2, 1), BASE + '/runs/2/jobs': {'jobs': [self_hosted_refusal, fallback_label]},
               BASE + '/runs/1/jobs': {'jobs': [refused()]}}
        runner, _, _, fake = picked(api)
        self.assertEqual(runner, '["self-hosted","linux"]')
        self.assertEqual(len(fake.calls), 3)

    def test_only_fallback_jobs_everywhere_uses_hosted(self):
        api = {BASE + '/runs': runs(1), BASE + '/runs/1/jobs': {'jobs': [job(labels=['self-hosted'])]}}
        self.assertEqual(picked(api)[0], '"ubuntu-24.04"')

    def test_unreadable_runs_list_keeps_the_fallback(self):
        runner, _, message, _ = picked({})
        self.assertEqual(runner, '["self-hosted","linux"]')
        self.assertIn('could not be read', message)

    def test_unreadable_job_list_keeps_the_fallback(self):
        self.assertEqual(picked({BASE + '/runs': runs(1)})[0], '["self-hosted","linux"]')

    def test_malformed_response_keeps_the_fallback(self):
        api = {BASE + '/runs': runs(1), BASE + '/runs/1/jobs': {'message': 'Not Found'}}
        self.assertEqual(picked(api)[0], '["self-hosted","linux"]')

    def test_window_busier_than_the_cap_with_no_hosted_job_keeps_the_fallback(self):
        api = {BASE + '/runs': runs(*range(1, 4))}
        api.update({f'{BASE}/runs/{i}/jobs': {'jobs': [job(labels=FALLBACK)]} for i in (1, 2)})
        runner, _, message, fake = picked(api, MAX_RUNS='2')
        self.assertEqual(runner, '["self-hosted","linux"]')
        self.assertIn('more runs than the cap', message)
        self.assertEqual(len(fake.calls), 3)

    def test_window_at_the_cap_with_no_hosted_job_uses_hosted(self):
        api = {BASE + '/runs': runs(1, 2), BASE + '/runs/1/jobs': {'jobs': []}, BASE + '/runs/2/jobs': {'jobs': []}}
        self.assertEqual(picked(api, MAX_RUNS='2')[0], '"ubuntu-24.04"')

    def test_runs_list_asks_for_the_window_and_one_more_than_the_cap(self):
        _, _, _, fake = picked({BASE + '/runs': runs()}, MAX_RUNS='4')
        self.assertIn('per_page=5', fake.calls[0])
        self.assertIn('created=%3E%3D2026-11-29T06:00:00Z', fake.calls[0])
        self.assertIn('status=completed', fake.calls[0])

    def test_no_fallback_runner_uses_hosted_without_reading_the_api(self):
        runner, label, _, fake = picked({}, FALLBACK_RUNNER='')
        self.assertEqual((runner, label, fake.calls), ('"ubuntu-24.04"', 'ubuntu-24.04', []))

    def test_fallback_runner_may_be_one_label_or_a_group_object(self):
        api = {BASE + '/runs': runs(1), BASE + '/runs/1/jobs': {'jobs': [refused()]}}
        self.assertEqual(picked(api, FALLBACK_RUNNER='"farm-a"')[:2], ('"farm-a"', 'farm-a'))
        group = '{"group":"g","labels":["a","b"]}'
        self.assertEqual(picked(api, FALLBACK_RUNNER=group)[:2], (group, 'b'))

    def test_invalid_fallback_json_is_an_error(self):
        with self.assertRaises(ValueError):
            picked({}, FALLBACK_RUNNER='[not json')


class RerunGapTest(unittest.TestCase):
    """A re-run of a refused run is not in the completed-runs list, so only its earlier attempts show the refusal."""

    def api(self, attempt_jobs):
        api = {BASE + '/runs': runs()}
        api.update({f'{BASE}/runs/500/attempts/{n}/jobs': {'jobs': j} for n, j in attempt_jobs.items()})
        return api

    def test_rerun_reads_the_refusal_of_the_earlier_attempt(self):
        runner, _, _, fake = picked(self.api({1: [refused()]}), GITHUB_RUN_ATTEMPT='2')
        self.assertEqual(runner, '["self-hosted","linux"]')
        self.assertIn('/runs/500/attempts/1/jobs', fake.calls[1])

    def test_newer_private_success_does_not_mask_hosted_refusals(self):
        # Both private pools use custom labels without the default self-hosted label.
        private_labels = ('private-shared', 'private-container')
        refused_jobs = [refused('2026-11-29T21:34:13Z') for _ in range(2)]
        for fallback, other_pool in (private_labels, private_labels[::-1]):
            with self.subTest(fallback=fallback):
                private_job = job(labels=[other_pool], started='2026-11-29T21:34:37Z', steps=23)
                api = self.api({2: [*refused_jobs, private_job], 1: []})
                runner, label, _, _ = picked(api, GITHUB_RUN_ATTEMPT='3', FALLBACK_RUNNER=json.dumps(fallback))
                self.assertEqual((runner, label), (json.dumps(fallback), fallback))

    def test_the_same_data_on_a_first_attempt_cannot_see_it(self):
        # Proof of the gap: without the attempt read the refusal is invisible and the hosted runner is picked again.
        self.assertEqual(picked(self.api({1: [refused()]}), GITHUB_RUN_ATTEMPT='1')[0], '"ubuntu-24.04"')

    def test_newest_attempt_decides_then_older_ones_are_read(self):
        api = self.api({2: [job(labels=FALLBACK)], 1: [refused()]})
        self.assertEqual(picked(api, GITHUB_RUN_ATTEMPT='3')[0], '["self-hosted","linux"]')
        api = self.api({2: [job()], 1: [refused(started='2026-11-29T09:00:00Z')]})
        self.assertEqual(picked(api, GITHUB_RUN_ATTEMPT='3')[0], '"ubuntu-24.04"')

    def test_older_attempt_passing_does_not_hide_a_newer_refusal(self):
        api = self.api({1: [job(started='2026-11-29T10:00:00Z')]})
        api[BASE + '/runs'] = runs(501)
        api[BASE + '/runs/501/jobs'] = {'jobs': [refused(started='2026-11-29T11:30:00Z')]}
        runner, _, _, _ = picked(api, GITHUB_RUN_ATTEMPT='2')
        self.assertEqual(runner, '["self-hosted","linux"]')

    def test_attempts_read_are_bounded_by_the_cap(self):
        api = self.api({n: [job(labels=FALLBACK)] for n in range(1, 10)})
        _, _, _, fake = picked(api, GITHUB_RUN_ATTEMPT='10', MAX_RUNS='3')
        self.assertEqual(len(fake.calls), 4)

    def test_unreadable_attempt_keeps_the_fallback(self):
        self.assertEqual(picked(self.api({}), GITHUB_RUN_ATTEMPT='2')[0], '["self-hosted","linux"]')

    def test_total_calls_stay_within_one_plus_twice_the_cap(self):
        api = {BASE + '/runs': runs(*range(1, 6))}
        api.update({f'{BASE}/runs/{i}/jobs': {'jobs': []} for i in range(1, 6)})
        api.update({f'{BASE}/runs/500/attempts/{n}/jobs': {'jobs': []} for n in range(1, 6)})
        _, _, _, fake = picked(api, GITHUB_RUN_ATTEMPT='6', MAX_RUNS='5')
        self.assertLessEqual(len(fake.calls), 1 + 2 * 5)


class FixtureTest(unittest.TestCase):
    """Runs the decision against the JSON fixtures in fixtures/, which hold API responses shaped like GitHub's."""

    def test_every_fixture_gives_its_expected_runner(self):
        paths = sorted(glob.glob(os.path.join(HERE, 'fixtures', '*.json')))
        self.assertGreaterEqual(len(paths), 4)
        for path in paths:
            with self.subTest(fixture=os.path.basename(path)), open(path, encoding='utf-8') as f:
                data = json.load(f)
                runner, label, _ = pick_runner.pick(data['env'], FakeApi(data['api']), NOW)
                self.assertEqual({'runner': runner, 'label': label}, data['expect'])


if __name__ == '__main__':
    unittest.main()
