#!/bin/bash
# Refresh hunter's SSH host key in maybelle's known_hosts
# Run this after wiping/rebuilding hunter. Both of hunter's names: hunter.pickipedia.xyz, and
# hunter.cryptograss.live, which maybelle still pins (cryptograss.live lapsed 13 Dec 2026).

set -e

echo "Refreshing hunter's SSH host key on maybelle..."
echo ""

# Remove old keys and add new ones
ssh root@maybelle.pickipedia.xyz '
    for h in hunter.pickipedia.xyz hunter.cryptograss.live; do
        ssh-keygen -R $h 2>/dev/null || true
        ssh-keygen -R $h,5.78.83.4 2>/dev/null || true
        ssh-keyscan -H $h >> /root/.ssh/known_hosts
    done

    # Also update for jenkins user
    docker exec jenkins bash -c "
        for h in hunter.pickipedia.xyz hunter.cryptograss.live; do
            ssh-keygen -R \$h 2>/dev/null || true
            ssh-keygen -R \$h,5.78.83.4 2>/dev/null || true
            ssh-keyscan -H \$h >> /var/jenkins_home/.ssh/known_hosts
        done
        chown 1000:1000 /var/jenkins_home/.ssh/known_hosts
    "
'

echo ""
echo "✓ Hunter host key refreshed on maybelle (root and jenkins user)"
