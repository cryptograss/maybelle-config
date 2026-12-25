#!/bin/bash
# The volumes old branches agents left behind (maybelle.yml, "The branches agent"): two a deploy until its
# keep_volumes was off. Run at the end of a deploy, which prints what this says.
#
# On 25 Dec 2026 Justin listed what the unused ones hold (#ops): 109 with `cache` alone (the agent's .jenkins), 103
# with `caches` and `workspace` (its workdir), 6 empty. And three that are not the agent's: a Redis dump, and two
# Jenkins homes, which may hold credentials. So never `docker volume prune` here. A volume goes only if all of:
#   - no container has it, running or stopped (and `docker volume rm` refuses one that does);
#   - nobody named it: its name is the 64 hex digits Docker gives;
#   - at its top there is exactly what an agent leaves, and nothing else.
# Anything else is kept, and named.
export LC_ALL=C
removed=0 failed=0 kept=()
for v in $(docker volume ls -q --filter dangling=true); do
    [[ $v =~ ^[0-9a-f]{64}$ ]] || { kept+=("$v"); continue; }
    dir=$(docker volume inspect --format '{{.Mountpoint}}' "$v" 2>/dev/null)
    # A folder that can't be read is not an empty one.
    if [ -z "$dir" ] || ! holds=$(ls -A "$dir" 2>/dev/null); then kept+=("$v"); continue; fi
    case "$holds" in
        '' | cache | $'caches\nworkspace')
            if docker volume rm "$v" >/dev/null 2>&1; then removed=$((removed + 1)); else failed=$((failed + 1)); fi ;;
        *) kept+=("$v") ;;
    esac
done
echo "Old agent volumes: $removed removed, $failed would not go, ${#kept[@]} unused ones that are not the agent's kept${kept:+: ${kept[*]:0:12}}"
