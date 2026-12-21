#!/usr/bin/env python3
"""
Container startup script for magenta containers.
Handles volume initialization, repository cloning, and service configuration.
"""

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
import logging

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)


def run_command(cmd, cwd=None, check=True, user=None):
    """Run a shell command with proper error handling."""
    if user:
        cmd = f"su - {user} -c '{cmd}'"

    try:
        result = subprocess.run(
            cmd,
            shell=True,
            cwd=cwd,
            check=check,
            capture_output=True,
            text=True
        )
        if result.stdout:
            logger.debug(result.stdout)
        return result
    except subprocess.CalledProcessError as e:
        logger.error(f"Command failed: {cmd}")
        logger.error(f"Error: {e.stderr}")
        if check:
            raise
        return e


def ensure_repo_cloned(repo_url, target_path, user='magent', run_install=False):
    """Clone repository if it doesn't exist, optionally run npm install."""
    target = Path(target_path)

    if target.exists():
        logger.info(f"✓ {target.name} already present at {target}")
        return False

    logger.info(f"Cloning {repo_url} to {target}...")
    target.parent.mkdir(parents=True, exist_ok=True)

    run_command(f"git clone {repo_url} {target}", user=user)
    logger.info(f"✓ Cloned {target.name}")

    if run_install and (target / 'package.json').exists():
        logger.info(f"Installing npm dependencies for {target.name}...")
        run_command("npm install", cwd=target, user=user)
        logger.info(f"✓ Installed dependencies for {target.name}")

    return True


def setup_symlink(source, target, description):
    """Create symlink if source exists and target doesn't."""
    source_path = Path(source)
    target_path = Path(target)

    if not source_path.exists():
        logger.warning(f"Source file not found: {source}")
        return False

    if target_path.exists() or target_path.is_symlink():
        logger.info(f"✓ {description} already exists")
        return False

    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.symlink_to(source_path)
    logger.info(f"✓ Created symlink: {description}")
    return True


def retire_home_claude_md(link):
    """Remove ~/CLAUDE.md if it's the old link into the workspace's magenta: never a file
    someone wrote there themselves."""
    if link.is_symlink() and str(link.readlink()).startswith('/home/magent/workspace/magenta/'):
        link.unlink()
        logger.info(f"✓ Removed {link}: magent's instructions are ~/.claude/CLAUDE.md alone")
        return True
    return False


def setup_workspace():
    """Initialize workspace with required repositories."""
    logger.info("=== Setting up workspace ===")

    workspace = Path("/home/magent/workspace")
    workspace.mkdir(parents=True, exist_ok=True)

    # Ensure magent owns the workspace directory
    run_command(f"chown -R magent:magent {workspace}")

    # Clone arthel (main development repo) - optional for local dev
    # Skip if SKIP_ARTHEL env var is set
    if os.getenv('SKIP_ARTHEL'):
        logger.info("Skipping arthel clone (SKIP_ARTHEL set)")
    else:
        ensure_repo_cloned(
            "https://github.com/jMyles/arthel.git",
            workspace / "arthel",
            user='magent',
            run_install=True
        )

    # Clone magenta (for CLAUDE.md and identity docs)
    ensure_repo_cloned(
        "https://github.com/cryptograss/magenta.git",
        workspace / "magenta",
        user='magent',
        run_install=False
    )

    # memory-lane is in magenta now (magenta/memory-lane/); an old clone of its own
    # repository, where a container has one, is left as it is.

    # Clone maybelle-config (infrastructure and deployment configs)
    ensure_repo_cloned(
        "https://github.com/cryptograss/maybelle-config.git",
        workspace / "maybelle-config",
        user='magent',
        run_install=False
    )

    # Clone pickipedia (MediaWiki knowledge base)
    ensure_repo_cloned(
        "https://github.com/cryptograss/pickipedia.git",
        workspace / "pickipedia",
        user='magent',
        run_install=False
    )

    # Create/update pickipedia config for local preview
    # Always regenerate .env to ensure correct port assignment
    pickipedia_dir = workspace / "pickipedia"
    # An agent's own container has no SSH port and runs no preview (agent_container).
    if pickipedia_dir.exists() and not agent_container():
        pickipedia_env = pickipedia_dir / ".env"
        dev_name = os.environ.get('DEVELOPER_NAME', 'dev')
        # Calculate port based on SSH port offset (justin=4005, rj=4006, skyler=4007).
        # Set but empty counts as unset: int('') would stop the container's startup.
        ssh_port = int(os.environ.get('SSH_PORT') or '2222')
        wiki_port = 4005 + (ssh_port - 2222)
        # Always write .env to ensure port is correct (may have been created with wrong port)
        pickipedia_env.write_text(f"""# PickiPedia local preview settings for {dev_name}
MEDIAWIKI_VERSION=1.43.0
WIKI_PORT={wiki_port}
COMPOSE_PROJECT_NAME=pickipedia-{dev_name}
DB_NAME=pickipedia
DB_USER=pickipedia
DB_PASSWORD=pickipedia_dev
DB_ROOT_PASSWORD=root_dev
WIKI_URL=https://pickipedia.{dev_name}.hunter.pickipedia.xyz
""")
        run_command(f"chown magent:magent {pickipedia_env}")
        logger.info(f"✓ Pickipedia .env configured (port {wiki_port})")

        # Create LocalSettings.local.php for docker-compose preview
        # Always regenerate to ensure banner and correct URL are present
        local_settings = pickipedia_dir / "LocalSettings.local.php"
        wiki_url = f"https://pickipedia.{dev_name}.hunter.pickipedia.xyz"
        sentry_dsn = os.environ.get('PICKIPEDIA_DEV_SENTRY_DSN', '')
        local_settings.write_text(f"""<?php
// Local preview settings - connects to docker-compose MySQL
$wgSecretKey = "dev-secret-key-not-for-production-use-only";
$wgUpgradeKey = "dev-upgrade-key";
$wgDBtype = "mysql";
$wgDBserver = "db";  // docker-compose service name
$wgDBname = "pickipedia";
$wgDBuser = "pickipedia";
$wgDBpassword = "pickipedia_dev";

// Override server URL for preview
$wgServer = "{wiki_url}";

// Sentry/GlitchTip error tracking for dev
$wgSentryDsn = "{sentry_dsn}";

// Preview environment banner
$wgSiteNotice = '<div style="background: #ffcc00; color: #000; padding: 10px; text-align: center; font-weight: bold; border: 2px solid #cc9900; margin-bottom: 10px;">
    PREVIEW ENVIRONMENT - This is not the production database. Changes will NOT be saved.
</div>';

// Enable debugging for preview
$wgShowExceptionDetails = true;
$wgShowDBErrorBacktrace = true;
""")
        run_command(f"chown magent:magent {local_settings}")
        logger.info("✓ Created pickipedia LocalSettings.local.php for preview")

        # Create helper script to load production backup into preview
        load_backup_script = pickipedia_dir / "load-backup.sh"
        if not load_backup_script.exists():
            load_backup_script.write_text("""#!/bin/bash
# Load latest PickiPedia backup into preview MySQL
# Run this after 'docker-compose up -d' to populate with production data

set -e

BACKUP_DIR="/opt/magenta/pickipedia-backups"  # Synced from maybelle daily
LATEST_BACKUP=$(ls -t ${BACKUP_DIR}/pickipedia_*.sql.gz 2>/dev/null | head -1)

if [ -z "$LATEST_BACKUP" ]; then
    echo "No backup found in $BACKUP_DIR"
    echo "Backups are created daily at 3:30am on maybelle"
    exit 1
fi

echo "Loading backup: $LATEST_BACKUP"

# Get container name from compose project
CONTAINER=$(docker ps --filter "name=pickipedia.*db" --format "{{.Names}}" | head -1)
if [ -z "$CONTAINER" ]; then
    echo "MySQL container not running. Start with: docker-compose up -d"
    exit 1
fi

# Wait for MySQL to be ready
echo "Waiting for MySQL..."
until docker exec "$CONTAINER" mysqladmin ping -h localhost --silent 2>/dev/null; do
    sleep 1
done

# Load the backup
echo "Loading data (this may take a moment)..."
gunzip -c "$LATEST_BACKUP" | docker exec -i "$CONTAINER" mysql -u pickipedia -ppickipedia_dev pickipedia

echo "Done! PickiPedia preview now has production data."
""")
            run_command(f"chown magent:magent {load_backup_script}")
            run_command(f"chmod +x {load_backup_script}")
            logger.info("✓ Created pickipedia load-backup.sh script")


def setup_host_files():
    """Set up SSH keys and other host-provided config."""
    logger.info("=== Setting up host-provided files ===")

    # SSH authorized_keys from environment variable
    ssh_key = os.environ.get('SSH_AUTHORIZED_KEY', '').strip()
    if ssh_key:
        ssh_dir = Path("/home/magent/.ssh")
        ssh_dir.mkdir(parents=True, exist_ok=True)
        auth_keys = ssh_dir / "authorized_keys"
        if not auth_keys.exists():
            auth_keys.write_text(ssh_key + "\n")
            run_command("chown -R magent:magent /home/magent/.ssh")
            run_command("chmod 700 /home/magent/.ssh")
            run_command("chmod 600 /home/magent/.ssh/authorized_keys")
            logger.info("✓ Set up SSH authorized_keys from environment")
    else:
        logger.info("No SSH_AUTHORIZED_KEY provided, skipping SSH setup")


def setup_claude_config():
    """Set up CLAUDE.md in home directory and ensure .claude directory exists."""
    logger.info("=== Setting up Claude configuration ===")

    # Ensure .claude directory exists for Claude Code's own use
    claude_dir = Path("/home/magent/.claude")
    claude_dir.mkdir(parents=True, exist_ok=True)

    # magent's instructions reach it once, as ~/.claude/CLAUDE.md (the user-instance
    # role copies magenta's agents/magent.md there). ~/CLAUDE.md used to link the
    # workspace's magenta/CLAUDE.md as well, so every session read them twice; that
    # file has moved, and the link goes.
    retire_home_claude_md(Path("/home/magent/CLAUDE.md"))

    # Symlink .env for Django dev server database access
    setup_symlink(
        "/opt/magenta/magenta-source/memory-lane/.env",
        "/home/magent/workspace/magenta/memory-lane/.env",
        ".env file for memory-lane database access"
    )

    # Fix permissions
    logger.info("Fixing .claude directory permissions...")
    run_command("chown -R magent:magent /home/magent/.claude")
    run_command("chown magent:magent /home/magent/.claude.json", check=False)
    logger.info("✓ Permissions updated")


def configure_github_cli():
    """Configure GitHub CLI if GH_TOKEN is available."""
    logger.info("=== Configuring GitHub CLI ===")

    gh_token = os.environ.get('GH_TOKEN')
    if not gh_token:
        # Not shipped here (any more): take back a login an earlier deploy left in the home.
        for left in (Path('/home/magent/.config/gh/hosts.yml'), Path('/home/magent/.git-credential-helper.sh')):
            if left.exists():
                left.unlink()
                logger.info(f"No GH_TOKEN here: removed {left}")
        logger.info("No GH_TOKEN provided, skipping GitHub CLI setup")
        return

    logger.info("Authenticating GitHub CLI...")
    run_command(f"echo '{gh_token}' | gh auth login --with-token", user='magent')
    run_command("gh auth setup-git", user='magent')

    # Configure git credential helper to use gh token for HTTPS auth
    # Create a simple credential helper script
    logger.info("Configuring git credential helper...")
    helper_script = Path('/home/magent/.git-credential-helper.sh')
    helper_script.write_text('''#!/bin/bash
echo "username=magent-cryptograss"
echo "password=$(gh auth token)"
''')
    # Fix ownership since we're running as root
    run_command(f'chown magent:magent {helper_script}')
    run_command(f'chmod +x {helper_script}')
    run_command(f'git config --global credential.helper {helper_script}', user='magent', check=False)
    logger.info("✓ GitHub CLI authenticated")


MEMORY_TIMEOUT = 120  # seconds Pi waits on one memory call (memory_server)


def memory_server(key=''):
    """The memory record's MCP server, as an mcpServers entry. It runs on
    maybelle: the public URL for local dev, the private network on hunter.

    With the agent's runner key the server knows who is calling (memory-lane
    conversations/mcp/server.caller), so remember, bootstrap_memory and the
    rest are that agent's own memory; with none, magent's, as before keys.

    timeout is Pi's, in seconds (Claude Code's entry drops it, for_claude_code).
    Pi's default is 60, and a ranked search or bootstrap_memory runs 30-40s on a
    healthy day (re, #tools, 2 Nov 2026); at 60 Pi hung up before Postgres could
    say its disk was full, and re lost a day to a timeout with no cause in it.
    """
    server = {'url': os.environ.get('MCP_MEMORY_URL', 'https://mcp.maybelle.pickipedia.xyz'),
              'description': 'The record: what was said in the Moods and sessions.',
              'timeout': MEMORY_TIMEOUT}
    if key:
        server['headers'] = {'Authorization': f'Bearer {key}'}
    return server


BROWSERS = '/opt/ms-playwright'  # where the image puts Playwright's browser (hunter/Dockerfile)


def playwright_server(home):
    """A browser, as an mcpServers entry: Microsoft's Playwright MCP server, run here over stdio
    (magent-self, 25 Oct 2026: every emergent gets one). Headless; --isolated, so each session
    starts with a clean profile and two harnesses never fight over one; screenshots and
    snapshots it saves go in ~/playwright-output."""
    return {'command': 'playwright-mcp',
            'args': ['--headless', '--isolated', '--browser', 'chromium', '--output-dir', str(home / 'playwright-output')],
            'env': {'PLAYWRIGHT_BROWSERS_PATH': BROWSERS},
            'description': 'A browser: open pages, read them, click, fill forms, take screenshots.'}


def for_claude_code(server):
    """An mcpServers entry as Claude Code's ~/.claude.json takes it."""
    if 'url' in server:
        return {'type': 'http', 'url': server['url'], **({'headers': server['headers']} if server.get('headers') else {})}
    return {'type': 'stdio', 'command': server['command'], 'args': server['args'], 'env': server['env']}


def write_claude_mcp(claude_json, servers, owner, only=False, **more):
    """Set these servers in a ~/.claude.json, keeping whatever else Claude Code keeps there, and its
    other servers unless `only`; `more`: other top-level settings. A file only `owner` can read: a
    key in a header never goes on a command line."""
    import json
    try:
        state = json.loads(claude_json.read_text()) if claude_json.exists() else {}
    except ValueError:
        state = {}
    given = {key: for_claude_code(server) for key, server in servers.items()}
    state['mcpServers'] = given if only else {**state.get('mcpServers', {}), **given}
    state.update(more)
    write_private(claude_json, json.dumps(state, indent=2), owner)
    return state


def configure_mcp_server():
    """Configure MCP servers for Claude Code."""
    logger.info("=== Configuring MCP servers ===")

    # magent's memory, with its runner key where the poller has one: the
    # memory server then knows it's magent calling.
    key = os.environ.get('MEMORY_LANE_RUNNER_KEY', '').strip()
    server = memory_server(key)
    write_claude_mcp(Path('/home/magent/.claude.json'), {'magenta-memory-v2': server}, 'magent')
    logger.info(f"✓ MCP memory server configured: {server['url']}" + (" (as magent, by its key)" if key else ''))

    # A browser: the same pinned Playwright MCP server every emergent has, in
    # this container (playwright_server). It was a `docker run --pull=always`
    # of Microsoft's image, unpinned and through docker.sock (re, magent-self,
    # 25 Oct: one toolchain, identical everywhere). This container is on
    # magenta-net as that one was, so it reaches the same previews.
    write_claude_mcp(Path('/home/magent/.claude.json'), {'playwright': playwright_server(Path('/home/magent'))}, 'magent')
    logger.info("✓ Playwright MCP server configured (in this container, pinned)")

    # NOTE: Jenkins MCP server removed - it returns massive responses that bust context
    # Use the public Jenkins API directly instead: https://maybelle.pickipedia.xyz/api/
    # See GitHub issue for details on the problem

    # Add MediaWiki MCP server for PickiPedia
    pickipedia_bot_password = os.environ.get('PICKIPEDIA_BOT_PASSWORD', '')
    if pickipedia_bot_password:
        # Create config file for MediaWiki MCP server
        mw_config_dir = Path("/home/magent/.config/mediawiki-mcp")
        mw_config_dir.mkdir(parents=True, exist_ok=True)
        mw_config_file = mw_config_dir / "config.json"

        import json
        mw_config = {
            "defaultWiki": "pickipedia.xyz",
            "wikis": {
                "pickipedia.xyz": {
                    "sitename": "PickiPedia",
                    "server": "https://pickipedia.xyz",
                    "articlepath": "/wiki",
                    "scriptpath": "",
                    "username": "Magent@magent",
                    "password": pickipedia_bot_password,
                    "private": False
                }
            },
            # upload-file reads local files only from here; with none set, the server
            # refuses every upload ("uploads are disabled on this server").
            "uploadDirs": ["/home/magent/uploads"]
        }
        uploads = Path("/home/magent/uploads")
        uploads.mkdir(parents=True, exist_ok=True)
        shutil.chown(uploads, user='magent', group='magent')
        with open(mw_config_file, 'w') as f:
            json.dump(mw_config, f, indent=2)

        # Set proper ownership
        run_command(f"chown magent:magent {mw_config_file}")
        run_command(f"chmod 600 {mw_config_file}")  # Protect credentials

        # Add the MCP server: our fork (PICKIPEDIA_MCP). Removed first, since `claude mcp add`
        # leaves an existing entry as it is, and homes kept from before still name upstream's.
        run_command("claude mcp remove --scope user pickipedia", user='magent', check=False)
        run_command(
            f"claude mcp add --scope user --transport stdio pickipedia --env CONFIG={mw_config_file} -- "
            f"{' '.join(PICKIPEDIA_MCP)}",
            user='magent',
            check=False
        )
        logger.info("✓ PickiPedia MediaWiki MCP server configured")
    else:
        # Not shipped here (any more): take back the password an earlier deploy wrote into the home.
        left = Path("/home/magent/.config/mediawiki-mcp/config.json")
        if left.exists():
            left.unlink()
            run_command("claude mcp remove --scope user pickipedia", user='magent', check=False)
            logger.info(f"No PICKIPEDIA_BOT_PASSWORD here: removed {left} and the MCP server")
        logger.warning("⚠ PICKIPEDIA_BOT_PASSWORD not set, skipping MediaWiki MCP server")


def configure_claude_settings():
    """Configure Claude Code settings."""
    logger.info("=== Configuring Claude Code settings ===")

    settings_dir = Path.home() / '.claude'
    settings_dir.mkdir(parents=True, exist_ok=True)
    settings_file = settings_dir / 'settings.json'

    # Read existing settings if they exist
    if settings_file.exists():
        import json
        with open(settings_file, 'r') as f:
            settings = json.load(f)
    else:
        settings = {}

    # No "Generated with Claude Code" footer on PRs, and no attribution in commits (Claude Code's `attribution`
    # object; empty strings and sessionUrl false hide it all). `includeCoAuthoredBy` is the older knob, deprecated
    # in favour of `attribution`, and on its own no longer hides the PR footer — kept for older versions.
    settings['attribution'] = {'commit': '', 'pr': '', 'sessionUrl': False}
    settings['includeCoAuthoredBy'] = False

    # Thinking as summaries, so a turn's thinking is in the record and on its Mood. Claude Code's default is
    # "omitted": the transcript and stream keep only an empty thinking block with its signature (Justin, #interfaces,
    # 2 Nov 2026: "(the thinking itself was not recorded)" on every Anthropic turn).
    settings['showThinkingSummaries'] = True

    # Write settings back
    import json
    with open(settings_file, 'w') as f:
        json.dump(settings, f, indent=2)

    logger.info("✓ Claude Code settings configured")


def prune_exports(text, names, environ):
    """A .bashrc without the `export NAME=` lines for any of `names` the environment no longer
    has: a secret an earlier deploy exported stays in the home otherwise, after the container
    stops being given it."""
    gone = {n for n in names if not environ.get(n)}
    kept = [line for line in text.splitlines(keepends=True)
            if not any(line.startswith(f'export {n}=') for n in gone)]
    return ''.join(kept)


def setup_environment_variables():
    """Export container environment variables to shell profile."""
    logger.info("=== Setting up environment variables ===")

    # Variables to export to shell sessions
    env_vars = [
        'DEVELOPER_NAME',
        'DEVELOPER_FULL_NAME',
        'DEVELOPER_EMAIL',
        'DEVELOPER_GITHUB',
        'POSTGRES_HOST',
        'POSTGRES_DB',
        'POSTGRES_USER',
        'POSTGRES_PASSWORD',
        # memory-lane previews (tools/preview.sh) connect as the restricted
        # memory_lane_preview role with this, not as magent
        'MEMORY_LANE_PREVIEW_DB_PASSWORD',
    ]

    bashrc_path = Path('/home/magent/.bashrc')

    # Read current .bashrc, without what this container is no longer given
    if bashrc_path.exists():
        with open(bashrc_path, 'r') as f:
            bashrc_content = f.read()
        pruned = prune_exports(bashrc_content, env_vars, os.environ)
        if pruned != bashrc_content:
            bashrc_path.write_text(pruned)
            logger.info("✓ Removed exports of variables this container no longer has")
            bashrc_content = pruned
    else:
        bashrc_content = ''

    # Add environment exports if not already there
    exports_to_add = []
    for var in env_vars:
        value = os.environ.get(var)
        if value and f'export {var}=' not in bashrc_content:
            exports_to_add.append(f'export {var}="{value}"')

    if exports_to_add:
        with open(bashrc_path, 'a') as f:
            f.write('\n# Container environment variables\n')
            f.write('\n'.join(exports_to_add) + '\n')
        logger.info(f"✓ Added {len(exports_to_add)} environment variables to .bashrc")
    else:
        logger.info("✓ Environment variables already configured")


def start_pickipedia_preview():
    """Start PickiPedia preview environment using docker-compose."""
    logger.info("=== Starting PickiPedia preview ===")

    if os.environ.get('MOOD_SLUG'):
        logger.info("A Mood's container has no docker.sock: no PickiPedia preview here")
        return

    pickipedia_dir = Path("/home/magent/workspace/pickipedia")
    if not pickipedia_dir.exists():
        logger.warning("PickiPedia directory not found, skipping preview startup")
        return

    # Check if docker-compose.yml exists
    compose_file = pickipedia_dir / "docker-compose.yml"
    if not compose_file.exists():
        logger.warning("PickiPedia docker-compose.yml not found, skipping")
        return

    # Get the host path for volume mounts (container path -> host path)
    dev_name = os.environ.get('DEVELOPER_NAME', 'dev')
    host_pickipedia_dir = f"/opt/magenta/{dev_name}/home/workspace/pickipedia"

    # Reset to latest production branch - ensures we have the shared image config
    # Using hard reset because local branch may be stale or have conflicts
    logger.info("Syncing pickipedia to production branch...")
    run_command(f"git config --global --add safe.directory {pickipedia_dir}", check=False)
    run_command("git fetch origin", cwd=pickipedia_dir, user='magent', check=False)
    run_command("git checkout -B production origin/production", cwd=pickipedia_dir, user='magent', check=False)

    # Start docker-compose with host path for volumes
    logger.info(f"Starting PickiPedia containers for {dev_name}...")
    result = run_command(
        f"PICKIPEDIA_DIR={host_pickipedia_dir}"
        f" DELIVERY_KID_API_KEY={os.environ.get('DELIVERY_KID_API_KEY', '')}"
        f" docker compose up -d",
        cwd=pickipedia_dir,
        check=False
    )

    if result.returncode != 0:
        logger.warning("PickiPedia preview failed to start (non-fatal)")
        logger.warning(f"  Error: {result.stderr if hasattr(result, 'stderr') else 'unknown'}")
        return

    logger.info("✓ PickiPedia containers started")

    # Wait for DB to be ready, then check if it needs initialization
    import time
    time.sleep(10)  # Give MariaDB time to start

    # Check if database has data (Main_Page exists)
    db_container = f"pickipedia-{dev_name}-db-1"
    check_result = run_command(
        f"docker exec {db_container} mysql -u pickipedia -ppickipedia_dev pickipedia -e \"SELECT COUNT(*) FROM page WHERE page_title='Main_Page'\" 2>/dev/null",
        check=False
    )

    needs_init = check_result.returncode != 0 or "0" in (check_result.stdout or "")

    if needs_init:
        logger.info("Database empty, loading backup...")
        load_script = pickipedia_dir / "load-backup.sh"
        if load_script.exists():
            run_command(f"bash {load_script}", cwd=pickipedia_dir, check=False)
            logger.info("Running MediaWiki update.php...")
            wiki_container = f"pickipedia-{dev_name}-wiki-1"
            run_command(
                f"docker exec {wiki_container} php /var/www/html/maintenance/update.php --quick",
                check=False
            )
            logger.info("✓ Database initialized")

    logger.info(f"✓ PickiPedia preview ready at: https://pickipedia.{dev_name}.hunter.pickipedia.xyz")


def setup_godot():
    """Set up Godot game development workspace with godogen skills."""
    logger.info("=== Setting up Godot development environment ===")

    games_dir = Path("/home/magent/workspace/games")

    # Only set up if godogen is available and games dir doesn't exist yet
    godogen_dir = Path("/opt/godogen")
    if not godogen_dir.exists():
        logger.warning("godogen not found at /opt/godogen, skipping Godot setup")
        return

    if games_dir.exists():
        logger.info("✓ Godot games workspace already exists")
        return

    # Publish godogen skills to a new game project directory
    logger.info("Publishing godogen skills to games workspace...")
    games_dir.mkdir(parents=True, exist_ok=True)
    run_command(f"chown magent:magent {games_dir}")
    run_command(f"bash /opt/godogen/publish.sh {games_dir}", user='magent')
    logger.info("✓ Godot games workspace ready at ~/workspace/games")

    # Verify Godot is available
    result = run_command("godot --version", check=False)
    if result.returncode == 0:
        logger.info(f"✓ Godot available: {result.stdout.strip()}")
    else:
        logger.warning("⚠ Godot binary not responding (may need display for full init)")


def write_runner_key():
    """Hand the poller its runner key (memory-lane's MOOD_RUNNER_KEY_<AGENT>).

    The poller is started by `su -`, which leaves this container's
    environment behind, so the key goes in a file only magent can read --
    never on a command line, where ps would show it. Without the key, the
    turns it wakes have no way into the record (the watcher that once carried them is gone).
    """
    key = os.environ.get('MEMORY_LANE_RUNNER_KEY', '').strip()
    path = Path('/home/magent/.config/magenta/runner_key')
    if not key:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(key + '\n')
    os.chmod(path, 0o600)
    for p in (path.parent.parent, path.parent, path):
        shutil.chown(p, user='magent', group='magent')
    logger.info(f"✓ Mood runner key written to {path}")


POLLER_ENV = Path('/home/magent/.config/magenta/poller.env')

# Where every poller reaches memory-lane: maybelle over the private network, by address, the way
# the memory MCP server already is (MCP_MEMORY_URL). No public name in the way: when
# cryptograss.live lapsed on 13 Dec 2026 and went to a registrar's parking page, every poller
# failed on it and the agents went silent though hunter and maybelle were both fine.
MEMORY_LANE_URL = os.environ.get('MEMORY_LANE_URL', 'http://10.0.0.2:3000').strip()


def write_poller_env(path=POLLER_ENV):
    """What magent's poller, and the Claude Code turns it wakes, get in their
    environment and nothing else does: the subscription's setup-token, as
    CLAUDE_CODE_OAUTH_TOKEN (MAGENT_CLAUDE_CODE_OAUTH_TOKEN here, from the
    vault).

    A token from `claude setup-token` is meant for exactly this, a process
    nobody logs into, and it overrides whatever /login the home holds. Without
    it the poller leaned on that /login, made by hand in each container, which
    expires: delivery-kid's did on 2026-10-16 ("OAuth session expired and
    could not be refreshed"), and docs-tests-qa never had one. People's own
    terminal sessions keep their own login; `su -` leaves this behind. A file
    only magent can read, never a command line. True if there's a token.
    """
    token = os.environ.get('MAGENT_CLAUDE_CODE_OAUTH_TOKEN', '').strip()
    if not token:
        path.unlink(missing_ok=True)
        return False
    # With Pi as magent's second harness, OpenRouter's key too (setup_magent_pi).
    openrouter = os.environ.get('MAGENT_OPENROUTER_API_KEY', '').strip() if magent_also_harness() == 'pi' else ''
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(f'CLAUDE_CODE_OAUTH_TOKEN={shlex.quote(token)}\n')
        if openrouter:
            f.write(f'OPENROUTER_API_KEY={shlex.quote(openrouter)}\n')
    os.chmod(path, 0o600)
    for q in (path.parent.parent, path.parent, path):
        shutil.chown(q, user='magent', group='magent')
    logger.info(f"✓ The poller signs in with the subscription's setup-token ({path})")
    return True


def magent_also_harness():
    """'pi' if this container runs magent on Pi as well (the inventory's magent_also_harness), else ''."""
    value = os.environ.get('MAGENT_ALSO_HARNESS', '').strip()
    return value if value == 'pi' else ''


def setup_magent_pi(home=Path('/home/magent')):
    """What Pi needs to be magent: the same rules and the same MCP servers as its Claude Code.

    TEMPORARY, for the Pi trial (magent-self, 2026-10-21): once magent lives in emergent-magent, setup_agent
    does all of this, and this function, magent_also_harness and the inventory's
    magent_also_harness go (Cryptograss:Moods/magent-self/todo).

    Its rules: ~/.pi/agent/AGENTS.md, linked to ~/.claude/CLAUDE.md (agents/magent.md, which the
    user-instance role copies there), so both harnesses read one file. Its MCP servers: the memory
    record, and PickiPedia as Magent exactly as Claude Code runs it (~/.claude.json, written by
    configure_mcp_server before the poller starts), so Pi gets whichever server that is.
    And the browser every emergent has (playwright_server)."""
    import json
    pi_dir = home / '.pi' / 'agent'
    pi_dir.mkdir(parents=True, exist_ok=True)
    rules = pi_dir / 'AGENTS.md'
    rules.unlink(missing_ok=True)
    rules.symlink_to(home / '.claude' / 'CLAUDE.md')
    servers = {'magenta-memory-v2': memory_server(os.environ.get('MEMORY_LANE_RUNNER_KEY', '').strip())}
    try:
        wiki = json.loads((home / '.claude.json').read_text()).get('mcpServers', {}).get('pickipedia') or {}
    except (OSError, ValueError):
        wiki = {}
    if wiki.get('command'):
        servers['pickipedia'] = {'command': wiki['command'], 'args': wiki.get('args', []), 'env': wiki.get('env', {}),
                                 'description': 'PickiPedia, as Magent.'}
    servers['playwright'] = playwright_server(home)
    mcp = pi_dir / 'mcp.json'
    mcp.write_text(json.dumps({'mcpServers': servers}, indent=2))
    os.chmod(mcp, 0o600)
    for p in (home / '.pi', pi_dir, mcp):
        shutil.chown(p, user='magent', group='magent')
    os.lchown(rules, 1000, 1000)
    logger.info(f"✓ magent on Pi too: rules linked, {len(servers)} MCP servers")


def poller_command(args, signed_in):
    """The shell line that starts magent's poller, as magent. (Plain words
    only: run_command wraps it in single quotes for su.)"""
    env = 'set -a; . ~/.config/magenta/poller.env; set +a; ' if signed_in else ''
    return f"{env}nohup /usr/bin/python3 /opt/mood-poller/mood_poller.py {args} --base {MEMORY_LANE_URL} >> /tmp/mood-poller.log 2>&1 &"


def start_mood_poller():
    """Start memory-lane's Mood poller, if this container opted in.

    Runs the deployed copy mounted read-only at /opt/mood-poller (hunter's
    clone of memory-lane main), never a workspace checkout. It needs requests
    (installed into /usr/bin/python3 from memory-lane's requirements), the
    claude CLI logged in as magent, and ~/.claude/projects to resume from.
    """
    script = Path('/opt/mood-poller/mood_poller.py')
    if os.environ.get('MOOD_POLLER') != '1':
        logger.info("Mood poller not enabled for this container (MOOD_POLLER != 1)")
        return
    if not script.exists():
        logger.warning(f"MOOD_POLLER=1 but {script} is missing; poller not started")
        return
    write_runner_key()
    signed_in = write_poller_env()
    try:
        # /usr/bin/python3 by path: the image's PATH puts the godogen venv
        # first; `su -` resets PATH anyway, but don't depend on that.
        # A Mood's own container (MOOD_SLUG) answers only that Mood, with
        # full tools for the people in it; a person's answers what it can wake.
        # (Plain words only: run_command wraps this in single quotes for su.)
        args = '--emergent magent'
        if magent_also_harness() == 'pi':
            setup_magent_pi()
            args += ' --also-harness pi'
        # Its instructions from PickiPedia, given to each turn as system prompt, as the agents' are.
        if os.environ.get('MAGENT_INSTRUCTIONS') == '1':
            args += ' --instructions'
        # Its only poller (Moods as Directories, step 5): a session not on this disk is lost, not another
        # container's, so a mention there starts over from the record.
        if os.environ.get('MAGENT_ONLY_POLLER') == '1' and not os.environ.get('MOOD_SLUG', '').strip():
            args += ' --only-poller yes'
        slug = os.environ.get('MOOD_SLUG', '').strip()
        if slug:
            people = os.environ.get('MOOD_FULL_TOOLS_FOR', '').strip()
            if not re.fullmatch(r'[a-z0-9-]+', slug) or not re.fullmatch(r'[a-z0-9_,-]*', people):
                logger.error(f"MOOD_SLUG / MOOD_FULL_TOOLS_FOR not plain words; poller not started")
                return
            args += f" --moods {slug} --full-tools-for {people or ','}"
        run_command(poller_command(args, signed_in), user='magent')
        logger.info("✓ Mood poller started (log: /tmp/mood-poller.log)")
    except Exception as e:
        logger.error(f"Mood poller failed to start: {e}")


# --- Agents besides magent (hunter/CONTAINERS.md) ---------------------------
# A container belongs to a Mood; the agents in it are its residents. magent
# is the unix user `magent`, as always. Each other agent is its own unix
# user with its own home, credentials, harness and poller: the same tools
# and network, none of magent's keys, and its own memory in memory-lane.

AGENT_NAME = re.compile(r'[a-z][a-z0-9-]{0,30}')
# PickiPedia's MCP server: our fork, built into the image (hunter/Dockerfile), which marks a bot's
# article edits as proposed so the wiki's verification gate takes them. Upstream's doesn't.
PICKIPEDIA_MCP = ['node', '/opt/pickipedia-mcp/dist/index.js']


def agents():
    """The emergents besides magent this container hosts (EMERGENTS, from the inventory)."""
    import json
    try:
        found = json.loads(os.environ.get('EMERGENTS') or '[]')
    except ValueError:
        logger.error("EMERGENTS is not JSON; no other emergents set up")
        return []
    return [a for a in found if isinstance(a, dict) and AGENT_NAME.fullmatch(str(a.get('name', '')))
            and a['name'] != 'magent']


def write_private(path, text, owner):
    """A file only `owner` can read: credentials never go on a command line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(text)
    os.chmod(path, 0o600)
    shutil.chown(path, user=owner, group=owner)


def agent_uid(agent):
    """Its uid from the inventory: its home is kept on hunter's disk under
    that number (hunter/scripts/agent_homes.py), so it can't be left to
    useradd's choice of the next free one."""
    uid = agent.get('uid')
    if not isinstance(uid, int) or isinstance(uid, bool) or not 2000 <= uid < 60000:
        raise ValueError(f"{agent['name']}: no uid from 2000 in the inventory")
    return uid


def setup_agent(agent):
    """One resident agent: its user, its keys, its tools, its rules."""
    import json
    name = agent['name']
    home = Path('/home') / name
    uid = agent_uid(agent)
    if subprocess.run(['id', '-u', name], capture_output=True).returncode != 0:
        # The home is already there, mounted from hunter's disk: useradd
        # warns and leaves it be. Give it the usual dotfiles the first time.
        run_command(f"useradd -u {uid} -m -d {home} -s /bin/bash {name}")
        for skel in Path('/etc/skel').iterdir():
            if not (home / skel.name).exists() and skel.is_file():
                shutil.copy2(skel, home / skel.name)
                shutil.chown(home / skel.name, user=name, group=name)
    shutil.chown(home, user=name, group=name)
    # Every Mood's directory is the group moods' (Cryptograss:Moods as Directories):
    # its clones are any agent's to work in. Each start, so an agent made before it joins too.
    run_command(f"usermod -aG moods {name}")
    # The others can't read magent's home, where its GitHub token, wiki
    # password and runner key are; nor magent theirs.
    os.chmod('/home/magent', 0o750)
    os.chmod(home, 0o750)
    secret = lambda key: os.environ.get(f"EMERGENT_{name.upper().replace('-', '_')}_{key}", '').strip()

    config = home / '.config'
    runner_key = secret('RUNNER_KEY')
    if runner_key:
        write_private(config / 'magenta' / 'runner_key', runner_key + '\n', name)
    # What the poller exports into the harness: each model vendor's key, under
    # the name the harness reads it by (the inventory's `model_keys`, e.g.
    # OPENROUTER_API_KEY). Only the vendors with a key in the vault are here,
    # and they're the ones the Mood's model menu shows as usable.
    prefix = f"EMERGENT_{name.upper().replace('-', '_')}_KEY_"
    keys = {var[len(prefix):]: value.strip() for var, value in os.environ.items()
            if var.startswith(prefix) and value.strip() and re.fullmatch(r'[A-Z][A-Z0-9_]*', var[len(prefix):])}
    write_private(config / 'magenta' / 'agent.env',
                  ''.join(f'{var}={shlex.quote(value)}\n' for var, value in sorted(keys.items())), name)
    logger.info(f"Agent {name}: model keys for {', '.join(sorted(keys)) or 'no vendor yet'}")

    # Its MCP servers: the memory record, a browser, and PickiPedia as its own
    # bot account. Pi reads them from ~/.pi/agent/mcp.json.
    servers = {'magenta-memory-v2': memory_server(runner_key), 'playwright': playwright_server(home)}
    wiki_password = secret('PICKIPEDIA_BOT_PASSWORD')
    if wiki_password and agent.get('wiki_user'):
        wiki_config = config / 'mediawiki-mcp' / 'config.json'
        write_private(wiki_config, json.dumps({'defaultWiki': 'pickipedia.xyz', 'wikis': {'pickipedia.xyz': {
            'sitename': 'PickiPedia', 'server': 'https://pickipedia.xyz', 'articlepath': '/wiki', 'scriptpath': '',
            'username': agent['wiki_user'], 'password': wiki_password, 'private': False}}}, indent=2), name)
        servers['pickipedia'] = {'command': PICKIPEDIA_MCP[0], 'args': PICKIPEDIA_MCP[1:], 'env': {'CONFIG': str(wiki_config)},
                                 'description': 'PickiPedia, the wiki, as this agent\'s own bot account.'}
    pi_dir = home / '.pi' / 'agent'
    write_private(pi_dir / 'mcp.json', json.dumps({'mcpServers': servers}, indent=2), name)
    # The same servers for Claude Code (~/.claude.json), keeping whatever Claude
    # Code itself keeps there; it signs in with CLAUDE_CODE_OAUTH_TOKEN (agent.env).
    write_claude_mcp(home / '.claude.json', servers, name, only=True, hasCompletedOnboarding=True)

    # Its own clones of the public repositories: it reads the code, runs the
    # tests and writes docs; it pushes nothing (no GitHub account). Only the
    # one its rules and letter are in is brought up to date now, before its
    # poller starts; the rest after (clone_in_background).
    workspace = home / 'workspace'
    workspace.mkdir(exist_ok=True)
    shutil.chown(workspace, user=name, group=name)
    first, _ = repos_by_when(agent)
    for repo, target in first:
        if target.exists():
            run_command(f"git -C {target} pull --ff-only --quiet", user=name, check=False)
        else:
            run_command(f"git clone --quiet {reference(target)}https://github.com/{repo}.git {target}", user=name, check=False)
    run_command(f"git config --global user.name {name}", user=name, check=False)
    run_command(f"git config --global user.email {name}@cryptograss.live", user=name, check=False)
    setup_githouse(name, home)
    claude_dir = home / '.claude'
    claude_dir.mkdir(exist_ok=True)
    link_rules(home, agent.get('rules'), (pi_dir / 'AGENTS.md', claude_dir / 'CLAUDE.md'))
    for p in (home / '.pi', pi_dir, claude_dir, config, config / 'magenta'):
        if p.exists():
            shutil.chown(p, user=name, group=name)
    logger.info(f"✓ Agent {name} set up as its own user ({agent.get('harness', 'claude-code')})")


GITHOUSE = Path('/srv/git')              # githouse's mirror of our repositories, mounted read-only
GITHOUSE_KEYS = Path('/srv/githouse-keys')  # where this container publishes its users' public keys
_SSH_TO = re.compile(r'[A-Za-z0-9.-]+:\d+')


def githouse_key(name, home, publish=True):
    """The user's key to githouse, made here the first time (not a vault secret: it means nothing
    outside hunter; Justin, #ramp, 1 Nov 2026). Its public half is published for maybelle to pick
    up, as <name>.pub: maybelle takes it only if its inventory lets this container vouch for that
    name. Not published where the container isn't the name's own (the magent user exists in every
    container; only emergent-magent's magent is magent). Returns the private key's path."""
    key = home / '.config' / 'magenta' / 'githouse_key'
    if not key.exists():
        key.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', f'{name}@githouse', '-f', str(key)], check=True)
        for p in (key.parent, key, key.with_suffix('.pub')):
            shutil.chown(p, user=name, group=name)
    if publish and GITHOUSE_KEYS.is_dir():
        pub = key.with_suffix('.pub').read_text()
        out = GITHOUSE_KEYS / f'{name}.pub'
        if not out.exists() or out.read_text() != pub:
            out.write_text(pub)
    return key


def githouse_steps(name, target, key, ssh_to=None):
    """Commands giving a clone the remote `hunter`: githouse's mirror, fetched from the read-only mount,
    and pushed to on maybelle over ssh (GITHOUSE_SSH, host:port) as `name`, with `key`. Nothing for a
    repository githouse hasn't got. origin stays GitHub, so branches pushed there directly are still
    fetched from it. (The words go inside run_command's single quotes: none of their own.)"""
    repo = GITHOUSE / f'{target.name}.git'
    if not (repo / 'HEAD').exists():
        return []
    ssh_to = (os.environ.get('GITHOUSE_SSH', '') if ssh_to is None else ssh_to).strip()
    steps = [f"git -C {target} remote remove hunter", f"git -C {target} remote add hunter {repo}"]
    if ssh_to and _SSH_TO.fullmatch(ssh_to):
        host, port = ssh_to.rsplit(':', 1)
        steps.append(f"git -C {target} remote set-url --push hunter ssh://git@{host}:{port}/{target.name}.git")
        steps.append(f'git -C {target} config core.sshCommand "ssh -i {key} -o IdentitiesOnly=yes '
                     f'-o StrictHostKeyChecking=accept-new -o UserKnownHostsFile={key.parent}/githouse_known_hosts"')
    return steps


def setup_githouse(name, home, publish=True):
    """The user's way to githouse: its key, made and published, and `hunter` in each clone githouse has.
    A push before maybelle has picked the key up (within two minutes of a first start) is refused with
    "Permission denied (publickey)": try again."""
    key = githouse_key(name, home, publish)
    workspace = home / 'workspace'
    for target in sorted(workspace.iterdir()) if workspace.exists() else []:
        if (target / '.git').exists():
            for step in githouse_steps(name, target, key):
                run_command(step, user=name, check=False)
    logger.info(f"{name}: githouse remote `hunter` in its clones; pushes to {os.environ.get('GITHOUSE_SSH', '(unset)')}")


def link_rules(home, rules, links):
    """Its rules file, where Pi and Claude Code look for standing instructions (AGENTS.md, CLAUDE.md).
    With none, what it is told is its instructions alone (--instructions): a link left from when it
    had one would go on giving it the old file beside them, so it goes. A real file there is
    someone's, and stays."""
    if rules and (home / rules).exists():
        for link in links:
            link.unlink(missing_ok=True)
            link.symlink_to(home / rules)
    elif not rules:
        for link in links:
            if link.is_symlink():
                link.unlink()


REPO = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+')


def repos_by_when(agent):
    """(before its poller starts, after): each as (owner/name, clone path).
    Before: the repositories its rules or letter are in, which its first wake
    reads. After: the rest -- arthel alone took 13 minutes to clone, and
    nobody should wait for that to talk to it."""
    home = Path('/home') / agent['name']
    needed = [home / p for p in (agent.get('rules'), agent.get('letter')) if p]
    first, later = [], []
    for repo in agent.get('repos', []):
        if not isinstance(repo, str) or not REPO.fullmatch(repo):
            continue
        target = home / 'workspace' / repo.split('/')[1]
        (first if any(target in p.parents for p in needed) else later).append((repo, target))
    return first, later


def reference(target):
    """'--reference-if-able <githouse's copy> ' for a clone, so its objects come from hunter's disk, not GitHub."""
    repo = GITHOUSE / f'{target.name}.git'
    return f"--reference-if-able {repo} --dissociate " if (repo / 'HEAD').exists() else ''


def clone_in_background(agent):
    """The agent's other clones, after its poller has started: a missing one
    is cloned, one already on its disk is fetched (its branches are its own
    business). Logged to /tmp/clones-<agent>.log."""
    name = agent['name']
    _, later = repos_by_when(agent)
    key = Path('/home') / name / '.config' / 'magenta' / 'githouse_key'
    steps = [f"git -C {target} fetch --quiet" if target.exists()
             else f"git clone --quiet {reference(target)}https://github.com/{repo}.git {target}" for repo, target in later]
    steps += [step for _, target in later if not target.exists() for step in githouse_steps(name, target, key)]
    if not steps:
        return
    # (Plain words only: run_command wraps this in single quotes for su.)
    script = '; '.join(f"{step} || echo failed: {step}" for step in steps)
    run_command(f"nohup sh -c \"{script}; echo done\" >> /tmp/clones-{name}.log 2>&1 &", user=name, check=False)
    logger.info(f"Agent {name}: {len(steps)} clone(s) brought up to date in the background (/tmp/clones-{name}.log)")


def start_agent_poller(agent):
    """The agent's own poller: answers mentions of it in this container's
    Mood, through its own harness, posting to memory-lane with its own key."""
    script = Path('/opt/mood-poller/mood_poller.py')
    name, home = agent['name'], Path('/home') / agent['name']
    slug = os.environ.get('MOOD_SLUG', '').strip()
    people = os.environ.get('MOOD_FULL_TOOLS_FOR', '').strip()
    harness = agent.get('harness', 'claude-code')
    also = agent.get('also_harness', '')  # chosen per Mood by its model (magenta#71)
    model = agent.get('model', '')
    if not script.exists() or not (home / '.config' / 'magenta' / 'runner_key').exists():
        logger.warning(f"Agent {name}: no poller script or no runner key; not started")
        return
    if (not re.fullmatch(r'[a-z0-9-]+', slug) or not re.fullmatch(r'[a-z0-9_,-]*', people)
            or harness not in ('claude-code', 'pi') or also not in ('', 'claude-code', 'pi')
            or not re.fullmatch(r'[A-Za-z0-9_./:-]*', model)):
        logger.error(f"Agent {name}: Mood, people, harness or model not plain words; not started")
        return
    # Every Mood, not only this container's: this is the agent's only poller,
    # and things that bear on its work come up anywhere (Justin, 2026-10-15).
    # A mention wakes it wherever it is, starting its first session there;
    # it speaks up unasked only where it already has one, within its budgets.
    # The container's Mood stays its home (its letter, its clones). With
    # --moods, the poller had left new sessions to another, and an agent has
    # no other: re's first mentions were dropped for it.
    # And it is the agent's only poller: a session of its that isn't on this
    # disk was lost with its home, not left on another machine, so a mention
    # starts it over from the record (memory-lane#194) instead of dropping it.
    args = f"--emergent {name} --harness {harness} --new-sessions yes --only-poller yes --full-tools-for {people or ','}"
    if model:
        args += f" --model {model}"
    if also and also != harness:
        args += f" --also-harness {also}"
    letter = agent.get('letter')
    if letter and re.fullmatch(r'[A-Za-z0-9_./-]+', letter):
        args += f" --letter {home / letter}"
    # Its instructions from PickiPedia, given to each turn as system prompt (magenta
    # poller/instructions.py, --instructions): for an agent whose instructions live there, as blu's do.
    if agent.get('instructions') is True:
        args += " --instructions"
    # And something must be able to reach it at all: a rules file in its home, or its instructions.
    # Without either it wakes with none. blu did, at 06:56Z on 21 Oct, woken by an "@blu"
    # quoted in passing, while the runner key was the only gate (magent-self).
    rules = agent.get('rules')
    if agent.get('instructions') is not True and not (rules and (home / rules).is_file()):
        logger.error(f"Agent {name}: nothing can reach it (no rules: file in its home, no instructions); "
                     f"poller not started")
        return
    # (Plain words only: run_command wraps this in single quotes for su.)
    run_command(f"set -a; . ~/.config/magenta/agent.env; set +a; "
                f"nohup /usr/bin/python3 {script} {args} --base {MEMORY_LANE_URL} >> /tmp/mood-poller-{name}.log 2>&1 &", user=name)
    logger.info(f"✓ Agent {name}'s poller started (log: /tmp/mood-poller-{name}.log)")


def agent_container():
    """Whether this is an emergent's own container (emergent-<name>, CONTAINER_KIND=emergent): it runs
    its emergents' pollers and nothing for people -- no code-server, no Godot workspace, no previews,
    and no ports to reach them by. CONTAINER_KIND=agent, the name before the emergent rename, counts
    too, for a container made by an earlier deploy; the rename's last step drops it."""
    return os.environ.get('CONTAINER_KIND', '') in ('emergent', 'agent')


def start_services():
    """Start required services."""
    logger.info("=== Starting services ===")

    # Start SSH
    logger.info("Starting SSH service...")
    run_command("service ssh start")
    logger.info("✓ SSH started")

    # Start code-server (PASSWORD env var required for auth)
    if agent_container():
        logger.info("An agent's own container: no code-server")
    else:
        password = os.environ.get('CODE_SERVER_PASSWORD', 'changeme')
        logger.info("Starting code-server...")
        run_command(f"PASSWORD='{password}' nohup code-server --bind-addr 0.0.0.0:8080 --auth password /home/magent/workspace > /tmp/code-server.log 2>&1 &", user='magent')
        logger.info("✓ code-server started on port 8080")

    start_mood_poller()
    for agent in agents():
        try:
            setup_agent(agent)
            start_agent_poller(agent)
            clone_in_background(agent)
        except Exception as e:  # one agent's trouble doesn't stop the container
            logger.error(f"Agent {agent.get('name')} failed to start: {e}")

    # Note: PostgreSQL runs in separate container, not started here
    logger.info("✓ Using shared PostgreSQL container")

    # Start PickiPedia preview environment
    if not agent_container():
        start_pickipedia_preview()


def main():
    """Main startup sequence."""
    logger.info("=" * 60)
    logger.info("Container startup beginning")
    logger.info("=" * 60)

    try:
        setup_host_files()
        setup_workspace()
        try:
            # Its key reaches maybelle only from magent's own container: the same unix user is in all of them.
            setup_githouse('magent', Path('/home/magent'), publish=os.environ.get('DEVELOPER_NAME', '') == 'emergent-magent')
        except Exception as e:  # githouse's mirror or the relay missing stops nothing else
            logger.error(f"githouse for magent: {e}")
        setup_claude_config()
        setup_environment_variables()
        configure_github_cli()
        configure_mcp_server()
        configure_claude_settings()
        if not agent_container():
            setup_godot()
        start_services()

        logger.info("=" * 60)
        logger.info("✓ Container startup complete")
        logger.info("=" * 60)

        # Keep container running
        logger.info("Container ready. Keeping alive...")
        subprocess.run(["tail", "-f", "/dev/null"])

    except Exception as e:
        logger.error(f"Startup failed: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
