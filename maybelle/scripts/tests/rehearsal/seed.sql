-- Made-up data for the restore rig: :n messages, :m media rows of :chunks * 16 bytes each.
-- Only tables and columns that memory-lane has had since before migration 0059, so it seeds older code too.
INSERT INTO conversation_participants (name, participant_type) VALUES ('justin', 'human'), ('magent', 'ai') ON CONFLICT DO NOTHING;
INSERT INTO thinking_entities (conversationparticipant_ptr_id, is_biological_human) VALUES ('justin', true), ('magent', false) ON CONFLICT DO NOTHING;
INSERT INTO moods (id, slug, title, description, created_at) VALUES (1, 'general', 'General', '', now()), (2, 'ops', 'Ops', '', now());
SELECT setval(pg_get_serial_sequence('moods', 'id'), 2) \g /dev/null

INSERT INTO conversations_message (id, content, eth_block_offset, created_at, missing_from_markdown, is_sidechain,
                                   is_synthetic_error, is_retry, is_continuation_message, apparent_duplicate, sender_id, mood_id)
SELECT gen_random_uuid(), jsonb_build_object('text', 'made-up message ' || g || ' ' || repeat(md5(g::text), 20)), 0,
       now() - (g || ' seconds')::interval, false, false, false, false, false, false,
       (ARRAY['justin', 'magent', 're', 'blu'])[1 + g % 4], 1 + g % 2
FROM generate_series(1, :n) g;

INSERT INTO conversations_thought (message_ptr_id, signature)
SELECT id, 'sig' FROM conversations_message ORDER BY id LIMIT :n / 10;

INSERT INTO media (sha256, mime, data, size, created_at, added_by_id, license, original_id)
SELECT encode(sha256(d), 'hex'), 'image/png', d, length(d), now(), 'justin', '', NULL
FROM (SELECT decode(string_agg(md5(g::text || '-' || i::text), ''), 'hex') AS d
      FROM generate_series(1, :m) g, generate_series(1, :chunks) i GROUP BY g) s;

INSERT INTO yarn_clips (clip, kept_at, media_id, still_id, caption, made_by_id)
SELECT gen_random_uuid(), now(), sha256, NULL, 'a made-up clip', 'justin' FROM media ORDER BY sha256 LIMIT 3;

INSERT INTO settings (id, key, value, note, created_at, emergent_id, set_by_id, mood_id)
VALUES (gen_random_uuid(), 'model', '"fable"', '', now(), 're', 'justin', 1);
