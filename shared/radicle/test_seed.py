"""The seed against the real rad and radicle-node, on a node that connects to nobody. Skipped where they aren't
installed (Jenkins' branches agent can't fetch them), but never as the image is built: SEED_TESTS_NEED_RAD."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import seed

HAVE = bool(shutil.which('rad') and shutil.which('radicle-node'))


def git(*args, cwd=None):
    who = {f'GIT_{w}_{k}': v for w in ('AUTHOR', 'COMMITTER') for k, v in (('NAME', 't'), ('EMAIL', 't@t'))}
    return subprocess.run(['git', *args], cwd=cwd, env={**os.environ, **who}, check=True, capture_output=True,
                          text=True).stdout.strip()


@unittest.skipUnless(HAVE or os.environ.get('SEED_TESTS_NEED_RAD'), 'no rad here')
class SeedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        seed.HOME, seed.GITHOUSE, seed.HOST = self.tmp / 'radicle', self.tmp / 'srv', 'seed.test.invalid'
        seed._said.clear()
        (seed.GITHOUSE / '.radicle').mkdir(parents=True)
        self.source, self.work = seed.GITHOUSE / 'magenta.git', self.tmp / 'work'
        git('init', '--quiet', '--bare', '-b', 'main', str(self.source))
        git('--git-dir', str(self.source), 'config', 'uploadpack.allowReachableSHA1InWant', 'true')
        git('clone', '--quiet', str(self.source), str(self.work))
        # Nobody to dial and nobody's listening: this must never reach the network.
        seed.configure(peers={'type': 'static'}, connect=[], listen=[], externalAddresses=[])
        self.node = subprocess.Popen(['radicle-node', '--log-level', 'error'], env=seed.environment())
        self.addCleanup(self.node.wait)
        self.addCleanup(self.node.terminate)
        time.sleep(1)

    def commit(self, words):
        (self.work / f'{words}.txt').write_text(words)
        git('add', '.', cwd=self.work)
        git('commit', '--quiet', '-m', words, cwd=self.work)
        git('push', '--quiet', '--force', 'origin', 'HEAD:main', cwd=self.work)
        return git('rev-parse', 'HEAD', cwd=self.work)

    def ready(self, commit, **more):
        (seed.GITHOUSE / '.radicle' / 'ready.json').write_text(
            json.dumps({'magenta': {'branch': 'main', **({'commit': commit} if commit else {}), **more}}))

    def on_radicle(self):
        """main as the node's storage has it, which is what it gives to others."""
        rid = seed.rids()['magenta'].removeprefix('rad:')
        return git('--git-dir', str(seed.HOME / 'home' / 'storage' / rid), 'rev-parse', 'refs/heads/main')

    def test_published_once_then_followed(self):
        one = self.commit('one')
        self.ready(one)
        self.assertEqual(seed.publish_all(), 1)
        rid = seed.rids()['magenta']
        self.assertEqual(self.on_radicle(), one)
        self.assertEqual(seed.publish_all(), 0)
        two = self.commit('two')
        self.assertEqual(seed.publish_all(), 0)   # main moved, and githouse hasn't cleared it
        self.assertEqual(self.on_radicle(), one)
        self.ready(two)
        self.assertEqual(seed.publish_all(), 1)
        self.assertEqual((self.on_radicle(), seed.rids()['magenta']), (two, rid))

    def test_held_from_the_start_is_not_published(self):
        self.commit('one')
        self.ready(None, held='a secret')
        self.assertEqual((seed.publish_all(), seed.rids()), (0, {}))

    def test_never_forced(self):
        self.commit('one')
        two = self.commit('two')
        self.ready(two)
        seed.publish_all()
        git('reset', '--quiet', '--hard', 'HEAD~1', cwd=self.work)
        self.ready(self.commit('another two'))
        self.assertEqual(seed.publish_all(), 0)
        self.assertEqual(self.on_radicle(), two)
        self.assertIn('magenta', seed._said)

    def test_a_lost_work_directory_keeps_the_id(self):
        self.ready(self.commit('one'))
        seed.publish_all()
        rid = seed.rids()['magenta']
        shutil.rmtree(seed.HOME / 'work')
        two = self.commit('two')
        self.ready(two)
        self.assertEqual(seed.publish_all(), 1)
        self.assertEqual((self.on_radicle(), seed.rids()['magenta']), (two, rid))

    def test_stopped_before_the_id_was_written_down(self):
        self.ready(self.commit('one'))
        seed.publish_all()
        rid = seed.rids()['magenta']
        (seed.HOME / 'rids.json').unlink()
        git('--git-dir', str(seed.HOME / 'work' / 'magenta.git'), 'update-ref', '-d', 'refs/published/main')
        seed.publish_all()
        self.assertEqual(seed.rids()['magenta'], rid)   # found again, not made a second time

    def test_a_lost_key_is_not_replaced(self):
        key = (seed.HOME / 'home' / 'keys' / 'radicle').read_bytes()
        seed.configure()
        self.assertEqual((seed.HOME / 'home' / 'keys' / 'radicle').read_bytes(), key)
        self.ready(self.commit('one'))
        seed.publish_all()
        (seed.HOME / 'home' / 'keys' / 'radicle').unlink()
        with self.assertRaisesRegex(seed.Failed, 'restore it from the offsite backup'):
            seed.configure()

    def test_nobody_elses_is_seeded(self):
        config = json.loads((seed.HOME / 'home' / 'config.json').read_text())['node']
        self.assertEqual(config['seedingPolicy'], {'default': 'block'})
        self.ready(self.commit('one'))
        seed.publish_all()
        self.assertIn('followed', seed.run('rad', 'inspect', '--policy', seed.rids()['magenta']))


if __name__ == '__main__':
    unittest.main()
