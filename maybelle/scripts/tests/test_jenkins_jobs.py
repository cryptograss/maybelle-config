"""check-jenkins-jobs.py: which Jenkins jobs keep failing or have stopped; and that every job is watched by something."""

import http.server
import importlib.util
import json
import re
import threading
import time
from pathlib import Path

import pytest
import yaml

MAYBELLE = Path(__file__).resolve().parent.parent.parent
spec = importlib.util.spec_from_file_location('jobs', MAYBELLE / 'scripts/check-jenkins-jobs.py')
jobs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jobs)
NOW = time.time()


def job(name, last=0.1, result='SUCCESS', good=0.1):
    """A job as Jenkins tells it: its last run finished `last` hours ago, its last good one `good`."""
    def build(hours, **more):
        return None if hours is None else {'timestamp': (NOW - hours * 3600) * 1000, 'duration': 0, **more}
    return {'name': name, 'lastCompletedBuild': build(last, result=result), 'lastSuccessfulBuild': build(good)}


def why(*given):
    healthy = [job(n) for n in jobs.RUNS_WITHIN_HOURS if n not in {j['name'] for j in given}]
    return {k: v for k, v in jobs.verdicts([*healthy, *given], NOW).items() if v}


def test_all_well():
    assert why() == {}


def test_one_bad_build_is_not_a_broken_job():
    assert why(job('pickipedia-build', result='FAILURE', good=0.5)) == {}
    assert why(job('pickipedia-build', result='FAILURE', good=5)) == {'pickipedia-build': 'failing, with no good run for 5 hours'}


def test_a_job_with_no_timer_is_red_when_it_fails_and_not_when_it_rests():
    assert why(job('connectome-archive', last=900, good=900)) == {}
    assert 'failing' in why(job('connectome-archive', last=3, result='FAILURE', good=900))['connectome-archive']
    assert 'never' in why(job('new-job', result='FAILURE', good=None))['new-job']
    assert why({'name': 'just-made', 'lastCompletedBuild': None, 'lastSuccessfulBuild': None}) == {}


def test_a_timer_job_that_stopped_is_red_though_its_last_run_was_good():
    assert why(job('pickipedia-uptime', last=80, good=80)) == {'pickipedia-uptime': "hasn't finished a run for 3 days"}


def test_one_that_says_its_own_failures_is_ours_only_when_it_stops():
    assert why(job('magenta-memory-uptime', result='FAILURE', good=870)) == {}


def test_one_gone_from_jenkins_is_red():
    given = [job(n) for n in jobs.RUNS_WITHIN_HOURS if n != 'pickipedia-uptime']
    assert jobs.verdicts(given, NOW)['pickipedia-uptime'] == "isn't in Jenkins any more"


def test_a_file_for_each_and_red_only_if_jenkins_cannot_be_asked(tmp_path, monkeypatch):
    class Jenkins(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({'jobs': [job('connectome-archive', result='FAILURE', good=9)]}).encode())

        def log_message(self, *a):
            pass
    server = http.server.HTTPServer(('127.0.0.1', 0), Jenkins)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(jobs, 'URL', f'http://127.0.0.1:{server.server_port}')
    assert jobs.main(str(tmp_path / 'a')) == 0
    assert (tmp_path / 'a' / 'job connectome-archive').read_text() == '1 failing, with no good run for 9 hours\n'
    server.shutdown()
    server.server_close()
    assert jobs.main(str(tmp_path / 'b')) == 1


def test_every_timer_job_jenkins_loads_has_a_limit():
    """A new job on a timer that nobody listed would stop without a word."""
    loaded = re.findall(r'file: /var/jenkins_home/jobs/([\w-]+)\.groovy', (MAYBELLE / 'configs/jenkins.yml').read_text())
    timed = {n for n in loaded if re.search(r"^\s*cron\('", (MAYBELLE / f'jobs/{n}.groovy').read_text(), re.M)}
    assert 'pickipedia-uptime' in timed
    assert timed - jobs.NOT_OURS == set(jobs.RUNS_WITHIN_HOURS)


@pytest.mark.parametrize('name', sorted(jobs.SAY_THEIR_OWN))
def test_the_uptime_jobs_report(name):
    text = (MAYBELLE / f'jobs/{name}.groovy').read_text()
    assert f'report-alarm.sh {name} "$WORKSPACE/.alarm"' in text and "writeFile file: '.alarm/" in text


@pytest.mark.parametrize('name', ['cron-health', *sorted(jobs.SAY_THEIR_OWN)])
def test_no_check_outlives_a_restart_or_hangs(name):
    options = (MAYBELLE / f'jobs/{name}.groovy').read_text().split('options {', 1)[1].split('}', 1)[0]
    assert 'disableResume()' in options and re.search(r"timeout\(time: \d+, unit: 'MINUTES'\)", options)


def test_a_reader_of_magenta_goes_before_jenkins_and_jenkins_before_a_branch_under_test():
    containers = {}
    for play in yaml.safe_load((MAYBELLE / 'ansible/maybelle.yml').read_text()):
        for task in play.get('tasks', []):
            made = task.get('docker_container') or task.get('community.docker.docker_container')
            if made:
                containers[made['name']] = made
    assert containers['jenkins-branches']['cpu_shares'] < containers['jenkins']['cpu_shares'] < 1024  # Docker's own
