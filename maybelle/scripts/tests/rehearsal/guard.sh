#!/bin/bash
# The guard in front of the drop: what restore-memory.py does to a database that isn't empty.
source "$(dirname "$0")/rig.sh" || exit 1
D=$RR/d-new/magenta_memory_26765900.nomedia.dump
state() { q -c "SELECT 'left: ' || (SELECT count(*) FROM pg_tables WHERE schemaname='public') || ' tables'" 2>&1; q -c "SELECT '      ' || (SELECT count(*) FROM conversations_message) || ' messages, ' || (SELECT count(*) FROM media) || ' media, ' || (SELECT count(*) FROM moods) || ' moods, ' || (SELECT count(*) FROM settings) || ' settings, ' || (SELECT count(*) FROM conversation_participants) || ' participants'" 2>&1 | tail -1; }
one_message="INSERT INTO conversations_message (id, content, eth_block_offset, created_at, missing_from_markdown, is_sidechain, is_synthetic_error, is_retry, is_continuation_message, apparent_duplicate, sender_id) VALUES (gen_random_uuid(), '{\"text\": \"the only copy\"}', 0, now(), false, false, false, false, false, false, 're')"
one_picture="INSERT INTO media (sha256, mime, data, size, created_at, license) VALUES (encode(sha256('\\x01'::bytea), 'hex'), 'image/png', '\\x01', 1, now(), '')"

echo "== G1. one message, no media"
new_db; migrate $RR_NEW >/dev/null; q -q -c "$one_message"; restore $D; state
echo "== G2. one picture, no messages"
new_db; migrate $RR_NEW >/dev/null; q -q -c "$one_picture"; restore $D; state
echo "== G3. no messages or media, but a Mood, a setting and a person that only this database has"
new_db; migrate $RR_NEW >/dev/null
q -q -c "INSERT INTO moods (id, slug, title, description, created_at) VALUES (99, 'only-here', 'Only here', '', now())" \
     -c "INSERT INTO conversation_participants (name, participant_type) VALUES ('newcomer', 'human')" \
     -c "INSERT INTO settings (id, key, value, note, created_at, emergent_id, mood_id) VALUES (gen_random_uuid(), 'model', '\"opus\"', '', now(), 're', 99)"
restore $D | grep -E 'tables already|done|STOPPED|exit'; q -c "SELECT 'the Mood only this database had: ' || count(*) FROM moods WHERE slug = 'only-here'"
echo "== G4. tables, but no conversations_message among them"
new_db; q -q -c "CREATE TABLE something_else (id int)" -c "INSERT INTO something_else VALUES (1)"; restore $D; q -c "SELECT 'something_else rows left: ' || count(*) FROM something_else"
echo "== G5. the wrong database by name: Whirly's"
RR_DB=magenta_whirly q -q -c "CREATE TABLE IF NOT EXISTS rehearsal_only (id int)" -c "INSERT INTO rehearsal_only VALUES (1)"
python3 -I "$RESTORE_MEMORY" --db magenta_whirly --dump $D; echo "exit $?"; RR_DB=magenta_whirly q -c "SELECT 'rehearsal_only rows left: ' || count(*) FROM rehearsal_only"
