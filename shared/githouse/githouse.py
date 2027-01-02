#!/usr/bin/env python3
"""githouse: our canonical copies of the repositories, on maybelle, at /srv/git.

The ramp, Phase 1 (Justin, re and magent in #ramp, 30 Oct - 6 Nov 2026;
the plan: Cryptograss:Moods/ramp/Plan, section 3). maybelle is the
integrator: the copy deploys come from lives there, not on hunter, which is
meant to be cheap to lose.

* A bare repository per repository we work on, /srv/git/<name>.git.
* The deploy branches -- main, master, production, release/* -- are
  githouse's since the flip (10 Nov 2026; Plan, section 6): they move only by
  a signed merge here, and GitHub is a mirror they're pushed to. Every 60
  seconds, the repositories staggered across the minute, githouse looks at
  GitHub's (kept as refs/github/<branch>): behind ours, it's sent ours again
  (never forced); ahead of ours or apart from it, someone pushed or merged
  there, around githouse, and it's not taken: it's logged and written to
  github.json, and only root takes it (`githouse adopt <repo> <branch>`, on
  maybelle). A new githouse takes GitHub's deploy branches once; after
  that, a deploy branch's name new on GitHub is said, not taken (adopt). Nobody pushes them here. Pull
  requests' heads are still GitHub's, fetched and pruned to match.
* Everyone else's branches are their own: re pushes re/*, magent magent/*,
  over ssh as the git user (maybelle's private network; its public address too, with githouse_public,
  since 11 Nov), and people by their inventory keys (githouse_people). Each key's
  forced command names who it is (`githouse auth <name>`), and the hook lets
  that name push <name>/* and nothing else: no other branches, no tags. The
  fetch never touches these, so a push can't be clobbered by a fetch in
  flight, and nothing deletes them on its own.
* Keys come from the emergents' containers on hunter, which make their own
  (Justin, 1 Nov: not a vault secret). The public halves are pulled from
  hunter into /etc/githouse/keys/<container>/<name>.pub; pushers.json, from
  maybelle's inventory, says which names each container may vouch for, and
  that is the only trust anchor: hunter is a relay. One key per name; a
  missing file skips the name; nothing is carried forward. hunter's own
  mirror key is fetch-only (`auth --fetch-only`): hunter can't mint itself a
  pushable identity.
* A branch's name is used once. A mergeable is called <repo>:<branch>
  (maybelle-config:re/fix-mtime-guard) for its whole life; when it merges its
  ref moves to refs/merged/<branch>, when its owner deletes it, or a merger
  closes it by a signed close order (the merge sheet's Close), to
  refs/closed/<branch>, and a push creating either name again is refused,
  with the next free one offered. Merged means: its tip is in a deploy
  branch's history but not on that branch's own line (first parents) -- a
  merge commit brought it in. A branch just cut from main, with nothing on
  it yet, isn't merged. (Squash and rebase merges break this: merge commits
  only, on every repository here.)
* What's pushed here goes on to GitHub (post-receive) with the deploy key,
  so pull requests and Jenkins keep working; a forward that fails is
  logged, never retried by deleting anything.
* branches.json, beside the repositories: every repository's branches, live,
  merged and closed, for magenta's autocomplete (memory-lane serves it).
* `githouse merge`, on maybelle: a merge without a pull request, ordered by a person and signed with
  their SSH key (Cryptograss:Moods/ramp/Plan, section 8; re's review, 7 Nov). The order names the
  repository, the branch, its head commit and the branch it goes into, with a nonce and an expiry; it
  is signed with `ssh-keygen -Y sign -n magenta-merge`, and githouse checks the signature itself against
  /etc/githouse/merge_signers, which ansible writes with only the people who may merge. memory-lane
  is never in the path. The merge is `--no-ff` of exactly that commit onto githouse's own branch, then
  pushed on to GitHub (a push that fails is sent again each minute; the merge stands here), and each
  order and what came of it are kept in /srv/git/.merges, its nonce spent whether it merged or not.
  Orders arrive by mail: memory-lane keeps them, unread, and githouse fetches them every few seconds and
  checks each itself (8 Nov: only Justin has ssh to maybelle). Brakes stop it (section 10): root's freeze (/etc/githouse/frozen), AZ5, or a ban on the signer, the
  last two asked of memory-lane at every order. Its answer can only stop a merge; no answer stops it too.
* Promotion (Justin, #ramp, 11 Nov): machines run production; main is the primary branch, never
  forced, brought up to production by a person when things are stable. A signed order with
  `branch: production` and `into: main` does it (the ramp's button), or root on maybelle, by hand:
  `docker exec -u git githouse githouse promote <repo>`. A fast-forward where main is behind; where main
  has commits of its own, production takes them in first (a merge that changes none of its files) and main
  fast-forwards to that. Nothing is forced, and main stays an ancestor of production from then on.
* Every repository runs production (Justin, #radicle, 13 Nov: merge to production, run it, promote to main).
  A repository with a primary branch (main, or master where it has no main: pickipedia-mcp) and no
  production gets one, at the primary's own commit: nothing in it that wasn't merged already. Its primary is
  what a promotion goes into, and the one branch that goes on to Radicle (clear, below).
* A push that carries a secret is refused, before anything else holds a copy (Skyler and Justin, #ramp,
  10 Nov; re's design): any value from the vault, exactly, as the scrubber has them (/etc/githouse/
  secret-hashes.json: SHA-256 of each, never the values), in any line a commit adds, merges included, or
  in its message; or anything shaped like a private key or a known service's token. A line ending 'githouse: not a secret' passes the shapes
  (a redaction test needs them), never the vault's values. `githouse scan` looks through all of history.
* After a push reaches GitHub, Jenkins' branch-tests job tests exactly that commit, on an agent with no
  secrets (Plan, section 11): /etc/githouse/jenkins.json says where, jenkins_reporter as whom.
* `githouse mirror`, on hunter: a read-only copy of all of it, fetched from
  maybelle every minute and mounted into every container, so clones are
  instant. Nothing on it needs backing up.

One file, so it can be tested against real repositories (test_githouse.py).
"""

import fnmatch
import json
import os
import re
import subprocess
import sys
import hashlib
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get('GITHOUSE_ROOT', '/srv/git'))
ETC = Path(os.environ.get('GITHOUSE_ETC', '/etc/githouse'))
OWNED = ('main', 'master', 'production', 'release/*')  # the deploy branches: githouse's since the flip
# Promotion (Justin, #ramp, 11 Nov): machines run production; main is the primary branch, never forced, brought up
# to production by a person when things are stable. The one deploy branch that goes into another.
PROMOTES = {'production': ('main', 'master')}  # into the repository's primary: main, or master where it has no main


def primary(heads):
    """The primary branch among a repository's heads: main, or master where there's no main; None if neither."""
    return next((b for b in PROMOTES['production'] if b in heads), None)
NAME = re.compile(r'[a-z][a-z0-9-]{0,31}')
BRANCH = re.compile(r'[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*')
PUBKEY = re.compile(r'^(sk-)?(ssh-ed25519|ecdsa-sha2-nistp\d+|ssh-rsa)(@openssh\.com)? [A-Za-z0-9+/=]+( \S+)?$')
ZERO = '0' * 40
# What a refused push is told to read (Justin, #ops, 14 Dec 2026: "Can the pre-receive hook link to a doc explaining?").
HELP = 'https://pickipedia.xyz/wiki/Cryptograss:Githouse'
EVERY = 60  # seconds between fetches of any one repository
GIT_TIMEOUT = 120  # seconds before a hung git/ssh child is killed instead of wedging a loop or hook


def git(repo, *args, check=True, env=None, timeout=GIT_TIMEOUT):
    """Its output; on failure, raise -- or, with check=False, None."""
    try:
        done = subprocess.run(['git', '--git-dir', str(repo), *args], capture_output=True, text=True,
                              env={**os.environ, **(env or {})}, timeout=timeout)
    except subprocess.TimeoutExpired:
        if check:
            raise RuntimeError(f"git {' '.join(args)}: timed out after {timeout}s") from None
        return None
    if done.returncode != 0:
        if check:
            raise RuntimeError(f"git {' '.join(args)}: {done.stderr.strip()}")
        return None
    return done.stdout


def _push_github(repo, *specs, timeout=GIT_TIMEOUT):
    """(ok, detail) of pushing specs to github, bounded by timeout."""
    try:
        done = subprocess.run(['git', '--git-dir', str(repo), 'push', '--quiet', 'github', *specs],
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f'timed out after {timeout}s'
    return done.returncode == 0, done.stderr.strip()


def ssh_with(key):
    """GIT_SSH_COMMAND for a key kept beside the repositories (the deploy key, or the mirror's)."""
    return (f"ssh -i {key} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new "
            f"-o UserKnownHostsFile={ROOT / '.known_hosts'} "
            f"-o ConnectTimeout=15 -o ServerAliveInterval=15 -o ServerAliveCountMax=2")


def owned(branch):
    """Whether a branch is a deploy branch (moved only by a merge here, never pushed here)."""
    return any(fnmatch.fnmatchcase(branch, pattern) for pattern in OWNED)


def refs(repo, prefix):
    """{name: sha} of the refs under prefix (refs/heads/, refs/merged/ ...), names without it."""
    out = git(repo, 'for-each-ref', '--format=%(objectname) %(refname)', prefix)
    return {line.split(' ', 1)[1][len(prefix):]: line.split(' ', 1)[0] for line in out.splitlines() if line}


def retired(repo, branch):
    """'merged' or 'closed' if the name was used already, or None."""
    for kind in ('merged', 'closed'):
        if (git(repo, 'rev-parse', '--verify', '--quiet', f'refs/{kind}/{branch}', check=False) or '').strip():
            return kind
    return None


def next_free(repo, branch):
    n = 2
    while retired(repo, f'{branch}-{n}') or (git(repo, 'rev-parse', '--verify', '--quiet',
                                                  f'refs/heads/{branch}-{n}', check=False) or '').strip():
        n += 1
    return f'{branch}-{n}'


# --- who's pushing ----------------------------------------------------------------

_COMMAND = re.compile(r"^git[ -](upload-pack|receive-pack) '?/?([A-Za-z0-9._-]+?)(?:\.git)?/?'?$")


def auth(user, command, fetch_only=False):
    """The forced command: (program, repository path) for a key's ssh command, or raise."""
    if not NAME.fullmatch(user or ''):
        raise PermissionError('this key names nobody')
    found = _COMMAND.match((command or '').strip())
    if not found:
        raise PermissionError('only git fetch and git push here')
    if fetch_only and found.group(1) != 'upload-pack':
        raise PermissionError(f'{user} fetches only')
    repo = ROOT / f'{found.group(2)}.git'
    if repo.resolve().parent != ROOT.resolve() or not (repo / 'HEAD').exists():
        raise PermissionError(f'no repository {found.group(2)} here')
    return f'git-{found.group(1)}', repo


def check(repo, user, updates):
    """What's refused in a push: [message], empty if it's all accepted."""
    refused = []
    for old, new, ref in updates:
        if not ref.startswith('refs/heads/'):
            refused.append(f'{ref}: only branches are pushed here (no tags)')
            continue
        branch = ref[len('refs/heads/'):]
        if owned(branch):
            refused.append(f'{branch}: a deploy branch, moved only by a merge here; '
                           f'push {user}/<name> and merge it from its pill')
            continue
        if not branch.startswith(f'{user}/') or not BRANCH.fullmatch(branch):
            mine = f'{user}/{branch.rsplit("/", 1)[-1]}' if BRANCH.fullmatch(branch) else f'{user}/<name>'
            refused.append(f'{branch}: {user} pushes {user}/<name> branches only '
                           f'(git push <remote> HEAD:{mine})')
            continue
        if old == ZERO and new != ZERO:
            kind = retired(repo, branch)
            if kind:
                refused.append(f'{branch}: that name was used already ({kind}); try {next_free(repo, branch)}')
    return refused


def after(repo, user, updates, forward=None):
    """What a push leaves to do: a deleted branch's name kept as closed, and the push sent on to GitHub."""
    for old, new, ref in updates:
        branch = ref[len('refs/heads/'):]
        if new == ZERO and old != ZERO:
            git(repo, 'update-ref', f'refs/closed/{branch}', old)
    if forward is None:
        forward = bool((git(repo, 'config', '--get', 'githouse.forward', check=False) or '').strip())
    if forward:
        specs = [f':{ref}' if new == ZERO else f'+{ref}:{ref}' for old, new, ref in updates]
        ok, err = _push_github(repo, *specs)
        if not ok:
            log(f'{repo.name}: forwarding {user}\'s push to GitHub failed: {err}')
        else:  # on GitHub now, where the branches agent clones from: test what was pushed
            for old, new, ref in updates:
                branch = ref[len('refs/heads/'):]
                if new != ZERO and ref.startswith('refs/heads/') and not owned(branch):
                    test_branch(repo.name[:-len('.git')], branch, new)
    publish()


# --- secrets: refused at the door ---------------------------------------------------------------
# Every push comes here first; within a minute hunter's mirror (every container) and GitHub (everyone) have
# it, and a secret can't be taken back from either. So it's refused here, in pre-receive.

SECRETS_FILE = 'secret-hashes.json'   # /etc/githouse: SHA-256 of the vault's values and their lengths, never the values
SECRET_MIN = 12                        # shorter values ("admin", a port) are everywhere in code
NOT_A_SECRET = 'githouse: not a secret'
SHAPES = {
    'a private key': re.compile(r'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY(?: BLOCK)?-----'),
    'an AWS access key': re.compile(r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b'),
    'a GitHub token': re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b'),
    'an Anthropic key': re.compile(r'\bsk-ant-[A-Za-z0-9_-]{20,}'),
    'an OpenAI key': re.compile(r'\bsk-(?:proj-)?[A-Za-z0-9]{32,}\b'),
    'a Slack token': re.compile(r'\bxox[abposr]-[A-Za-z0-9-]{10,}'),
    'a Google API key': re.compile(r'\bAIza[0-9A-Za-z_-]{35}\b'),
    'a Stripe live key': re.compile(r'\b[sr]k_live_[0-9A-Za-z]{20,}'),
    'a JWT (Pinata\'s keys are these)': re.compile(r'\beyJhbGciOi[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}'),
}


def _needle(value):
    """What's looked for of a vault value: the value, or, of many lines (a key file), its longest line."""
    return max(value.strip().splitlines() or [''], key=len).strip()


def hash_secrets(values):
    """The file the playbook writes from the scrubber's list: SHA-256 of each value worth looking for, and
    the lengths there are. githouse never holds the values (re, #ramp, 10 Nov: a bug in the git user's
    forced command then leaks no vault)."""
    needles = {_needle(v) for v in values if isinstance(v, str)}
    needles = {n for n in needles if len(n) >= SECRET_MIN}
    return {'sha256': sorted(hashlib.sha256(n.encode()).hexdigest() for n in needles),
            'lengths': sorted({len(n) for n in needles})}


def secret_hashes(etc=None):
    """(lengths, hashes) from /etc/githouse; ((), set()) if it isn't there yet (a fresh githouse)."""
    try:
        found = json.loads((Path(etc or ETC) / SECRETS_FILE).read_text())
        return tuple(sorted(int(n) for n in found['lengths'])), set(found['sha256'])
    except (OSError, ValueError, KeyError, TypeError):
        return (), set()


_PRINTABLE = re.compile(r'[\x20-\x7e]+')   # a vault value is printable ASCII: where to look for one at all
_ALNUM = re.compile(r'[^\W_]')


def _vault_value_in(line, vault):
    """The length of a vault value in this line, or None. Each stretch that starts and ends where a word
    does (not inside one), or starts right after a word's 0x (a hex key pasted as 0x<key>, re), of a length
    some value has, is hashed and looked up. Only within runs of printable ASCII: a binary's --text diff is
    mostly not, and hashing every stretch of it took the scan hours (11 Nov)."""
    lengths, hashes = vault
    if not hashes or not lengths:
        return None
    shortest, n = lengths[0], len(line)
    for run in _PRINTABLE.finditer(line):
        a, b = run.span()
        if b - a < shortest:
            continue
        for i in range(a, b - shortest + 1):
            if i and line[i - 1].isalnum() and not (line[i - 2:i] in ('0x', '0X') and (i == 2 or not line[i - 3].isalnum())):
                continue
            for length in lengths:
                j = i + length
                if j > b:
                    break
                if j < n and line[j].isalnum():
                    continue
                if hashlib.sha256(line[i:j].encode()).hexdigest() in hashes:
                    return length
    return None


def secret_in(line, vault):
    """What secret this line carries, said without it ('a value from the vault, 40 characters'), or None."""
    length = _vault_value_in(line, vault)
    if length:
        return f'a value from the vault, {length} characters'
    if NOT_A_SECRET in line:
        return None
    for name, shape in SHAPES.items():
        if shape.search(line):
            return name
    return None


def _git_text(repo, *args):
    """git's output as text, whatever bytes a file held (--text diffs of binaries)."""
    done = subprocess.run(['git', '--git-dir', str(repo), *args], capture_output=True)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout.decode('utf-8', 'replace')


def _git_lines(repo, *args):
    """git's output a line at a time, as text, never all of it at once. arthel's whole history as diffs is
    600 MB; held whole, then decoded and split, it outgrew githouse's 512 MB and the kernel killed the scan
    before it printed a line (Justin's empty scan on maybelle, 11 Nov)."""
    with tempfile.TemporaryFile() as errors:
        git_log = subprocess.Popen(['git', '--git-dir', str(repo), *args], stdout=subprocess.PIPE, stderr=errors)
        try:
            for raw in git_log.stdout:
                yield raw.rstrip(b'\n').decode('utf-8', 'replace')
        finally:
            git_log.stdout.close()
            if git_log.wait() > 0:  # not a signal: a pipe we closed early ends git with SIGPIPE
                errors.seek(0)
                raise RuntimeError(f"git {' '.join(args)}: {errors.read().decode('utf-8', 'replace').strip()}")


def secrets_in(repo, revs, vault):
    """[(commit, where, what)] in the commits revs name: every line of every message, in a pass of its own;
    and every line of every diff but removals, headers too (a file's name), binaries as text (--text), a
    merge by what its resolution added (--remerge-diff: not what it brought in, which was checked as its own
    commits). re's review, 10 Nov: seven ways planted, each a test.
    Not covered, on purpose: a NUL byte in a hand-made commit object hides the rest of its message from git
    log itself. Only someone hiding a secret on purpose gets there, and they could as well base64 it; this
    check is for accidents (re)."""
    found = []
    for record in _git_text(repo, 'log', '--format=%H%x00%B%x00', *revs).split('\x00\n'):
        if '\x00' not in record:
            continue
        commit, message = record.split('\x00', 1)
        for line in message.split('\n'):
            what = secret_in(line, vault)
            if what:
                found.append((commit.strip(), 'its message', what))
    commit = where = ''
    in_header = False
    for line in _git_lines(repo, 'log', '-p', '-U0', '--text', '--remerge-diff', '--no-color', '--no-ext-diff',
                           '--no-textconv', '--format=commit %H', *revs):
        if line.startswith('commit ') and SHA.fullmatch(line[7:]):
            commit, where, in_header = line[7:], '', False
            continue
        if line.startswith('diff --git ') or line.startswith('diff --cc ') or line.startswith('remerge '):
            in_header = True
            where = line
        elif in_header and line.startswith('+++ '):
            where = line[6:] if line.startswith('+++ b/') else line[4:]
        if line.startswith('@@'):
            in_header = False
            line = line.split('@@', 2)[1] if line.count('@@') >= 2 else line  # not the context after: the old file's
        elif line.startswith('-') and not in_header:
            continue  # a removal
        elif line.startswith('--- ') and in_header:
            continue  # the old file's name
        what = secret_in(line[1:] if line.startswith('+') and not in_header else line, vault)
        if what:
            # Said without the secret: a path that holds one is "a file's name".
            found.append((commit, "a file's name" if secret_in(where, vault) else where, what))
    return found


def check_secrets(repo, updates, etc=None):
    """What's refused in a push for a secret it carries: [message]. Only commits new to githouse: a secret
    already in history (found by scan, rotated by a person) doesn't stop every push after it."""
    vault, refused = secret_hashes(etc), []
    for old, new, ref in updates:
        if new == ZERO:
            continue
        # --remerge-diff reworks a merge of two; an octopus's own lines would go unseen (re). githouse makes
        # only --no-ff merges of two, so nobody needs to push one: merge one branch at a time.
        for octopus in (git(repo, 'rev-list', '--min-parents=3', new, '--not', '--all') or '').split():
            refused.append(f'{octopus[:8]}: a merge of more than two parents, which githouse can\'t check for '
                           f'secrets. Merge one branch at a time, and push again')
        for commit, where, what in secrets_in(repo, [new, '--not', '--all'], vault):
            line = f'{commit[:8]} {where}: {what}. Take it out of the commit (amend or rebase) and push again'
            if not what.startswith('a value from the vault'):
                line += f"; if it isn't a secret (a test's fake), end its line with '{NOT_A_SECRET}'"
            if line not in refused:
                refused.append(line)
    return refused


def scan(repo, etc=None):
    """All of a repository's history, every ref: [(commit, where, what)]. For root, once, and after a leak."""
    return secrets_in(repo, ['--all'], secret_hashes(etc))


# --- what may go on to Radicle (Justin, #radicle, 13 Nov) -------------------------------------------------
# Radicle copies what it's given to other people's machines, and nobody can take it back. So one branch of a
# repository goes, its primary, and only once it is what a promotion made it: in production's history (merged to
# production, run, promoted). And its history is read for secrets first, all of it the first time, since most
# of it is older than the check at the door. What passes is written to .radicle/ready.json, which the seed
# (shared/radicle/seed.py) publishes from; the seed decides nothing, and githouse holds no Radicle key.

CLEARED = 'refs/cleared/'   # refs/cleared/<primary>: how far that branch has been read and passed
RADICLE_EVERY = 60
# Commits whose secret-shaped lines a person has looked at and found to be fakes, by full hash. Shapes only: a
# value from the vault is never excused. magenta's, read 2 Jan 2027 (magent): five made-up keys, in tests and in
# a how-to ("ghp_xxxx...").
REVIEWED = {
    '1eae1c80f55bf916e4a3b9e1671a8475e20b4450', '282699aa7df8c97a34168e6a9c8de9bfd85e4e3c',
    '52a4775f3aaa4dacab2cb2e9c15d40e2e655a67e', 'e64a86f7e8a06152013b49122031db43b62ac42a',
    '655091a278d4799394dfdc60c1fa4b69a803302f', '7040618ebe8a773af634daacede5517e5e11f054',
}


def clear(repo, previous=None, etc=None):
    """{'branch', 'commit'} of what may go to Radicle, and 'held' (why it's not further along), or {}. previous is
    the last answer: a history that was held for a secret isn't read again until it, the vault or REVIEWED changes."""
    heads = refs(repo, 'refs/heads/')
    branch = primary(heads)
    if branch is None or 'production' not in heads:
        return {}
    tip, before = heads[branch], refs(repo, CLEARED).get(branch)
    answer = {'branch': branch, 'commit': before} if before else {}
    if tip == before:
        return answer
    if not _ancestor(repo, tip, heads['production']):
        return {**answer, 'held': f'{branch} has commits production hasn\'t: it goes when production is promoted'}
    vault = secret_hashes(etc)
    if not vault[1]:
        return {**answer, 'held': f'no {SECRETS_FILE} here yet, so a value from the vault would go unseen'}
    read = hashlib.sha256('\n'.join([tip, *sorted(vault[1]), *sorted(REVIEWED)]).encode()).hexdigest()[:16]
    if previous and previous.get('read') == read:
        return previous
    found = [(commit, where, what) for commit, where, what in
             secrets_in(repo, [tip, *([f'^{before}'] if before else [])], vault)
             if what.startswith('a value from the vault') or commit not in REVIEWED]
    if found:
        commit, where, what = found[0]
        more = f', and {len(found) - 1} more' if len(found) > 1 else ''
        return {**answer, 'held': f'{commit[:8]} {where}: {what}{more} (githouse scan {repo.name[:-4]} lists them)',
                'read': read}
    git(repo, 'update-ref', f'{CLEARED}{branch}', tip)
    return {'branch': branch, 'commit': tip}


def clear_all():
    """.radicle/ready.json: {repo: clear()}. Its own directory, so the seed can be given that and not our keys."""
    path = ROOT / '.radicle' / 'ready.json'
    path.parent.mkdir(exist_ok=True)
    try:
        before = json.loads(path.read_text())
    except (OSError, ValueError):
        before = {}
    ready = dict(before)
    for repo in sorted(ROOT.glob('*.git')):
        name = repo.name[:-4]
        try:
            ready[name] = clear(repo, before.get(name))
        except RuntimeError as e:  # as it was: what was cleared still is
            log(f'{repo.name}: Radicle: {e}')
            continue
        if ready[name] != before.get(name):
            said = ready[name]
            log(f"{repo.name}: Radicle: " + (said.get('held') or f"{said.get('branch')} cleared at "
                                             f"{(said.get('commit') or 'nothing')[:8]}"))
        temp = path.with_suffix('.tmp')  # after each: arthel's first reading takes minutes, and the others needn't wait
        temp.write_text(json.dumps(ready, indent=1, sort_keys=True))
        temp.chmod(0o644)
        temp.replace(path)


def radicle_loop():
    """In a process of its own, at the lowest priority: a first reading is minutes of hashing, and merges are
    answered by this one."""
    while True:
        done = subprocess.run(['nice', '-n', '19', sys.executable, str(Path(__file__).resolve()), 'clear'],
                              capture_output=True, text=True)
        if done.returncode != 0:
            log(f'Radicle: {done.stderr.strip()[-300:]}')
        time.sleep(RADICLE_EVERY)


# --- branch tests on Jenkins (Plan, section 11) ----------------------------------------------------------
# After a push reaches GitHub, Jenkins' branch-tests job is asked to test exactly that commit, on the
# `branches` agent. As the reporter, who may only read and start builds; its password in /etc/githouse,
# since a hook runs under sshd's forced command with none of the container's environment (re, 6 Nov).

def test_branch(repo, branch, commit, etc=None):
    """Ask Jenkins to test this commit; True if it took the request. Never raises: a push mustn't fail on it."""
    import http.cookiejar
    etc = Path(etc or ETC)
    try:
        jenkins = json.loads((etc / 'jenkins.json').read_text())
        password = (etc / 'jenkins_reporter').read_text().strip()
    except (OSError, ValueError):
        return False  # not set up here: nothing to ask
    base, user = jenkins['url'].rstrip('/'), jenkins.get('user', 'reporter')
    import base64
    auth = 'Basic ' + base64.b64encode(f'{user}:{password}'.encode()).decode()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    try:
        # Jenkins wants a crumb with a password, tied to the session the cookie carries.
        asked = urllib.request.Request(f'{base}/crumbIssuer/api/json', headers={'Authorization': auth})
        with opener.open(asked, timeout=10) as answer:
            crumb = json.loads(answer.read())
        query = urllib.parse.urlencode({'REPO': repo, 'BRANCH': branch, 'COMMIT': commit})
        build = urllib.request.Request(f'{base}/job/branch-tests/buildWithParameters?{query}', data=b'', method='POST',
                                       headers={'Authorization': auth, crumb['crumbRequestField']: crumb['crumb']})
        with opener.open(build, timeout=10):
            return True
    except Exception as e:
        log(f'{repo}:{branch}: Jenkins didn\'t take the branch test ({e})')
        return False


def authorized_keys(keys_dir, pushers, people=None):
    """sshd's authorized_keys from the relayed public keys: for each container pushers.json names,
    each name it may vouch for whose <name>.pub is there and is one key. A key may only run
    `githouse auth <name>` (fetch-only where pushers.json says so): no shell, no forwarding.
    And people, by the key hunter's inventory knows each by (people.json, {name: key}, for the names
    githouse_people lists): from a laptop, through maybelle (Justin, #ramp, 11 Nov: "add the githouse remote to
    my local repos"). A person pushes <name>/* as an emergent does, and merges only by a signed order."""
    lines = []
    for container, given in sorted(pushers.items()):
        names = given.get('names', []) if isinstance(given, dict) else given
        fetch_only = isinstance(given, dict) and given.get('fetch_only', False)
        for name in names:
            if not NAME.fullmatch(str(name)):
                continue
            path = Path(keys_dir) / str(container) / f'{name}.pub'
            if not path.is_file():
                continue
            key = path.read_text().strip()
            if '\n' in key or not PUBKEY.match(key):
                log(f'{container}/{name}.pub is not one public key; skipped')
                continue
            flag = ' --fetch-only' if fetch_only else ''
            lines.append(f'command="{sys.executable} {Path(__file__).resolve()} auth{flag} {name}",restrict {key}')
    vouched = {line.rsplit(' auth', 1)[1].split('"', 1)[0].split()[-1] for line in lines}
    for name, key in sorted((people or {}).items()):
        key = str(key or '').strip()
        if not NAME.fullmatch(str(name)) or name in vouched:
            log(f'people.json: {name!r} is not a name, or a container vouches for it already; skipped')
            continue
        if '\n' in key or not PUBKEY.match(key):
            log(f'people.json: {name} has not one public key; skipped')
            continue
        lines.append(f'command="{sys.executable} {Path(__file__).resolve()} auth {name}",restrict {key}')
    return '\n'.join(lines) + ('\n' if lines else '')


def write_authorized_keys():
    """The keys as relayed now, to the file sshd reads. Nothing kept from before."""
    pushers_file = ETC / 'pushers.json'
    pushers = json.loads(pushers_file.read_text()) if pushers_file.exists() else {}
    people_file = ETC / 'people.json'
    people = json.loads(people_file.read_text()) if people_file.exists() else {}
    text = authorized_keys(ETC / 'keys', pushers, people)
    path = ROOT / '.authorized_keys'
    if not path.exists() or path.read_text() != text:
        temp = path.with_suffix('.tmp')
        temp.write_text(text)
        temp.chmod(0o644)
        temp.replace(path)
        log(f'authorized_keys: {text.count(chr(10))} key(s)')


# --- GitHub's branches -------------------------------------------------------------

def fetch(repo):
    """Pull requests' heads, as GitHub has them now, and GitHub's deploy branches, as refs/github/<branch>;
    then each deploy branch squared with GitHub's (reconcile), and what merged retired. True if anything
    changed here."""
    listed = git(repo, 'ls-remote', 'github', 'refs/heads/*', 'refs/pull/*/head')
    there, source = {}, {}
    for line in listed.splitlines():
        sha, ref = line.split('\t', 1)
        if ref.startswith('refs/pull/'):
            there[ref], source[ref] = sha, ref
        elif owned(ref[len('refs/heads/'):]):
            mine = 'refs/github/' + ref[len('refs/heads/'):]
            there[mine], source[mine] = sha, ref
    here = {f'refs/github/{b}': s for b, s in refs(repo, 'refs/github/').items()}
    here.update({f'refs/pull/{n}': s for n, s in refs(repo, 'refs/pull/').items()})
    fetched = there != here
    if fetched:
        wanted = [f'+{source[ref]}:{ref}' for ref, sha in there.items() if here.get(ref) != sha]
        for start in range(0, len(wanted), 200):
            git(repo, 'fetch', '--quiet', '--no-tags', 'github', *wanted[start:start + 200])
        for ref in set(here) - set(there):  # gone from GitHub: GitHub's view of it goes too, nothing of ours
            git(repo, 'update-ref', '-d', ref)
    made = ensure_production(repo)
    taken = reconcile(repo) or made
    # A clone checks out the default branch GitHub names, if it's one of ours.
    default = re.search(r'^ref: refs/heads/(\S+)\tHEAD$', git(repo, 'ls-remote', '--symref', 'github', 'HEAD'), re.M)
    if default and owned(default.group(1)) and default.group(1) in refs(repo, 'refs/heads/'):
        git(repo, 'symbolic-ref', 'HEAD', f'refs/heads/{default.group(1)}')
    if fetched or taken:
        retire(repo)
    publish()
    return fetched or taken


def ensure_production(repo):
    """Every repository runs production (Justin, #radicle, 13 Nov): one with a primary branch and no production
    gets it, at the primary's commit, so it holds nothing that wasn't merged. reconcile sends it to GitHub after.
    A new githouse, with no deploy branch yet, takes GitHub's first. True if production was made."""
    heads = refs(repo, 'refs/heads/')
    base = primary(heads)
    if 'production' in heads or base is None:
        return False
    if git(repo, 'update-ref', 'refs/heads/production', heads[base], ZERO, check=False) is None:
        return False
    log(f'{repo.name}: production made at {base}\'s {heads[base][:8]}: every repository runs production')
    return True


# Where GitHub's deploy branches differ from githouse's and stay that way: {repo: {branch: {...}}}, written to
# github.json for memory-lane; and what's been logged already, so a standing difference is said once.
DIFFERS = {}
_SAID = {}


def reconcile(repo):
    """Each deploy branch, githouse's against GitHub's (refs/github/), after the flip (Plan, section 6):
    * the same: nothing.
    * GitHub's behind ours, or gone: ours is pushed to it, never forced (a forward that failed, sent again).
    * GitHub's ahead of ours, or apart: pushed or merged on GitHub, around githouse. Not taken, not
      overwritten: logged once, and in github.json, for a person to look at; root takes it with adopt.
    * none here yet: taken from GitHub only if githouse has no deploy branch in this repository at all (a new
      githouse); a new name made on GitHub (a release/*) is said, like ahead, and root adopts it.
    True if a branch here changed."""
    ours = {b: s for b, s in refs(repo, 'refs/heads/').items() if owned(b)}
    theirs = refs(repo, 'refs/github/')
    differs, changed = {}, False
    for branch in sorted(set(ours) | set(theirs)):
        mine, gh = ours.get(branch), theirs.get(branch)
        if mine == gh:
            continue
        if mine is None:
            # Taken from GitHub only by a githouse with no deploy branch here at all (a new one). A new name made
            # on GitHub (release/x; master where main deploys) would be a base retire() reads, unsigned (re):
            # it's said, and root takes it with adopt.
            if not ours:
                if git(repo, 'update-ref', f'refs/heads/{branch}', gh, ZERO, check=False) is not None:
                    log(f'{repo.name}: {branch} taken from GitHub at {gh[:8]}: githouse had none')
                    changed = True
                continue
            differs[branch] = {'here': None, 'github': gh, 'state': 'new',
                               'why': 'made on GitHub, not here: not taken (root: githouse adopt)'}
            _say(repo, branch, ('new', gh), f'{branch}: new on GitHub at {gh[:8]}; not taken (root: githouse adopt)')
            continue
        if gh is None or _ancestor(repo, gh, mine):
            ok, err = _push_github(repo, f'{mine}:refs/heads/{branch}')
            if ok:
                git(repo, 'update-ref', f'refs/github/{branch}', mine)
                _say(repo, branch, None, f'{branch} sent to GitHub at {mine[:8]}')
                continue
            state, why = 'behind', f'GitHub refused it: {err[:200]}'
        elif _ancestor(repo, mine, gh):
            state, why = 'ahead', 'pushed or merged on GitHub, not here: not taken (root: githouse adopt)'
        else:
            state, why = 'apart', 'GitHub and githouse have each moved: not taken (a person looks)'
        differs[branch] = {'here': mine, 'github': gh, 'state': state, 'why': why}
        _say(repo, branch, (state, gh, mine), f'{branch}: GitHub {state} at {(gh or "none")[:8]}, '
                                              f'githouse at {mine[:8]}; {why}')
    for branch in set(_SAID.get(repo.name, {})) - set(differs):
        _SAID[repo.name].pop(branch, None)
    DIFFERS[repo.name[:-4]] = differs
    return changed


def _say(repo, branch, key, line):
    """Log a line about a branch's difference with GitHub once, until it changes (key None: say it, and forget)."""
    said = _SAID.setdefault(repo.name, {})
    if key is None:
        said.pop(branch, None)
        log(f'{repo.name}: {line}')
    elif said.get(branch) != key:
        said[branch] = key
        log(f'{repo.name}: {line}')


def adopt(repo, branch):
    """Root's way to take GitHub's deploy branch after someone moved it there: only as a fast-forward of
    githouse's, and only to what GitHub has now. Returns the commits taken, oldest first."""
    if not owned(branch):
        raise Refused(f'{branch} is not a deploy branch')
    git(repo, 'fetch', '--quiet', '--no-tags', 'github', f'+refs/heads/{branch}:refs/github/{branch}')
    gh = refs(repo, 'refs/github/').get(branch)
    mine = refs(repo, 'refs/heads/').get(branch)
    if gh is None:
        raise Refused(f'GitHub has no {branch}')
    if mine == gh:
        return []
    if mine is not None and not _ancestor(repo, mine, gh):
        raise Refused(f'GitHub\'s {branch} ({gh[:8]}) is not ahead of githouse\'s ({mine[:8]}): '
                      f'they\'ve each moved; merge GitHub\'s into a branch of your own and sign it')
    taken = git(repo, 'rev-list', '--reverse', '--oneline', gh if mine is None else f'{mine}..{gh}').splitlines()
    git(repo, 'update-ref', f'refs/heads/{branch}', gh, mine or ZERO)
    log(f'{repo.name}: root adopted GitHub\'s {branch} at {gh[:8]} ({len(taken)} commits)')
    reconcile(repo)
    retire(repo)
    publish()
    return taken


def retire(repo):
    """Move every pushed branch that a merge brought into a deploy branch to refs/merged/."""
    heads = refs(repo, 'refs/heads/')
    bases = {b: s for b, s in heads.items() if owned(b)}
    lines = {b: set(git(repo, 'rev-list', '--first-parent', s).split()) for b, s in bases.items()}
    moved = []
    for branch, tip in heads.items():
        if owned(branch):
            continue
        for base, sha in bases.items():
            if tip not in lines[base] and _ancestor(repo, tip, sha):
                # Only if it still holds that tip: a push landing meanwhile keeps it live, and unretired.
                if git(repo, 'update-ref', '-d', f'refs/heads/{branch}', tip, check=False) is None:
                    break
                git(repo, 'update-ref', f'refs/merged/{branch}', tip)
                moved.append(branch)
                break
    return moved


def _ancestor(repo, a, b):
    return subprocess.run(['git', '--git-dir', str(repo), 'merge-base', '--is-ancestor', a, b]).returncode == 0


# --- merging, on a signed order ----------------------------------------------------

MERGE_NAMESPACE = 'magenta-merge'   # never the sign-in's ('magenta-moods'): a sign-in can't be replayed as a merge
ORDER_HEADER = 'githouse merge order v1'
ORDER_FIELDS = ('repo', 'branch', 'commit', 'into', 'by', 'nonce', 'expires')
# The merge button (Plan, section 10, 8 Nov): a phone has no key, so memory-lane signs with its own, and the
# order says whose press it was in a 'for' line. Such an order merges only for a person who may merge in their
# own right, and the brakes are asked about that person, never about the key (re, 8 Nov).
DEVICE_SIGNER = 'memory-lane'
FOR_FIELD = 'for'
ORDER_LIFE_MAX = 2 * 3600   # seconds: an order can't be made to last longer than this
# A close order (Justin, #ramp, 18 Dec 2026: "yes please do build that Close button"): a candidate branch closed
# without merging, from the merge sheet. The same signers, namespace, nonce, expiry and brakes as a merge, by the
# same authority (may_merge); a header of its own, so neither kind of order can be read as the other. The branch's
# name moves to refs/closed/, as when its owner deletes it, and stays used. 'reason' is the presser's why, required.
CLOSE_HEADER = 'githouse close order v1'
CLOSE_FIELDS = ('repo', 'branch', 'commit', 'by', 'nonce', 'expires', 'reason')
REASON_MAX = 300
CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')
SHA = re.compile(r'[0-9a-f]{40}')
NONCE = re.compile(r'[0-9a-f]{32,64}')


class Refused(Exception):
    """A merge order not carried out, and why."""


# --- the brakes: stopping takes less trust than starting (Plan, section 10) ------------
# A merge stops if root has frozen merging, if an admin has pulled AZ5, or if an admin has banned
# whoever is named in the order. Today, removing someone from the GitHub org stops their merging;
# githouse pushes with its own deploy key, so the org can't stop a merge made here, and these must.
# memory-lane keeps the bans and AZ5 (only MOOD_ADMINS set them) and is asked at every order. Its
# answer can only stop a merge, never make one, and no answer stops it too. The freeze trusts
# nothing but root: a file on maybelle, in githouse's read-only /etc, that nothing here can remove.

BRAKES_URL = os.environ.get('GITHOUSE_BRAKES', '')   # memory-lane's /api/brakes/, on maybelle's private network
FREEZE = 'frozen'                                    # /etc/githouse/frozen: `touch` it as root on maybelle


def brake(names, url=None, etc=None):
    """Why nothing may merge for these names now, or None. Fails closed: an unclear answer is a brake."""
    if (Path(etc or ETC) / FREEZE).exists():
        return 'merging is frozen on maybelle; root lifts it'
    url = url if url is not None else BRAKES_URL
    if not url:
        return "githouse doesn't know where memory-lane's brakes are; nothing merges"
    query = urllib.parse.urlencode([('name', name) for name in names])
    try:
        with urllib.request.urlopen(f'{url}?{query}', timeout=10) as answer:
            said = json.loads(answer.read())
        scram, banned = said['scram'], said['banned']
        held = [name for name in names if banned.get(name) is not False]  # a name it didn't answer for is held
    except Exception:  # down, slow, or an answer of the wrong shape (re: a list for banned): all the same here
        return "memory-lane didn't say whether anyone is banned or AZ5 is on; nothing merges until it does"
    if scram is not False:
        return 'AZ5 is in force; nothing merges until an admin lifts it'
    if held:
        return f"{', '.join(held)}: banned (or memory-lane didn't say otherwise)"
    return None


def parse_order(text):
    """{field: value} of an order's text: its header, then one 'field: value' line for each of its fields
    (ORDER_FIELDS for a merge, CLOSE_FIELDS for a close), and 'kind': 'merge' or 'close', from its header."""
    lines = text.split('\n')
    kinds = {ORDER_HEADER: ('merge', ORDER_FIELDS), CLOSE_HEADER: ('close', CLOSE_FIELDS)}
    if lines[0] not in kinds:
        raise Refused('not a merge order')
    kind, fields = kinds[lines[0]]
    found = {}
    for line in lines[1:]:
        if not line:
            continue
        key, sep, value = line.partition(': ')
        if not sep or key not in fields + (FOR_FIELD,) or key in found:
            raise Refused(f'an order has one line for each of {", ".join(fields)}, and nothing else')
        found[key] = value
    if not set(fields) <= set(found):
        raise Refused(f'missing: {", ".join(sorted(set(fields) - set(found)))}')
    if (found['by'] == DEVICE_SIGNER) != (FOR_FIELD in found):
        raise Refused(f"an order by {DEVICE_SIGNER} says whose press it was ('for'), and only such an order does")
    if FOR_FIELD in found and (not NAME.fullmatch(found[FOR_FIELD]) or found[FOR_FIELD] == DEVICE_SIGNER):
        raise Refused(f"for: {found[FOR_FIELD]!r} isn't a person's name")
    if not NAME.fullmatch(found['by']) or not NONCE.fullmatch(found['nonce']) or not SHA.fullmatch(found['commit']):
        raise Refused('by, nonce or commit is malformed')
    try:
        found['expires'] = int(found['expires'])
    except ValueError:
        raise Refused('expires is a unix time') from None
    found['kind'] = kind
    if kind == 'close':
        if not BRANCH.fullmatch(found['branch']) or owned(found['branch']):
            raise Refused(f"{found['branch']}: not a branch that closes (the deploy branches don't)")
        if not found['reason'].strip() or len(found['reason']) > REASON_MAX or CONTROL.search(found['reason']):
            raise Refused(f'reason: why it closes, in a line of {REASON_MAX} characters at most')
        return found
    promotion = found['into'] in PROMOTES.get(found['branch'], ())
    if not BRANCH.fullmatch(found['branch']) or (owned(found['branch']) and not promotion):
        raise Refused(f"{found['branch']}: not a branch that merges (the deploy branches don't, but production "
                      f"into main)")
    if not owned(found['into']) or not BRANCH.fullmatch(found['into']):
        raise Refused(f"{found['into']}: a merge goes into one of {', '.join(OWNED)}")
    return found


def signed_by(text, signature, by, signers):
    """Whether `by` signed text, in the merge namespace, by a key the signers file lists for them."""
    if not Path(signers).is_file():
        return False
    with tempfile.TemporaryDirectory() as tmp:
        sig = Path(tmp) / 'order.sig'
        sig.write_text(signature)
        done = subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', str(signers), '-I', by, '-n', MERGE_NAMESPACE,
                               '-s', str(sig)], input=text, capture_output=True, text=True)
    return done.returncode == 0


def may_merge(name, signers):
    """Whether the signers file lists `name` in its own right (a person who may sign merge orders)."""
    try:
        lines = Path(signers).read_text().splitlines()
    except OSError:
        return False
    return any(line.split()[0].split(',').count(name) for line in lines if line.strip() and not line.startswith('#'))


def spend(nonce):
    """The nonce, used now: False if it had been already. Kept with the repositories (/mnt/persist on maybelle),
    so a redeploy can't make an unexpired order good again (re)."""
    spent = ROOT / '.merges' / 'nonces'
    spent.mkdir(parents=True, exist_ok=True)
    try:
        os.close(os.open(spent / nonce, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
    except FileExistsError:
        return False
    return True


def merge(text, signature, now=None, signers=None, brakes_url=None):
    """Carry out a signed merge order: {'outcome': 'merged', 'merge': sha, ...} or {'outcome': 'refused', 'why'};
    or a close order: {'outcome': 'closed', 'closed': sha, ...}. Every order, refused or not, is kept as
    .merges/<nonce>.json for memory-lane to tell the Moods."""
    now = int(time.time() if now is None else now)
    signers = Path(signers or ETC / 'merge_signers')
    order, result, signed = {}, {}, False
    try:
        order = parse_order(text)
        if not signed_by(text, signature, order['by'], signers):
            raise Refused(f"not signed by {order['by']}, or {order['by']} may not merge")
        signed = True
        if not spend(order['nonce']):
            raise Refused('that order was used already')
        person = order.get(FOR_FIELD, order['by'])   # whose merge it is: the presser, for the merge button
        if person != order['by'] and not may_merge(person, signers):
            raise Refused(f'{person} may not merge')
        held = brake([person], url=brakes_url)   # after spending: a braked order isn't good again later
        if held:
            raise Refused(held)
        if order['expires'] < now:
            raise Refused('the order has expired; sign another')
        if order['expires'] > now + ORDER_LIFE_MAX:
            raise Refused(f'an order lasts {ORDER_LIFE_MAX // 3600} hours at most')
        repo = ROOT / f"{order['repo']}.git"
        if not NAME.fullmatch(order['repo']) or not (repo / 'HEAD').exists():
            raise Refused(f"no repository {order['repo']} here")
        result = (_close if order['kind'] == 'close' else _merge)(repo, order)
    except Refused as e:
        result = {'outcome': 'refused', 'why': str(e)}
    except RuntimeError as e:  # git itself failed (GitHub away mid-fetch, say): nothing pushed
        result = {'outcome': 'refused', 'why': str(e)[:300]}
    record = {**{k: v for k, v in order.items()}, **result, 'at': now, 'order': text, 'signature': signature}
    # Only a signed order is kept: an unsigned one naming a nonce mustn't take the record its signer's will need (re).
    if signed:
        path = ROOT / '.merges' / f"{order['nonce']}.json"
        if not path.exists():  # an order used twice keeps its first record; the second is only logged
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, indent=1, sort_keys=True))
            path.chmod(0o644)
    log(f"{order.get('kind', 'merge')} {order.get('repo', '?')}:{order.get('branch', '?')} by {order.get('by', '?')}: "
        f"{result.get('outcome')} {result.get('merge') or result.get('closed') or result.get('why', '')}")
    return result


def _merge(repo, order):
    branch, commit, into = order['branch'], order['commit'], order['into']
    if owned(branch):  # parse_order let it through: production into main
        person = order.get(FOR_FIELD, order['by'])
        signed = (f"Signed by {order['by']}" if person == order['by'] else
                  f"Pressed by {person}, signed by {order['by']}")
        return promote(repo, commit, person, f"{signed} (githouse merge order {order['nonce'][:12]}).", branch, into)
    # The target is githouse's own deploy branch (the flip): GitHub's is only a mirror of it.
    tip = refs(repo, 'refs/heads/').get(into)
    if tip is None:
        raise Refused(f'{into}: no such branch here')
    # The branch's head, as GitHub and this copy have it: it must be the commit signed for. A branch
    # pushed here has GitHub's copy forwarded; one only on GitHub (a pull request's) is fetched from there.
    there = git(repo, 'ls-remote', 'github', f'refs/heads/{branch}', check=False)
    on_github = (there or '').split('\t', 1)[0] or None
    here = refs(repo, 'refs/heads/').get(branch)
    if there is None and here is None:
        raise Refused(f"GitHub didn't answer, and githouse has no {branch}; nothing merged")
    for where, sha in (('GitHub', on_github), ('githouse', here)):
        if sha is not None and sha != commit:
            raise Refused(f'{branch} has moved on {where} ({sha[:8]}); sign for what it is now')
    if on_github is None and here is None:
        raise Refused(f'{branch}: no such branch')
    if here is None:
        git(repo, 'fetch', '--quiet', '--no-tags', 'github', f'refs/heads/{branch}')
    if git(repo, 'merge-base', '--is-ancestor', commit, tip, check=False) is not None:
        raise Refused(f'{commit[:8]} is in {into} already')
    tree = subprocess.run(['git', '--git-dir', str(repo), 'merge-tree', '--write-tree', '--no-messages', tip, commit],
                          capture_output=True, text=True)
    if tree.returncode == 1:
        raise Refused(f'{branch} conflicts with {into}; merge {into} into it, push, and sign again')
    if tree.returncode != 0:  # git itself failed, not a conflict: say what it said (re)
        raise Refused(f'merge-tree failed: {tree.stderr.strip()[:200]}')
    person = order.get(FOR_FIELD, order['by'])
    signed = (f"Signed by {order['by']}" if person == order['by'] else
              f"Pressed by {person}, signed by {order['by']}")
    message = (f"Merge {order['repo']}:{branch} ({commit[:8]})\n\n"
               f"{signed} (githouse merge order {order['nonce'][:12]}).\n")
    who = {'GIT_AUTHOR_NAME': person, 'GIT_AUTHOR_EMAIL': f"{person}@githouse",
           'GIT_COMMITTER_NAME': 'githouse', 'GIT_COMMITTER_EMAIL': 'githouse@maybelle'}
    merged = git(repo, 'commit-tree', tree.stdout.split()[0], '-p', tip, '-p', commit, '-m', message, env=who).strip()
    # Here first: githouse's branch is the one deploys come from. Only if it's still where we read it.
    if git(repo, 'update-ref', f'refs/heads/{into}', merged, tip, check=False) is None:
        raise Refused(f'{into} moved here meanwhile; sign again')
    result = {'outcome': 'merged', 'merge': merged, 'onto': tip}
    # Then GitHub, the mirror. A refusal there doesn't undo the merge: the minute's reconcile sends it again,
    # or, if GitHub's moved on its own, says so.
    ok, err = _push_github(repo, f'{merged}:refs/heads/{into}')
    if ok:
        git(repo, 'update-ref', f'refs/github/{into}', merged, check=False)
    else:
        result['github'] = f'not yet: {err[:200]}'
        log(f'{repo.name}: merged {merged[:8]} into {into}; GitHub refused it for now: {err[:200]}')
    try:
        retire(repo)
        publish()
    except RuntimeError as e:
        log(f'{repo.name}: merged {merged[:8]}; {e}')
    return result


def _close(repo, order):
    """A candidate branch closed without merging, exactly at the commit signed for. githouse's own first, its name
    moved to refs/closed/ (as when its owner deletes it: after()), then GitHub's deleted, which closes a pull request
    whose head it was. A branch only on GitHub (dependabot's) is deleted there first, since that is the close; its
    name is kept as closed here too. {'outcome': 'closed', 'closed': sha, 'github'?: why GitHub hasn't it yet}."""
    branch, commit = order['branch'], order['commit']
    retire(repo)  # merged since the last look: it's merged, not closed
    kind = retired(repo, branch)
    if kind:
        raise Refused(f'{branch} was {kind} already')
    there = git(repo, 'ls-remote', 'github', f'refs/heads/{branch}', check=False)
    on_github = (there or '').split('\t', 1)[0] or None
    here = refs(repo, 'refs/heads/').get(branch)
    if here is None and on_github is None:
        raise Refused(f"GitHub didn't answer, and githouse has no {branch}; nothing closed" if there is None
                      else f'{branch}: no such branch')
    for where, sha in (('githouse', here), ('GitHub', on_github)):
        if sha is not None and sha != commit:
            raise Refused(f'{branch} has moved on {where} ({sha[:8]}); look again, and close what it is now')
    result = {'outcome': 'closed', 'closed': commit}
    if here is None:  # only on GitHub: closing it is deleting it there, so that comes first
        if git(repo, 'cat-file', '-e', f'{commit}^{{commit}}', check=False) is None:
            git(repo, 'fetch', '--quiet', '--no-tags', 'github', f'refs/heads/{branch}')
        ok, err = _push_github(repo, f':refs/heads/{branch}')
        if not ok:
            raise Refused(f'GitHub refused to delete {branch}: {err[:200]}; nothing closed')
        git(repo, 'update-ref', f'refs/closed/{branch}', commit)
    else:
        if git(repo, 'update-ref', '-d', f'refs/heads/{branch}', commit, check=False) is None:
            raise Refused(f'{branch} moved here meanwhile; look again')
        git(repo, 'update-ref', f'refs/closed/{branch}', commit)
        if on_github is not None or there is None:
            ok, err = _push_github(repo, f':refs/heads/{branch}')
            if not ok:  # closed here, where it counts; GitHub keeps a copy until someone deletes it there
                result['github'] = f'not yet: {err[:200]}'
                log(f'{repo.name}: closed {branch}; GitHub refused its deletion for now: {err[:200]}')
    try:
        publish()
    except RuntimeError as e:
        log(f'{repo.name}: closed {branch}; {e}')
    return result


def promote(repo, commit, person, why, source='production', into=None):
    """main brought up to production, exactly at commit, which must be githouse's production now. Afterwards main
    and production are the same commit, so the next promotion is a fast-forward, and main is always an ancestor of
    production (maybelle-config's deploy scripts refuse to deploy otherwise).
    * main behind production: main fast-forwards to it.
    * main with commits of its own (pickipedia's #155, which production has another way): production takes main in
      first, as a merge whose files are production's own, unchanged (parents: production, then main), and main
      fast-forwards to that. Nothing is forced, main's commits stay in history, and nothing that deploys changes.
    {'outcome': 'merged', 'merge': main's new head, 'onto': main's old one, 'promoted': 'fast-forward' or 'merge'}."""
    heads = refs(repo, 'refs/heads/')
    into = into or primary(heads) or 'main'
    if into not in PROMOTES.get(source, ()):
        raise Refused(f'{source} is not promoted into {into}')
    if primary(heads) not in (None, into):
        raise Refused(f'{repo.name[:-4]}\'s {source} is promoted into {primary(heads)}, not {into}')
    tip, now = heads.get(into), heads.get(source)
    if now is None or tip is None:
        raise Refused(f'{repo.name[:-4]} has no {source if now is None else into} here')
    if now != commit:
        raise Refused(f'{source} has moved here ({now[:8]}); promote what it is now')
    if _ancestor(repo, commit, tip):
        raise Refused(f'{into} has {source} already ({commit[:8]})')
    moved = [into]
    if _ancestor(repo, tip, commit):
        promoted, how = commit, 'fast-forward'
    else:
        message = (f"Promote {repo.name[:-4]}: {into}'s own commits into {source}, files unchanged ({tip[:8]})\n\n"
                   f"{into} had commits {source} hadn't. They join {source}'s history here, with {source}'s files as they "
                   f"were, so {into} can fast-forward to {source} ({commit[:8]}) and stay behind it from now on.\n{why}\n")
        who = {'GIT_AUTHOR_NAME': person, 'GIT_AUTHOR_EMAIL': f'{person}@githouse',
               'GIT_COMMITTER_NAME': 'githouse', 'GIT_COMMITTER_EMAIL': 'githouse@maybelle'}
        promoted = git(repo, 'commit-tree', f'{commit}^{{tree}}', '-p', commit, '-p', tip, '-m', message, env=who).strip()
        how = 'merge'
        if git(repo, 'update-ref', f'refs/heads/{source}', promoted, commit, check=False) is None:
            raise Refused(f'{source} moved here meanwhile; promote again')
        moved.insert(0, source)
    if git(repo, 'update-ref', f'refs/heads/{into}', promoted, tip, check=False) is None:
        # production holds the merge already: its files are as they were, and promoting again fast-forwards.
        raise Refused(f'{into} moved here meanwhile; promote again')
    # 'merged', as any merge: memory-lane, the CLI and the Moods read that word; 'promoted' says how.
    result = {'outcome': 'merged', 'merge': promoted, 'onto': tip, 'promoted': how}
    ok, err = _push_github(repo, *(f'{promoted}:refs/heads/{b}' for b in moved))
    if ok:
        for b in moved:
            git(repo, 'update-ref', f'refs/github/{b}', promoted, check=False)
    else:  # the minute's reconcile sends them again
        result['github'] = f'not yet: {err[:200]}'
    log(f'{repo.name}: {person} promoted {into} to {source} at {commit[:8]} ({how}){"" if ok else "; GitHub refused it for now"}')
    try:
        retire(repo)
        publish()
    except RuntimeError as e:
        log(f'{repo.name}: promoted {promoted[:8]}; {e}')
    return result


# --- orders by mail: memory-lane carries them, githouse checks them ------------------------
# Only Justin has ssh to maybelle (as root); skyler doesn't, and no phone does. So memory-lane keeps
# signed orders, unread, and githouse fetches them every few seconds over the private network and
# carries each out through merge(), signature, nonce and brakes as for any other (Plan, section 8,
# 8 Nov). The signature makes the carrier irrelevant (re): a compromised memory-lane can delay or
# drop an order, never forge one, and a nonce can't be spent twice.

ORDERS_URL = os.environ.get('GITHOUSE_ORDERS', '')   # memory-lane's /api/merge-orders/pending/
ORDERS_EVERY = 5                                     # seconds between looks
ORDERS_AT_ONCE = 20
MERGING = threading.Lock()   # a merge and the minute's fetch don't touch one repository at once
_tried = set()               # orders refused before their nonce was spent (unsigned, say): not tried again
_unheard = None              # why memory-lane didn't answer last time, so it's logged once, not every look


def take_orders(url=None, **given):
    """Carry out every order memory-lane holds that hasn't been here yet: [(order text, result)]."""
    global _unheard
    url = url if url is not None else ORDERS_URL
    if not url:
        return []
    try:
        with urllib.request.urlopen(url, timeout=10) as answer:
            orders = json.loads(answer.read())['orders'][:ORDERS_AT_ONCE]
        _unheard = None
    except Exception as e:
        if str(e) != _unheard:
            log(f'merge orders: memory-lane did not answer ({e})')
        _unheard = str(e)
        return []
    done = []
    for each in orders:
        try:
            text, signature = str(each['order']), str(each['signature'])
        except (KeyError, TypeError):
            continue
        nonce = (re.search(r'^nonce: (\S+)$', text, re.M) or [None, ''])[1]
        seen = hashlib.sha256(f'{text}\0{signature}'.encode()).hexdigest()
        if seen in _tried or (NONCE.fullmatch(nonce) and (ROOT / '.merges' / 'nonces' / nonce).exists()):
            continue  # been here already: merged, refused, or never signed
        with MERGING:
            result = merge(text, signature, **given)   # given: tests' signers and brakes
        _tried.add(seen)
        if not (NONCE.fullmatch(nonce) and (ROOT / '.merges' / f'{nonce}.json').exists()):
            # Refused before it counted as signed, so merge() kept no record under its nonce: keep one under
            # what was mailed, so memory-lane can tell the sender why instead of leaving them waiting.
            kept = ROOT / '.merges' / 'mailed' / f'{seen}.json'
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_text(json.dumps({**result, 'order': text}, indent=1, sort_keys=True))
            kept.chmod(0o644)
        done.append((text, result))
    return done


def orders_loop():
    while True:
        try:
            take_orders()
        except Exception as e:
            log(f'merge orders: {e}')
        time.sleep(ORDERS_EVERY)


def fetch_locked(repo):
    with MERGING:
        return fetch(repo)


# --- setting up, and the loops --------------------------------------------------------

def init(full_names, url='https://github.com/{}.git', forward=False):
    """A bare repository for each owner/name not here yet, its github remote, and its hooks."""
    for full_name in full_names:
        name = full_name.split('/', 1)[1]
        repo = ROOT / f'{name}.git'
        if not (repo / 'HEAD').exists():
            subprocess.run(['git', 'init', '--quiet', '--bare', str(repo)], check=True)
        git(repo, 'remote', 'remove', 'github', check=False)
        git(repo, 'remote', 'add', 'github', url.format(full_name))
        git(repo, 'config', 'githouse.forward', 'true' if forward else '')
        git(repo, 'config', 'uploadpack.allowReachableSHA1InWant', 'true')
        hooks = repo / 'hooks'
        hooks.mkdir(exist_ok=True)
        for hook in ('pre-receive', 'post-receive'):
            path = hooks / hook
            path.write_text(f'#!/bin/sh\nexec {sys.executable} {Path(__file__).resolve()} {hook}\n')
            path.chmod(0o755)
    publish()


def publish():
    """branches.json: every repository's branches, live, merged and closed, for autocomplete."""
    found = {}
    for repo in sorted(ROOT.glob('*.git')):
        found[repo.name[:-4]] = {kind: refs(repo, prefix) for kind, prefix in
                                 (('live', 'refs/heads/'), ('merged', 'refs/merged/'), ('closed', 'refs/closed/'))}
    path = ROOT / 'branches.json'
    temp = path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(found, indent=1, sort_keys=True))
    temp.chmod(0o644)
    temp.replace(path)
    # github.json: where GitHub's deploy branches differ from githouse's and haven't been squared (reconcile).
    path = ROOT / 'github.json'
    temp = path.with_suffix('.json.tmp')
    temp.write_text(json.dumps({name: d for name, d in DIFFERS.items() if d}, indent=1, sort_keys=True))
    temp.chmod(0o644)
    temp.replace(path)


def log(line):
    with open(ROOT / 'githouse.log', 'a') as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {line}\n")


def paced(step, before=None):
    """Run step(repo) for every repository, one after another across EVERY seconds, forever;
    before() first each round, repositories or none."""
    while True:
        if before:
            try:
                before()
            except Exception as e:
                log(f'{e}')
        repos = sorted(ROOT.glob('*.git'))
        for repo in repos:
            started = time.monotonic()
            try:
                step(repo)
            except Exception as e:
                log(f'{repo.name}: {e}')
            time.sleep(max(0.0, EVERY / max(len(repos), 1) - (time.monotonic() - started)))
        if not repos:
            time.sleep(EVERY)


def loop():
    """On maybelle: the keys as relayed, then each repository squared with GitHub, every minute; merge orders by
    mail meanwhile."""
    threading.Thread(target=orders_loop, daemon=True).start()
    if os.environ.get('GITHOUSE_RADICLE') == 'true':
        threading.Thread(target=radicle_loop, daemon=True).start()
    paced(fetch_locked, before=write_authorized_keys)


def mirror_init(full_names, upstream):
    """On hunter: a bare repository per name, its remote the copy on maybelle."""
    for full_name in full_names:
        name = full_name.split('/', 1)[1]
        repo = ROOT / f'{name}.git'
        if not (repo / 'HEAD').exists():
            subprocess.run(['git', 'init', '--quiet', '--bare', str(repo)], check=True)
        remote_url = f'{upstream.rstrip("/")}/{name}.git'
        if git(repo, 'remote', 'set-url', 'maybelle', remote_url, check=False) is None:
            git(repo, 'remote', 'add', 'maybelle', remote_url)
        git(repo, 'config', 'uploadpack.allowReachableSHA1InWant', 'true')


def mirror(repo):
    """Everything maybelle has, as it has it: every ref forced, the gone ones pruned, HEAD the same."""
    git(repo, 'fetch', '--quiet', '--no-tags', '--prune', 'maybelle', '+refs/*:refs/*')
    default = re.search(r'^ref: (refs/heads/\S+)\tHEAD$', git(repo, 'ls-remote', '--symref', 'maybelle', 'HEAD'), re.M)
    if default:
        git(repo, 'symbolic-ref', 'HEAD', default.group(1))
    publish()


def main(argv):
    args = [a for a in argv[1:] if not a.startswith('--')]
    flags = {a for a in argv[1:] if a.startswith('--')}
    command = args[0] if args else ''
    # Before anything: the hooks run under sshd's forced command, with none of entrypoint.sh's exports,
    # and post-receive's forward to GitHub needs the deploy key too (re's review of #250, 6 Nov).
    key = ROOT / '.deploy_key'
    if key.exists() and 'GIT_SSH_COMMAND' not in os.environ:
        os.environ['GIT_SSH_COMMAND'] = ssh_with(key)
    if command == 'auth':  # authorized_keys: command="githouse auth re", or auth --fetch-only hunter
        try:
            program, repo = auth(args[1] if len(args) > 1 else '', os.environ.get('SSH_ORIGINAL_COMMAND', ''),
                                 fetch_only='--fetch-only' in flags)
        except PermissionError as e:
            sys.stderr.write(f'githouse: {e}\n')
            return 1
        os.environ['GITHOUSE_USER'] = args[1]
        os.execvp(program, [program, str(repo)])
    if command in ('pre-receive', 'post-receive'):
        repo = Path(os.environ.get('GIT_DIR', '.')).resolve()
        user = os.environ.get('GITHOUSE_USER', '')
        updates = [tuple(line.split()) for line in sys.stdin.read().splitlines() if line.strip()]
        if command == 'pre-receive':
            refused = check(repo, user, updates) if user else ['pushes come through githouse auth']
            if not refused:
                refused = check_secrets(repo, updates)
            for message in refused:
                sys.stderr.write(f'githouse: {message}\n')
            if refused:
                sys.stderr.write(f'githouse: why, and what to do: {HELP}\n')
            return 1 if refused else 0
        after(repo, user, updates)
        return 0
    if command == 'init':
        url = os.environ.get('GITHOUSE_URL', 'https://github.com/{}.git')
        init(args[1:], url=url, forward=os.environ.get('GITHOUSE_FORWARD') == 'true')
        return 0
    if command == 'fetch':
        for repo in sorted(ROOT.glob('*.git')):
            fetch(repo)
        publish()
        return 0
    if command == 'merge':  # merge: {"order", "signature"} on stdin, a merge or a close order, over ssh to maybelle
        if os.geteuid() == 0:
            sys.stderr.write('githouse: merge as git (docker exec -u git), so what it writes stays git\'s\n')
            return 2
        try:
            body = json.loads(sys.stdin.read())
            result = merge(str(body['order']), str(body['signature']))
        except (ValueError, KeyError, TypeError):
            result = {'outcome': 'refused', 'why': 'expected {"order", "signature"} on stdin'}
        print(json.dumps(result))
        return 0 if result.get('outcome') in ('merged', 'closed') else 1
    if command == 'hash-secrets':  # the scrubber's list on stdin (a JSON list of values), the hashes out
        print(json.dumps(hash_secrets(json.loads(sys.stdin.read()))))
        return 0
    if command == 'scan':  # scan [repo...]: every repository's whole history, for a secret it carries
        names = args[1:] or [r.name[:-4] for r in sorted(ROOT.glob('*.git'))]
        found = 0
        for name in names:
            for commit, where, what in scan(ROOT / f'{name}.git'):
                print(f'{name} {commit[:8]} {where}: {what}', flush=True)
                found += 1
        print(f'{found} found, in {len(names)} repositories' + ('' if secret_hashes()[1] else
              f' (no {SECRETS_FILE} here: shapes only, not the vault\'s values)'))
        return 1 if found else 0
    if command == 'clear':  # what may go on to Radicle, read for secrets first (radicle_loop runs this)
        clear_all()
        return 0
    if command == 'adopt':  # adopt <repo> <branch>: root takes GitHub's deploy branch, as a fast-forward only
        if os.geteuid() == 0:
            sys.stderr.write('githouse: adopt as git (docker exec -u git), so what it writes stays git\'s\n')
            return 2
        if len(args) != 3 or not NAME.fullmatch(args[1]) or not (ROOT / f'{args[1]}.git' / 'HEAD').exists():
            sys.stderr.write('githouse: adopt <repo> <branch>, a repository here\n')
            return 2
        try:
            with MERGING:
                taken = adopt(ROOT / f'{args[1]}.git', args[2])
        except (Refused, RuntimeError) as e:
            sys.stderr.write(f'githouse: {e}\n')
            return 1
        print('\n'.join(taken) if taken else f'{args[2]} is already GitHub\'s; nothing taken')
        return 0
    if command == 'promote':  # promote <repo>: root brings main up to production, on maybelle, by hand
        if os.geteuid() == 0:
            sys.stderr.write('githouse: promote as git (docker exec -u git), so what it writes stays git\'s\n')
            return 2
        if len(args) != 2 or not NAME.fullmatch(args[1]) or not (ROOT / f'{args[1]}.git' / 'HEAD').exists():
            sys.stderr.write('githouse: promote <repo>, a repository here\n')
            return 2
        repo = ROOT / f'{args[1]}.git'
        try:
            with MERGING:
                now = refs(repo, 'refs/heads/').get('production')
                if now is None:
                    raise Refused(f'{args[1]} has no production here')
                done = promote(repo, now, 'root', 'By root on maybelle (githouse promote).')
        except (Refused, RuntimeError) as e:
            sys.stderr.write(f'githouse: {e}\n')
            return 1
        print(f"{primary(refs(repo, 'refs/heads/'))} is production now, at {done['merge'][:8]} ({done['promoted']})"
              + (f"; GitHub {done['github']}" if 'github' in done else ''))
        return 0
    if command == 'loop':
        loop()
    if command == 'mirror':  # mirror <upstream> <owner/name>...: hunter's copy of maybelle's
        mirror_init(args[2:], args[1])
        paced(mirror)
    sys.stderr.write(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
