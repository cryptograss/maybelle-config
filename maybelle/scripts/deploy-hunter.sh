#!/bin/bash
#
# Deploy hunter from maybelle
# This script runs ON maybelle and handles the full deploy + Jenkins reporting
#
# The vault password is passed via stdin from the caller's laptop.
# The Jenkins reporter password is read from /root/.jenkins_reporter_password
#
# Usage from laptop:
#   echo "$ANSIBLE_VAULT_PASSWORD" | ssh root@maybelle.pickipedia.xyz /mnt/persist/maybelle-config/maybelle/scripts/deploy-hunter.sh [username] [--fresh-host]
#

set -o pipefail
# Note: NOT using 'set -e' because we want to handle errors explicitly

FRESH_HOST=false
REPO_DIR="/mnt/persist/maybelle-config"
JENKINS_REPORTER_FILE="/root/.jenkins_reporter_password"
TIMESTAMP=$(date +%Y%m%d-%H%M%S)
LOG_FILE="/mnt/persist/logs/hunter-deploy-${TIMESTAMP}.log"
VAULT_FILE="/tmp/vault_pass_$$"
HUNTER_HOST="hunter.pickipedia.xyz"

# Parse arguments: an optional username, then any of the flags in any order.
REPLAY=false
DEPLOY_USER="remote"
for arg in "$@"; do
    case "$arg" in
        --fresh-host) FRESH_HOST=true ;;
        # One-time recovery: the watcher re-ingests every existing JSONL line
        # at startup (idempotent by uuid). See jMyles/memory-lane#15.
        --replay)     REPLAY=true ;;
        --*)          echo "Unknown flag: $arg" >&2; exit 2 ;;
        *)            DEPLOY_USER="$arg" ;;
    esac
done

echo "============================================================"
echo "DEPLOY HUNTER FROM MAYBELLE"
if [ "$REPLAY" = true ]; then
    echo "(REPLAY - watcher will re-ingest every existing JSONL line)"
fi
if [ "$FRESH_HOST" = true ]; then
    echo "(FRESH HOST - will reset SSH keys)"
fi
echo "============================================================"
echo ""
echo "Deploy user: $DEPLOY_USER"
echo ""

# Read vault password from stdin
echo "Reading vault password from stdin..."
read -r VAULT_PASSWORD
if [ -z "$VAULT_PASSWORD" ]; then
    echo "ERROR: No vault password provided on stdin"
    exit 1
fi

# Write to temp file
echo "$VAULT_PASSWORD" > "$VAULT_FILE"
chmod 600 "$VAULT_FILE"
echo "✓ Vault password received"

# Ensure log directory exists
mkdir -p /mnt/persist/logs

# Cleanup function (keep logs, only remove vault file)
cleanup() {
    rm -f "$VAULT_FILE"
}
trap cleanup EXIT

# Get Jenkins reporter password
if [ -f "$JENKINS_REPORTER_FILE" ]; then
    REPORTER_PASS=$(cat "$JENKINS_REPORTER_FILE")
else
    echo "⚠ No Jenkins reporter password found, will skip reporting"
    REPORTER_PASS=""
fi

# Update repository
echo ""
echo "Updating maybelle-config repository..."
cd "$REPO_DIR"

# From githouse's copy on maybelle (the flip, 10 Nov 2026; Cryptograss:Moods/ramp/Plan, section 6):
# production there moves only by a signed merge, so a push to GitHub's, around githouse, never deploys.
# GitHub only before githouse has a copy (a cold start), and then it says so.
GITHOUSE_REPO=/mnt/persist/githouse/git/maybelle-config.git
if [ -f "$GITHOUSE_REPO/HEAD" ]; then
    # githouse's git user owns it; root may read it (githouse's role says why)
    git config --system --get-all safe.directory | grep -qxF "$GITHOUSE_REPO" ||
        git config --system --add safe.directory "$GITHOUSE_REPO"
    git remote set-url origin "$GITHOUSE_REPO"
    echo "✓ From githouse"
else
    git remote set-url origin https://github.com/cryptograss/maybelle-config.git
    echo "⚠ githouse has no maybelle-config here: from GitHub (a cold start only)"
fi

# Ensure we can fetch all branches (fixes shallow single-branch clones)
git remote set-branches origin '*'
if ! git fetch origin main production; then
    echo "ERROR: couldn't fetch main and production from $(git remote get-url origin)"
    exit 1
fi

# Hard reset to production (handles force pushes/rebases)
git checkout production 2>/dev/null || git checkout -b production origin/production
git reset --hard origin/production

# Check that production is not behind main
if ! git merge-base --is-ancestor origin/main origin/production; then
    echo "ERROR: production branch is behind main"
    echo "Please update production to include latest main changes"
    exit 1
fi
echo "✓ Repository updated"

# Handle fresh host SSH keys
if [ "$FRESH_HOST" = true ]; then
    echo ""
    echo "============================================================"
    echo "HANDLING FRESH HOST SSH KEYS"
    echo "============================================================"
    echo ""

    echo "Removing old SSH host keys for $HUNTER_HOST..."
    ssh-keygen -R "$HUNTER_HOST" 2>/dev/null || true
    echo "✓ Old host keys removed"

    echo ""
    echo "Fetching new SSH host key..."
    ssh-keyscan -H "$HUNTER_HOST" >> ~/.ssh/known_hosts 2>/dev/null
    echo "✓ New host key added to known_hosts"
fi

# Run ansible
echo ""
echo "============================================================"
echo "RUNNING ANSIBLE PLAYBOOK"
echo "============================================================"
echo ""

START_TIME=$(date +%s)
# Tell the Moods (memory-lane) it's under way: hunter's dot pulses, and a line says so.
"$REPO_DIR/maybelle/scripts/report-deploy.sh" hunter started "${DEPLOY_USER:-}"

cd "$REPO_DIR/hunter/ansible"

# Run ansible playbook
ANSIBLE_CMD="ansible-playbook --vault-password-file=\"$VAULT_FILE\" -i inventory.yml playbook.yml"
if [ "$REPLAY" = true ]; then
    ANSIBLE_CMD="$ANSIBLE_CMD -e watcher_replay_from_start=true"
fi

# On a drill's maybelle (shared/ansible/drill.yml), hunter is the drill's too: its name is pinned to 10.0.0.3 in
# /etc/hosts, on the drill's own private network.
if [ -e /etc/cryptograss-drill ]; then
    HUNTER_AT=$(getent ahostsv4 "$HUNTER_HOST" | awk 'NR==1 {print $1}')
    if [ "$HUNTER_AT" != "10.0.0.3" ]; then
        echo "ERROR: this is a drill, and $HUNTER_HOST is ${HUNTER_AT:-nowhere} here, not the drill's 10.0.0.3. Run chapter 1 first."
        exit 1
    fi
    echo "A DRILL: hunter at 10.0.0.3"
    ANSIBLE_CMD="$ANSIBLE_CMD -e @$REPO_DIR/shared/ansible/drill.yml"
fi

# The status of ansible, not of tee: without pipefail a failed run read as success.
set -o pipefail
if bash -c "$ANSIBLE_CMD" 2>&1 | tee "$LOG_FILE"; then
    DEPLOY_STATUS="success"
    EXIT_CODE=0
    echo ""
    echo "✓ Deployment complete"
else
    DEPLOY_STATUS="failure"
    EXIT_CODE=1
    echo ""
    echo "✗ Deployment failed"
fi

END_TIME=$(date +%s)
DURATION=$((END_TIME - START_TIME))
STATE=$([ "$EXIT_CODE" -eq 0 ] && echo finished || echo failed)
# The log on PickiPedia, as DrivingThatTrain (post-deploy-log.py): the whole
# of it if the deploy failed, a summary if not, every vault value taken out.
LOG_URL_FILE="/tmp/deploy_log_url_$$"
python3 "$REPO_DIR/maybelle/scripts/post-deploy-log.py" hunter "$STATE" "$LOG_FILE" \
    --vault-password-file "$VAULT_FILE" --by "${DEPLOY_USER:-}" --took "$DURATION" --url-file "$LOG_URL_FILE" || true
"$REPO_DIR/maybelle/scripts/report-deploy.sh" hunter "$STATE" "${DEPLOY_USER:-}" "$(cat "$LOG_URL_FILE" 2>/dev/null)"
rm -f "$LOG_URL_FILE"

echo ""
echo "============================================================"

# Report to Jenkins
if [ -n "$REPORTER_PASS" ]; then
    echo "Reporting to Jenkins..."

    # Read log, truncate if huge
    LOG_CONTENT=$(tail -c 50000 "$LOG_FILE" 2>/dev/null || echo "(no log)")

    COOKIE_JAR="/tmp/jenkins_cookies_$$"

    # Get CSRF crumb (and session cookie - crumb is tied to session)
    CRUMB=$(curl -s -c "$COOKIE_JAR" -u "reporter:$REPORTER_PASS" \
        "http://localhost:8080/crumbIssuer/api/json" \
        | python3 -c "import sys,json; print(json.load(sys.stdin)['crumb'])" 2>/dev/null)

    if [ -z "$CRUMB" ]; then
        echo "⚠ Could not get Jenkins crumb"
    else
        HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" \
            -b "$COOKIE_JAR" \
            -X POST \
            -u "reporter:$REPORTER_PASS" \
            -H "Jenkins-Crumb: $CRUMB" \
            --data-urlencode "DEPLOY_USER=$DEPLOY_USER" \
            --data-urlencode "DEPLOY_STATUS=$DEPLOY_STATUS" \
            --data-urlencode "DEPLOY_DURATION=$DURATION" \
            --data-urlencode "DEPLOY_LOG=$LOG_CONTENT" \
            "http://localhost:8080/job/deploy-hunter/buildWithParameters" \
            2>/dev/null || echo "000")

        if [ "$HTTP_CODE" = "201" ] || [ "$HTTP_CODE" = "200" ]; then
            echo "✓ Reported to Jenkins"
        else
            echo "⚠ Could not report to Jenkins (HTTP $HTTP_CODE)"
        fi
    fi

    rm -f "$COOKIE_JAR"
fi

echo ""
echo "Full deployment log saved to: $LOG_FILE"
echo ""
if [ $EXIT_CODE -eq 0 ]; then
    echo "✓ SUCCESS"
else
    echo "✗ FAILED"
fi

exit $EXIT_CODE
