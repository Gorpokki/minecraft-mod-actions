#!/usr/bin/env python3
"""Pick a GitHub-hosted runner, or the fallback runner when GitHub last refused a hosted job.

Reads the jobs of the calling repository's recent completed runs, and of the earlier attempts of the current run, over
the REST API. Writes the outputs `runner` (a JSON runs-on value) and `label` (one label that selects it).
"""
import argparse
import datetime
import json
import os
import sys
import urllib.error
import urllib.request

TIMEOUT_SECONDS = 20
IGNORED_CONCLUSIONS = ('skipped', 'cancelled')


class Unreadable(Exception):
    """The API result could not be read, so the picker cannot tell whether GitHub refused a hosted job."""


def runner_labels(value):
    """Return the labels of a runs-on value: a string, a list of strings, or an object with `labels`."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = value.get('labels', [])
    return [label for label in value if isinstance(label, str)]


def is_hosted_job(job, hosted_label, fallback_labels):
    """Only jobs requesting the configured hosted label can show hosted capacity."""
    labels = set(job.get('labels') or [])
    return hosted_label in labels and 'self-hosted' not in labels and labels.isdisjoint(fallback_labels)


def counts_as_evidence(job, hosted_label, fallback_labels):
    return (job.get('status') == 'completed' and job.get('conclusion') not in IGNORED_CONCLUSIONS
            and is_hosted_job(job, hosted_label, fallback_labels))


def was_refused(job):
    """GitHub refused to start a job when it failed with no steps and was never given a runner."""
    return job.get('conclusion') == 'failure' and not job.get('steps') and not job.get('runner_id')


def jobs_verdict(jobs, hosted_label, fallback_labels):
    """Return `none` (no hosted job), `refused` or `available`, from the hosted job that started last."""
    hosted = [job for job in jobs if counts_as_evidence(job, hosted_label, fallback_labels)]
    if not hosted:
        return 'none'
    newest = max(hosted, key=lambda job: job.get('started_at') or '')
    return 'refused' if was_refused(newest) else 'available'


def fetch_json(url, token):
    request = urllib.request.Request(url, headers={'Authorization': f'Bearer {token}',
                                                   'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.load(response)
    except (OSError, ValueError) as error:
        raise Unreadable(f'{url}: {error}') from error


def prior_attempt_urls(base, run_id, attempt, cap):
    """Job list URLs of the earlier attempts of the current run, newest first. A re-run's own run is not completed."""
    stop = max(attempt - 1 - cap, 0)
    return [f'{base}/actions/runs/{run_id}/attempts/{n}/jobs?per_page=100' for n in range(attempt - 1, stop, -1)]


def list_jobs(get, url):
    jobs = get(url).get('jobs')
    if not isinstance(jobs, list):
        raise Unreadable(f'{url}: no jobs list in the response')
    return jobs


def read_evidence(get, base, run_id, attempt, hosted_label, fallback_labels, since, cap):
    """Return `refused`, `available` or `busy`. A failed or malformed read raises Unreadable."""
    runs = get(f'{base}/actions/runs?status=completed&per_page={cap + 1}&created=%3E%3D{since}').get('workflow_runs')
    if not isinstance(runs, list):
        raise Unreadable('the runs list has no workflow_runs')
    urls = prior_attempt_urls(base, run_id, attempt, cap)
    urls += [f'{base}/actions/runs/{run["id"]}/jobs?filter=latest&per_page=100' for run in runs[:cap]]
    jobs = [job for url in urls for job in list_jobs(get, url)]
    verdict = jobs_verdict(jobs, hosted_label, fallback_labels)
    if verdict != 'none':
        return verdict
    return 'busy' if len(runs) > cap else 'available'


def choose(evidence):
    """Return (use_hosted, reason). Only evidence that hosted runners work picks the hosted runner."""
    reasons = {
        'available': (True, 'no refused hosted job in the recent runs'),
        'refused': (False, 'GitHub refused a hosted job in a recent run or an earlier attempt of this run'),
        'busy': (False, 'more runs than the cap in the window and no hosted job among the newest ones'),
    }
    return reasons.get(evidence, (False, 'the refusal evidence could not be read'))


def runner_output(use_hosted, hosted_label, fallback):
    runner = hosted_label if use_hosted else fallback
    labels = runner_labels(runner)
    return json.dumps(runner, separators=(',', ':')), (labels[-1] if labels else '')


def pick(env, get=None, now=None):
    """Return (runner, label, message) for the environment of one workflow run."""
    get = get or (lambda url: fetch_json(url, env['GH_TOKEN']))
    now = now or datetime.datetime.now(datetime.timezone.utc)
    hosted_label = env['HOSTED_RUNNER']
    fallback = json.loads(env['FALLBACK_RUNNER']) if env.get('FALLBACK_RUNNER', '').strip() else None
    if not fallback:
        return (*runner_output(True, hosted_label, None), 'no fallback runner given, so the hosted runner is used')
    since = (now - datetime.timedelta(hours=int(env['WINDOW_HOURS']))).strftime('%Y-%m-%dT%H:%M:%SZ')
    base = f'{env["GITHUB_API_URL"]}/repos/{env["GITHUB_REPOSITORY"]}'
    try:
        evidence = read_evidence(get, base, env['GITHUB_RUN_ID'], int(env['GITHUB_RUN_ATTEMPT']),
                                 hosted_label, runner_labels(fallback), since, int(env['MAX_RUNS']))
    except (Unreadable, KeyError, TypeError, AttributeError) as error:
        print(f'::warning::cannot read refusal evidence: {error}')
        evidence = 'unreadable'
    use_hosted, reason = choose(evidence)
    return (*runner_output(use_hosted, hosted_label, fallback), f'{"hosted" if use_hosted else "fallback"} runner: {reason}')


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    env = dict(os.environ)
    env['HOSTED_RUNNER'] = env.get('HOSTED_RUNNER') or 'ubuntu-24.04'
    try:
        runner, label, message = pick(env)
    except (ValueError, KeyError) as error:
        print(f'::error::invalid input: {error}')
        return 1
    print(f'Picked {runner} (label {label!r}): {message}')
    with open(env['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
        out.write(f'runner={runner}\nlabel={label}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
