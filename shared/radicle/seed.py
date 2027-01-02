#!/usr/bin/env python3
"""Our Radicle seed, on maybelle: githouse's repositories, on a network nobody owns.

Justin, #radicle (13 Nov 2026): merge to production, run it, promote to main, and only main goes on to
Radicle; read-only, with one key, the node's own. What goes is githouse's decision, not this one's: it writes
.radicle/ready.json (githouse.clear), a branch and a commit per repository, after reading the history for
secrets. Every minute this publishes what's new in it. Anything published is copied to other people's
machines and can't be taken back.

* One container, three processes: radicle-node (8776, the network), radicle-httpd (8080, behind Caddy: the
  explorer's API, and plain `git clone https://<host>/<name>.git`), and this, which starts both and ends if
  either does, so Docker starts them all again.
* The key is made here at the first start and never leaves /radicle/home/keys but in the offsite backup. It
  signs as the only delegate of each repository. Lost with its backup, our repositories need new IDs.
* Nobody else's repositories are seeded (policy: block), and nobody else's branches in ours (scope: followed).
* /radicle/rids.json: {name: repository ID}. A repository is initialised once; after that it's pushed to,
  never forced, and a commit that doesn't follow from the last one is refused and said.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.environ.get('RADICLE_DATA', '/radicle'))
GITHOUSE = Path(os.environ.get('GITHOUSE_ROOT', '/srv/git'))
HOST = os.environ.get('RADICLE_HOST', '')      # the name others reach this by: seed.maybelle.pickipedia.xyz
EVERY = 60
TIMEOUT = 900
DESCRIPTIONS = {   # part of each repository's signed identity, from its first publishing on
    'magenta': 'Moods, memory and the emergents: where cryptograss talks and works together',
    'maybelle-config': "How cryptograss's servers are made, all of it written down",
    'pickipedia': 'PickiPedia, a wiki of traditional music: its extensions, skin and build',
    'pickipedia-mcp': "PickiPedia's MCP server: our fork of ProfessionalWiki's MediaWiki MCP Server",
    'arthel': "justinholmes.com and cryptograss.live. Named for Doc Watson",
    'rabbithole': 'A player that goes down into a recording, to who is playing and when',
    'magentoid': 'Walk the Moods of magenta, and mend what you find there, together',
}


class Failed(Exception):
    pass


def environment():
    return {**os.environ, 'RAD_HOME': str(HOME / 'home'), 'RAD_PASSPHRASE': '', 'HOME': str(HOME),
            'GIT_TERMINAL_PROMPT': '0'}


def run(*args, cwd=None):
    """What a command printed; Failed with the end of what it said."""
    try:
        done = subprocess.run(args, cwd=cwd, env=environment(), stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise Failed(f"{' '.join(args[:3])}: no answer in {TIMEOUT} s") from None
    if done.returncode != 0:
        raise Failed(f"{' '.join(args[:3])}: {(done.stderr + done.stdout).strip()[-400:]}")
    return done.stdout


def log(line):
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {line}", flush=True)


def configure(**node):
    """The node's key, made once, and its settings, written at every start."""
    HOME.mkdir(parents=True, exist_ok=True)
    if not (HOME / 'home' / 'keys' / 'radicle').exists():
        if (HOME / 'rids.json').exists():
            # A new key can't publish to repositories the old one signed. Restoring it is a person's work.
            raise Failed(f"{HOME}/rids.json names repositories but the key that signs them isn't in "
                         f"{HOME}/home/keys: restore it from the offsite backup")
        run('rad', 'auth', '--alias', HOST or 'seed')
        log('made the node its key')
    path = HOME / 'home' / 'config.json'
    config = json.loads(path.read_text())
    config['node'].update({'alias': HOST or 'seed', 'listen': ['0.0.0.0:8776'],
                           'externalAddresses': [f'{HOST}:8776'] if HOST else [],
                           'seedingPolicy': {'default': 'block'}, **node})
    path.write_text(json.dumps(config, indent=2))


def rids():
    try:
        return json.loads((HOME / 'rids.json').read_text())
    except FileNotFoundError:
        return {}


def remember(name, rid):
    path = HOME / 'rids.json'
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps({**rids(), name: rid}, indent=1, sort_keys=True))
    temp.replace(path)


def publish(name, branch, commit):
    """This commit as the repository's branch on Radicle. True if that was news."""
    source, work = GITHOUSE / f'{name}.git', HOME / 'work' / f'{name}.git'
    rid = rids().get(name)
    if not (work / 'HEAD').exists():
        run('git', 'init', '--quiet', '--bare', '-b', branch, str(work))
    git = ('git', '--git-dir', str(work))
    there = subprocess.run([*git, 'rev-parse', '--verify', '--quiet', f'refs/published/{branch}'],
                           capture_output=True, text=True).stdout.strip()
    if rid and there == commit:
        return False
    # By the commit githouse cleared, never by the branch's name: main may have moved on since.
    run(*git, 'fetch', '--quiet', '--no-tags', f'file://{source}', commit)
    run(*git, 'update-ref', f'refs/heads/{branch}', commit)
    linked = 'rad' in run(*git, 'remote').split()
    if not rid and linked:   # stopped between making it and writing it down
        rid = run('rad', 'inspect', '--rid', cwd=work).strip()
        remember(name, rid)
    if not rid:
        run('rad', 'init', str(work), '--name', name, '--description', DESCRIPTIONS.get(name, name),
            '--default-branch', branch, '--public', '--scope', 'followed', '--no-confirm')
        rid = run('rad', 'inspect', '--rid', cwd=work).strip()
        remember(name, rid)
        log(f'{name}: on Radicle as {rid}, {branch} at {commit[:8]}')
    else:
        if not linked:       # a work directory made again beside storage that has it
            run('rad', 'init', str(work), '--existing', rid, '--no-confirm')
        run(*git, 'push', '--quiet', 'rad', f'{commit}:refs/heads/{branch}')   # no +: never forced
        log(f'{name}: {branch} at {commit[:8]}')
    run(*git, 'update-ref', f'refs/published/{branch}', commit)
    return True


_said = {}


def publish_all():
    """What githouse has cleared, each repository on its own: one that fails doesn't stop the rest."""
    try:
        ready = json.loads((GITHOUSE / '.radicle' / 'ready.json').read_text())
    except (OSError, ValueError):
        return 0
    news = 0
    for name, what in sorted(ready.items()):
        if not what.get('commit'):
            continue
        try:
            news += publish(name, what['branch'], what['commit'])
            _said.pop(name, None)
        except Failed as e:
            if _said.get(name) != str(e):  # once, not every minute
                log(f'{name}: not published: {e}')
            _said[name] = str(e)
    return news


def httpd():
    """radicle-httpd, each repository under its own name too: https://<host>/magenta.git"""
    aliases = [word for name, rid in sorted(rids().items()) for word in ('--alias', name, rid)]
    return subprocess.Popen(['radicle-httpd', '--listen', '0.0.0.0:8080', *aliases], env=environment())


def main():
    configure()
    node = subprocess.Popen(['radicle-node', '--force'], env=environment())   # --force: a socket left by the last one
    time.sleep(3)
    named, web = rids(), httpd()
    while True:
        publish_all()
        if rids() != named:   # a new repository: its name needs httpd started again
            web.terminate()
            web.wait()
            named, web = rids(), httpd()
        for _ in range(EVERY):
            for what, process in (('radicle-node', node), ('radicle-httpd', web)):
                if process.poll() is not None:
                    log(f'{what} ended ({process.returncode}); ending, to be started again')
                    return 1
            time.sleep(1)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Failed as e:
        log(str(e))
        sys.exit(1)
