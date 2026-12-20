#!/usr/bin/env python3
"""Re-run a finished run once when GitHub refused one of its jobs for billing.

A refused job fails with no steps and a billing annotation. Any other failure ran steps, so it is real and the run
stays failed. A refused pick job counts too, unless another job failed after it ran steps: the picker ran no code,
so nothing fell back, but a job that ran steps and failed is a real failure.
"""
import json
import os
import sys
import urllib.error
import urllib.request

TIMEOUT_SECONDS = 20
REFUSED = 'The job was not started because recent account payments have failed or your spending limit needs to be increased'
PICK = 'Pick the runner'


def call(method, url, token):
    request = urllib.request.Request(url, method=method, headers={'Authorization': f'Bearer {token}',
                                                                  'Accept': 'application/vnd.github+json'})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        body = response.read()
    return json.loads(body) if body else None


def refused_for_billing(job, get, base):
    if job.get('conclusion') != 'failure' or job.get('steps'):
        return False
    return any(REFUSED in note.get('message', '') for note in get(f'{base}/check-runs/{job["id"]}/annotations'))


def recover(env, get=None, post=None):
    """Re-run the run once when a job was refused for billing. Return the message to print."""
    token = env['GH_TOKEN']
    get = get or (lambda url: call('GET', url, token))
    post = post or (lambda url: call('POST', url, token))
    base = f'{env["GITHUB_API_URL"]}/repos/{env["GITHUB_REPOSITORY"]}'
    run = env['RUN_ID']
    # ponytail: first 100 jobs only; paginate if a run ever has more.
    jobs = get(f'{base}/actions/runs/{run}/jobs?filter=latest&per_page=100')['jobs']
    failed = any(job.get('conclusion') == 'failure' and job.get('steps') for job in jobs)
    names = [job['name'] for job in jobs
             if not (failed and job['name'].endswith(PICK)) and refused_for_billing(job, get, base)]
    if not names:
        return 'No job was refused for billing. The failure is real, so the run stays failed.'
    post(f'{base}/actions/runs/{run}/rerun')
    return f"Re-ran run {run} once because billing refused: {', '.join(names)}"


def main():
    try:
        print(recover(dict(os.environ)))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'::error::cannot recover: {error}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
