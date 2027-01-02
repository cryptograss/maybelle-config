"""report-alarm.sh: what it posts to magenta when a check changes, against a curl of our own."""

import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / 'report-alarm.sh'


@pytest.fixture
def report(tmp_path):
    status, bin_, posts = tmp_path / 'alarm', tmp_path / 'bin', tmp_path / 'posts'
    status.mkdir()
    bin_.mkdir()
    (bin_ / 'curl').write_text('#!/bin/bash\nwhile [ $# -gt 0 ]; do [ "$1" = --data ] && echo "$2" >> "$POSTS"; shift; done\n'
                               'printf %s "$ANSWER"\n')
    (bin_ / 'curl').chmod(0o755)

    def run(stage, wrote, answer='201', job='cron-health', beats=False):
        """One round in which that stage's file says `wrote`; what was posted, but the beats unless asked for."""
        (status / stage).write_text(wrote)
        posts.write_text('')
        done = subprocess.run(['bash', str(SCRIPT), job, str(status)], capture_output=True, text=True, env={
            **os.environ, 'PATH': f"{bin_}:{os.environ['PATH']}", 'JENKINS_HOME': str(tmp_path), 'MOOD_ALARM_KEY': 'k',
            'BUILD_URL': 'https://jenkins/9/', 'POSTS': str(posts), 'ANSWER': answer})
        assert done.returncode == 0
        said = [json.loads(line) for line in posts.read_text().splitlines()]
        return [p for p in said if (p['state'] == 'beat') is beats]
    return run


def test_posts_only_a_change_with_why(report):
    assert report('hunter disk', '0 ') == []
    assert report('hunter disk', '1 14G free on hunter') == [{
        'job': 'cron-health', 'stage': 'hunter disk', 'state': 'red', 'url': 'https://jenkins/9/',
        'note': '14G free on hunter', 'urgent': False}]
    assert report('hunter disk', '1 13G free on hunter') == []
    assert [p['state'] for p in report('hunter disk', '0 ')] == ['green']


def test_a_stage_that_gives_only_its_code_is_read_as_before(report):
    assert report('githouse', '0') == []
    assert [(p['state'], p['note'], p['urgent']) for p in report('githouse', '255')] == [('red', '', False)]


def test_getting_worse_is_said_once_and_getting_less_bad_is_not(report):
    report('hunter disk', '1 14G free')
    assert [(p['state'], p['urgent']) for p in report('hunter disk', '3 4G free')] == [('red', True)]
    assert report('hunter disk', '1 6G free') == []
    assert report('hunter disk', '3 4G free') == []
    assert [p['state'] for p in report('hunter disk', '0 ')] == ['green']


def test_one_magenta_did_not_take_is_tried_again(report):
    assert len(report('hunter disk', '1 14G free', answer='503')) == 1
    assert len(report('hunter disk', '1 14G free')) == 1


def test_an_empty_file_is_red(report):
    assert [p['state'] for p in report('hunter disk', '')] == ['red']


def test_only_cron_health_beats_and_every_round(report):
    for _ in range(2):
        assert report('githouse', '0', beats=True) == [{'job': 'cron-health', 'state': 'beat'}]
    assert report('PickiPedia', '0', job='pickipedia-uptime', beats=True) == []


def test_an_uptime_job_reports_the_same_way(report):
    assert report('PickiPedia', '0', job='pickipedia-uptime') == []
    [post] = report('PickiPedia', '3 pickipedia.xyz answers HTTP 502', job='pickipedia-uptime')
    assert (post['job'], post['urgent'], post['note']) == ('pickipedia-uptime', True, 'pickipedia.xyz answers HTTP 502')
    assert report('PickiPedia', '3 pickipedia.xyz answers HTTP 502', job='pickipedia-uptime') == []
    assert [p['state'] for p in report('PickiPedia', '0', job='pickipedia-uptime')] == ['green']
