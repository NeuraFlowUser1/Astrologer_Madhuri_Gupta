-- Messages under format 3 (Project 005 session "Messages", plan session-3-4 §4.1, §4.2, §4.7, §4.9-§4.12; calls
-- C1-C9, C17, C30, C31): the message pack kept as settings, the outbox for WhatsApp, SMS and the team's emails
-- (`message_jobs`), the one queueing rule and the triggers that call it, the confirmation held until the Meet
-- link exists, the agency copy only on the document's word, course interests re-made (language, Turnstile,
-- limits, the teacher's notice, the thank-you, no owner notice), her change notices, "payment to review" and the
-- team's notices, channel readiness and the code switch in the read, and the two worker lanes.
-- Versions 1 and 2 are untouched: every new path is gated on a format 3 booking
-- (`service_snapshot->'settings_version'='3'`), a format 3 interest (`payload->>'format'='3'`) or the saved
-- document's `version` 3. Earlier migrations and saved records stay unchanged; functions change only by CREATE OR
-- REPLACE, each keeping its signature, owner and grants (public_read_channels becomes STABLE: it now reads the
-- outbox's connection and pack tables). Each re-made body names the latest copy it started from.
-- What a person receives is rendered by Python from the pack (message_pack.py); SQL only decides whether, to
-- whom, in which language, from which pack revision and with which templates a message is made.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- =====================================================================================================
-- A. The stores (plan §4.1, §4.2; interfaces §5, with its "Changes" 1-2).
-- =====================================================================================================

-- A1. The message pack (C1): every word, template id and the website's name as settings. The newest row is the
-- current pack; earlier rows are change record (removed 12 months after they were replaced, 055). Python
-- (message_pack.parse) judges the whole pack before the team's step loads it; SQL repeats what the database
-- itself relies on (A8).
CREATE TABLE appointment_system.message_packs(
 revision integer PRIMARY KEY CHECK(revision>0),
 digest text NOT NULL CHECK(digest ~ '^[a-f0-9]{64}$'),
 pack jsonb NOT NULL CHECK(jsonb_typeof(pack)='object' AND pack->>'digest' IS NOT DISTINCT FROM digest),
 loaded_at timestamptz NOT NULL DEFAULT now(),
 reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 3 AND 500 AND reason !~ '[[:cntrl:]]'));

-- A2. A channel's connection as the team's step recorded it (plan §4.3): `ready` after one harmless
-- authenticated MSG91 read, `disconnected` after the team's disconnect. `mode` is the mode the deployed values
-- declared at that step (the worker applies the mode itself on every send, §4.5). No secret is ever stored.
CREATE TABLE appointment_system.message_connections(
 channel text PRIMARY KEY CHECK(channel IN ('whatsapp','sms')),
 state text NOT NULL CHECK(state IN ('ready','disconnected')),
 mode text NOT NULL CHECK(mode IN ('practice','live')),
 sender text CHECK(sender IS NULL OR sender ~ '^\+?[A-Za-z0-9]{1,20}$'),
 checked_at timestamptz NOT NULL DEFAULT now());

-- A3. The outbox (plan §4.2, C5). One row per subject x revision x event x kind x recipient x channel; `held` and
-- `not_sent` rows are never due; `pending` rows are due at `next_attempt_at`. `message_state` (interfaces
-- "Changes" 2) is the pack's index state (w.md §1.4), derived once here at queue time; `template_keys` and
-- `pack_revision` freeze which words the message uses, `snapshot` the facts it is written from, so a later pack
-- or booking change never changes a queued message. `values_ciphertext` is the code SMS's only (the code,
-- encrypted by Python; erased once the row ends). `destination_digest` is sha256 of the real destination; the
-- destination itself is resolved at claim time. Subject `code` (interfaces "Changes" 1): the visitor's phone
-- code, on its own lane. No foreign keys on purpose: bookings are never removed and interests are erased in
-- place (055), and the backup restores tables in any order. Never deleted except by retention (055).
CREATE TABLE appointment_system.message_jobs(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 subject text NOT NULL CHECK(subject IN ('booking','interest','team','code')),
 booking_id uuid,
 request_id uuid,
 provider_id text CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 revision integer NOT NULL DEFAULT 1 CHECK(revision>0),
 event_key text NOT NULL DEFAULT '' CHECK(length(event_key)<=200 AND event_key !~ '[[:cntrl:][:space:]]'),
 kind text NOT NULL CHECK(kind ~ '^[A-Za-z]{1,40}$'),
 recipient text NOT NULL CHECK(recipient IN ('visitor','her','team')),
 channel text NOT NULL CHECK(channel IN ('whatsapp','sms','email')),
 lane text NOT NULL CHECK(lane IN ('verification_sms','messages')),
 language text NOT NULL CHECK(language IN ('en','hi')),
 message_state text NOT NULL CHECK(message_state ~ '^(-|[a-z]+(\+[a-z]+)*)$'),
 template_keys text[] CHECK(template_keys IS NULL OR cardinality(template_keys) BETWEEN 1 AND 20),
 pack_revision integer,
 snapshot jsonb CHECK(snapshot IS NULL OR jsonb_typeof(snapshot)='object'),
 values_ciphertext text CHECK(values_ciphertext IS NULL OR length(values_ciphertext) BETWEEN 100 AND 8192),
 destination_digest text CHECK(destination_digest ~ '^[a-f0-9]{64}$'),
 state text NOT NULL CHECK(state IN ('pending','held','processing','sent','delivery_unknown','failed','not_sent','suppressed')),
 not_sent_reason text CHECK(not_sent_reason IN ('channel_off','cell_off','not_connected','message_pack_missing',
  'template_unregistered','no_destination','daily_limit','message_mode_missing','practice_recipients_missing')),
 delivery text CHECK(delivery IN ('delivered','read','failed')),
 redirected boolean NOT NULL DEFAULT false,
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts>=0),
 next_attempt_at timestamptz,
 lease_token uuid,
 lease_expires_at timestamptz,
 provider_request_id text CHECK(length(provider_request_id) BETWEEN 1 AND 200 AND provider_request_id !~ '[[:cntrl:][:space:]]'),
 last_error_code text CHECK(last_error_code ~ '^[a-z0-9_]{1,80}$'),
 created_at timestamptz NOT NULL DEFAULT now(),
 sent_at timestamptz,
 CONSTRAINT message_jobs_subject_ids CHECK(
  (subject='booking' AND booking_id IS NOT NULL AND request_id IS NULL) OR
  (subject='interest' AND request_id IS NOT NULL AND booking_id IS NULL) OR
  (subject IN ('team','code') AND booking_id IS NULL AND request_id IS NULL)),
 CONSTRAINT message_jobs_team_by_email CHECK((recipient='team')=(channel='email')),
 CONSTRAINT message_jobs_code_lane CHECK((lane='verification_sms')=(subject='code')
  AND (subject<>'code' OR (kind='code' AND channel='sms' AND recipient='visitor' AND event_key LIKE 'challenge:%'))),
 CONSTRAINT message_jobs_not_sent_reason CHECK((state='not_sent')=(not_sent_reason IS NOT NULL)),
 CONSTRAINT message_jobs_words CHECK(state='not_sent' OR (template_keys IS NOT NULL AND pack_revision IS NOT NULL)),
 CONSTRAINT message_jobs_due_time CHECK(state NOT IN ('pending','processing') OR next_attempt_at IS NOT NULL),
 CONSTRAINT message_jobs_lease CHECK((lease_token IS NULL)=(lease_expires_at IS NULL) AND (state<>'processing' OR lease_token IS NOT NULL)),
 CONSTRAINT message_jobs_sent_time CHECK((sent_at IS NOT NULL)=(state='sent')),
 CONSTRAINT message_jobs_report CHECK(delivery IS NULL OR provider_request_id IS NOT NULL),
 CONSTRAINT message_jobs_one UNIQUE NULLS NOT DISTINCT (subject,booking_id,request_id,provider_id,revision,event_key,kind,recipient,channel));
CREATE INDEX message_jobs_due ON appointment_system.message_jobs(lane,next_attempt_at) WHERE state IN ('pending','processing');
CREATE INDEX message_jobs_booking ON appointment_system.message_jobs(booking_id,revision) WHERE booking_id IS NOT NULL;
CREATE INDEX message_jobs_request ON appointment_system.message_jobs(request_id) WHERE request_id IS NOT NULL;
CREATE INDEX message_jobs_provider_request ON appointment_system.message_jobs(provider_request_id) WHERE provider_request_id IS NOT NULL;
CREATE INDEX message_jobs_day ON appointment_system.message_jobs(created_at) WHERE lane='messages' AND channel IN ('whatsapp','sms');

-- A4. MSG91's delivery reports (plan §4.4, C18): hints only. A report sets `message_jobs.delivery` and is kept
-- here to ignore duplicates; it never changes a booking, never re-sends and never creates due work. No body.
CREATE TABLE appointment_system.message_delivery_events(
 provider_request_id text NOT NULL CHECK(length(provider_request_id) BETWEEN 1 AND 200 AND provider_request_id !~ '[[:cntrl:][:space:]]'),
 status text NOT NULL CHECK(status IN ('delivered','read','failed')),
 failure_code text CHECK(failure_code ~ '^[A-Za-z0-9_.:-]{1,80}$'),
 reported_at timestamptz,
 received_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(provider_request_id,status));

-- A5. The guard of the outbox (as 049's protect_provider_payment_account). A row's identity and its frozen words
-- never change; only the states a sender can take are allowed; a finished row never comes back. Any row may
-- have its personal facts erased (snapshot, values_ciphertext, destination_digest set NULL: retention, 055), a
-- finished row may gain a delivery report, and rows may be deleted (retention). The release of a held row may
-- add the ready Meet to its snapshot (C2).
CREATE FUNCTION appointment_system.protect_message_job() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF ROW(NEW.id,NEW.subject,NEW.booking_id,NEW.request_id,NEW.provider_id,NEW.revision,NEW.event_key,NEW.kind,NEW.recipient,
   NEW.channel,NEW.lane,NEW.language,NEW.message_state,NEW.template_keys,NEW.pack_revision,NEW.created_at) IS DISTINCT FROM
  ROW(OLD.id,OLD.subject,OLD.booking_id,OLD.request_id,OLD.provider_id,OLD.revision,OLD.event_key,OLD.kind,OLD.recipient,
   OLD.channel,OLD.lane,OLD.language,OLD.message_state,OLD.template_keys,OLD.pack_revision,OLD.created_at) THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='message job identity is immutable'; END IF;
 IF NEW.state IS DISTINCT FROM OLD.state AND NOT (
   (OLD.state='held' AND NEW.state IN ('pending','suppressed','not_sent')) OR
   (OLD.state='pending' AND NEW.state IN ('processing','suppressed','not_sent')) OR
   (OLD.state='processing' AND NEW.state IN ('pending','sent','delivery_unknown','failed','not_sent','suppressed'))) THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='message job state cannot move this way'; END IF;
 IF NEW.values_ciphertext IS NOT NULL AND NEW.values_ciphertext IS DISTINCT FROM OLD.values_ciphertext THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='message values are written once'; END IF;
 IF NEW.snapshot IS NOT NULL AND NEW.snapshot IS DISTINCT FROM OLD.snapshot
  AND NOT (OLD.state='held' AND NEW.state='pending') THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='message facts are frozen'; END IF;
 IF NEW.destination_digest IS NOT NULL AND NEW.destination_digest IS DISTINCT FROM OLD.destination_digest
  AND NOT (OLD.state='pending' AND NEW.state='processing') THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='message destination is frozen'; END IF;
 IF OLD.state IN ('sent','delivery_unknown','failed','not_sent','suppressed') AND ROW(NEW.state,NEW.not_sent_reason,NEW.redirected,
   NEW.attempts,NEW.next_attempt_at,NEW.lease_token,NEW.provider_request_id,NEW.last_error_code,NEW.sent_at) IS DISTINCT FROM
  ROW(OLD.state,OLD.not_sent_reason,OLD.redirected,OLD.attempts,OLD.next_attempt_at,OLD.lease_token,OLD.provider_request_id,
   OLD.last_error_code,OLD.sent_at) THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='a finished message job is closed'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER protect_message_job BEFORE UPDATE ON appointment_system.message_jobs
FOR EACH ROW EXECUTE FUNCTION appointment_system.protect_message_job();

REVOKE ALL ON TABLE appointment_system.message_packs,appointment_system.message_connections,
 appointment_system.message_jobs,appointment_system.message_delivery_events FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.message_packs,appointment_system.message_connections,
 appointment_system.message_jobs,appointment_system.message_delivery_events TO appointment_system_backup_access;

-- A6. The meeting's iCalendar UID (plan §4.9; interfaces "Changes" 4): Google's `iCalUID` of the event, recorded
-- when the meeting is made; the calendar file's UID. NULL for meetings made before this or by the 7-argument
-- finish.
ALTER TABLE appointment_system.meeting_events ADD COLUMN ical_uid text
 CONSTRAINT meeting_events_ical_uid_check CHECK(ical_uid IS NULL OR (length(ical_uid) BETWEEN 3 AND 255 AND ical_uid !~ '[[:cntrl:][:space:]]'));

-- A7. The teacher's own email notice of a course interest (plan §4.10): one more enquiry email kind (001:1228's
-- list plus `teacher_notice`). It joins every list of enquiry email kinds (G6).
ALTER TABLE appointment_system.enquiry_delivery_jobs DROP CONSTRAINT enquiry_delivery_jobs_kind_check;
ALTER TABLE appointment_system.enquiry_delivery_jobs ADD CONSTRAINT enquiry_delivery_jobs_kind_check
 CHECK(kind IN ('verification','acknowledgement','practice_notice','teacher_notice','client_sheet','agency_sheet'));
CREATE INDEX enquiries_format_3_created ON appointment_system.enquiries(created_at) WHERE payload->>'format'='3';

-- A8. The two worker lanes (plan §4.3, E14; S4's request): `verification_sms` (the code SMS) and `messages`
-- (every other row). Their turn rows, and the run cursor's bound widened from 9 lanes to 11 (001:7752; the cursor
-- itself in begin_recovery_run, G6).
INSERT INTO appointment_system.worker_lane_turns(lane,next_resource) VALUES ('verification_sms',0),('messages',0);
ALTER TABLE appointment_system.worker_release DROP CONSTRAINT worker_release_next_cursor_check;
ALTER TABLE appointment_system.worker_release ADD CONSTRAINT worker_release_next_cursor_check CHECK(next_cursor BETWEEN 0 AND 10);

-- =====================================================================================================
-- B. The pack and the connections: the team's writers and the readers (plan §4.1, §4.3, §4.12).
-- =====================================================================================================

-- B1. The current pack: the newest revision (C1), or nothing.
CREATE FUNCTION appointment_system.message_pack_now() RETURNS appointment_system.message_packs
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT * FROM appointment_system.message_packs ORDER BY revision DESC LIMIT 1
$$;

-- B2. The pack for the worker's lanes and the email lanes (S5): `{revision, digest, pack}` or SQL null.
CREATE FUNCTION appointment_system.message_pack_current() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE p appointment_system.message_packs%ROWTYPE;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 SELECT * INTO p FROM appointment_system.message_pack_now();
 IF p.revision IS NULL THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('revision',p.revision,'digest',p.digest,'pack',p.pack);
END $$;

-- B2b. One recorded revision (main's decision on S5's open point 1, plan §4.1 "a pack loaded later never changes a
-- message already queued"): the worker renders a queued message with the revision it recorded.
CREATE FUNCTION appointment_system.message_pack_at(p_revision integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE p appointment_system.message_packs%ROWTYPE;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 SELECT * INTO p FROM appointment_system.message_packs WHERE revision=p_revision;
 IF NOT FOUND THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('revision',p.revision,'digest',p.digest,'pack',p.pack);
END $$;

-- B3. The team's step that loads a pack (plan §4.1; owner only, no grant). Python's message_pack.parse has judged
-- the whole pack; here the database checks what it relies on itself: the exact top-level keys (w.md §1.1, with
-- `people` and the optional `facts` and `courses`), format 1, the digest (sha256 of the canonical JSON of the pack
-- without `digest`, w.md §1.1 = settings_digest), the size (at most 1 MiB canonical), the website's address equal
-- to the installation's origin, every language of the saved format 3 document present in the pack, the kinds,
-- every index entry naming templates the pack has, and `registered` keyed by template keys. The same digest as
-- the current pack answers that revision again (idempotent). Lock order: the pack's own lock, intake_settings
-- FOR SHARE (a settings save in flight is waited for), public_read_state last (the read lists channels from the
-- pack, S16).
CREATE FUNCTION appointment_system.configure_message_pack(p_pack jsonb,p_reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE spec jsonb; current appointment_system.message_packs%ROWTYPE; next_revision integer; body text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock(hashtextextended('appointment-message-pack',0));
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 spec:=appointment_system.current_business();
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF p_reason IS NULL OR length(btrim(p_reason)) NOT BETWEEN 3 AND 500 OR p_reason ~ '[[:cntrl:]]' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message pack reason'; END IF;
 IF jsonb_typeof(p_pack) IS DISTINCT FROM 'object'
  OR NOT appointment_system.exact_keys(p_pack,ARRAY['format','digest','site','brand','languages','kinds','templates','index','vars',
   'formats','people','facts','courses','links','smsLinks','limits','cal','foot','mailFoot','registered'])
  OR p_pack->'format' IS DISTINCT FROM '1'::jsonb
  OR coalesce(p_pack->>'digest','') !~ '^[a-f0-9]{64}$'
  OR jsonb_typeof(p_pack->'languages') IS DISTINCT FROM 'array'
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(p_pack->'languages') l WHERE l NOT IN ('"en"'::jsonb,'"hi"'::jsonb))
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'languages') l WHERE NOT p_pack->'languages' @> jsonb_build_array(l))
  OR jsonb_typeof(p_pack->'kinds') IS DISTINCT FROM 'array' OR jsonb_typeof(p_pack->'templates') IS DISTINCT FROM 'object'
  OR jsonb_typeof(p_pack->'index') IS DISTINCT FROM 'object' OR jsonb_typeof(p_pack->'registered') IS DISTINCT FROM 'object'
  OR p_pack->>'site' IS DISTINCT FROM appointment_system.installation_value('origin')
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message pack'; END IF;
 body:=appointment_system.canonical_json(p_pack-'digest');
 IF octet_length(body)>1048576 OR encode(sha256(convert_to(body,'UTF8')),'hex') IS DISTINCT FROM p_pack->>'digest' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message pack'; END IF;
 IF EXISTS(SELECT 1 FROM jsonb_array_elements(p_pack->'kinds') k WHERE jsonb_typeof(k) IS DISTINCT FROM 'object'
   OR coalesce(k->>'id','') !~ '^[A-Za-z]{1,40}$' OR k->>'to' NOT IN ('visitor','her','team') OR k->>'to' IS NULL
   OR jsonb_typeof(k->'channels') IS DISTINCT FROM 'array' OR jsonb_typeof(k->'states') IS DISTINCT FROM 'array'
   OR k->>'grid' IS NULL OR k->>'grid' NOT IN ('booking_confirmation','booking_new','booking_changed','enquiry_new','enquiry_received','security','team'))
  OR EXISTS(SELECT 1 FROM jsonb_each(p_pack->'index') e WHERE jsonb_typeof(e.value) IS DISTINCT FROM 'array'
   OR e.key !~ '^[A-Za-z]{1,40}\|(whatsapp|sms|email|calendar)\|(en|hi)\|(-|[a-z]+(\+[a-z]+)*)$'
   OR jsonb_array_length(e.value) NOT BETWEEN 1 AND 20
   OR EXISTS(SELECT 1 FROM jsonb_array_elements(e.value) t WHERE jsonb_typeof(t) IS DISTINCT FROM 'string' OR NOT p_pack->'templates' ? (t#>>'{}')))
  OR EXISTS(SELECT 1 FROM jsonb_each(p_pack->'registered') r WHERE NOT p_pack->'templates' ? r.key OR jsonb_typeof(r.value) IS DISTINCT FROM 'object')
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message pack'; END IF;
 SELECT * INTO current FROM appointment_system.message_pack_now();
 IF current.digest IS NOT DISTINCT FROM p_pack->>'digest' THEN
  RETURN jsonb_build_object('revision',current.revision,'digest',current.digest);
 END IF;
 next_revision:=coalesce(current.revision,0)+1;
 INSERT INTO appointment_system.message_packs(revision,digest,pack,loaded_at,reason)
 VALUES(next_revision,p_pack->>'digest',p_pack,clock_timestamp(),btrim(p_reason));
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('revision',next_revision,'digest',p_pack->>'digest');
END $$;

-- B4. The team's connect, check and disconnect record (plan §4.3; owner only, no grant). `live` is refused outside
-- a production installation (fail closed; the worker's own mode rule is §4.5). The read is refreshed last.
CREATE FUNCTION appointment_system.configure_message_connection(p_channel text,p_state text,p_mode text,p_sender text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE saved appointment_system.message_connections%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 IF p_channel IS NULL OR p_channel NOT IN ('whatsapp','sms') OR p_state IS NULL OR p_state NOT IN ('ready','disconnected')
  OR p_mode IS NULL OR p_mode NOT IN ('practice','live') OR (p_sender IS NOT NULL AND p_sender !~ '^\+?[A-Za-z0-9]{1,20}$')
  OR (p_mode='live' AND (SELECT environment FROM appointment_system.installation WHERE singleton) IS DISTINCT FROM 'production') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message connection'; END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 INSERT INTO appointment_system.message_connections(channel,state,mode,sender,checked_at)
 VALUES(p_channel,p_state,p_mode,p_sender,clock_timestamp())
 ON CONFLICT(channel) DO UPDATE SET state=excluded.state,mode=excluded.mode,sender=excluded.sender,checked_at=excluded.checked_at
 RETURNING * INTO saved;
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('channel',saved.channel,'state',saved.state,'mode',saved.mode,'sender',saved.sender,'checked_at',saved.checked_at);
END $$;

-- =====================================================================================================
-- C. The pieces of the queueing rule (plan §4.2, §4.6): state, templates, registration, destinations, facts.
-- =====================================================================================================

-- C1. The index state of a message (w.md §1.4): of the condition names of HV_MSG.CONDS (with w.md's team forms),
-- those whose state key is in the kind's `states` and that hold, sorted by code point, joined with "+"; "-" when
-- none. `p_facts` holds the state keys' values: pay ('online'|'direct'), other, birth, wa, pair, ask, email, q,
-- topics, note, course (booleans; missing = false; `course` from w.md §4: the interest names a course) and form
-- (the team notice's form).
CREATE FUNCTION appointment_system.message_state(p_states jsonb,p_facts jsonb) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(string_agg(c.name,'+' ORDER BY c.name COLLATE "C"),'-')
 FROM (VALUES
  ('online','pay',p_facts->>'pay' IS DISTINCT FROM 'direct'),('direct','pay',p_facts->>'pay'='direct'),
  ('self','other',p_facts->'other' IS DISTINCT FROM 'true'::jsonb),('other','other',p_facts->'other'='true'::jsonb),
  ('birth','birth',p_facts->'birth'='true'::jsonb),('nobirth','birth',p_facts->'birth' IS DISTINCT FROM 'true'::jsonb),
  ('wa','wa',p_facts->'wa'='true'::jsonb),('pair','pair',p_facts->'pair'='true'::jsonb),('ask','ask',p_facts->'ask'='true'::jsonb),
  ('email','email',p_facts->'email'='true'::jsonb),('q','q',p_facts->'q'='true'::jsonb),
  ('topics','topics',p_facts->'topics'='true'::jsonb),('note','note',p_facts->'note'='true'::jsonb),
  ('course','course',p_facts->'course'='true'::jsonb),('nocourse','course',p_facts->'course' IS DISTINCT FROM 'true'::jsonb),
  ('account','form',p_facts->>'form' IN ('refused','nokeys','mismatch')),('refused','form',p_facts->>'form'='refused'),
  ('nokeys','form',p_facts->>'form'='nokeys'),('mismatch','form',p_facts->>'form'='mismatch'),
  ('meetwait','form',p_facts->>'form'='meetwait'),('daylimit','form',p_facts->>'form'='daylimit')) c(name,state_key,holds)
 WHERE c.holds AND jsonb_typeof(p_states)='array' AND p_states ? c.state_key
$$;

-- C2. The template keys of one message, in part order (w.md §1.4), or NULL when the pack has no such message or
-- names a template it does not hold.
CREATE FUNCTION appointment_system.message_template_keys(p_pack jsonb,p_kind text,p_channel text,p_language text,p_state text) RETURNS text[]
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN count(*)>0 AND bool_and(p_pack->'templates' ? t.k) THEN array_agg(t.k ORDER BY t.n) END
 FROM jsonb_array_elements_text(p_pack#>ARRAY['index',p_kind||'|'||p_channel||'|'||p_language||'|'||p_state]) WITH ORDINALITY t(k,n)
$$;

-- C3. A WhatsApp or SMS message may be sent only while its wording is the one registered (C3, w.md §1.3): its one
-- `body` template's `registered[<body key>].<channel>.digest` equals that template's `submit_digest`.
CREATE FUNCTION appointment_system.message_registered(p_pack jsonb,p_keys text[],p_channel text) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(count(*)=1 AND bool_and(p_pack#>>ARRAY['templates',k,'submit_digest'] ~ '^[a-f0-9]{64}$'
   AND p_pack#>>ARRAY['registered',k,p_channel,'digest'] IS NOT DISTINCT FROM p_pack#>>ARRAY['templates',k,'submit_digest']),false)
 FROM unnest(p_keys) k WHERE p_pack#>>ARRAY['templates',k,'part']='body' AND p_pack#>>ARRAY['templates',k,'channel']=p_channel
$$;

-- C4. Her mobile for WhatsApp and SMS: her own WhatsApp line's number, else her phone line's (provider_profiles,
-- spec S10; whether shown or not: these are her own lines, used for her own notices). NULL when she has neither.
CREATE FUNCTION appointment_system.message_her_phone(p_contact jsonb) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_contact#>>'{whatsapp,value}' ~ '^\+[1-9][0-9]{6,14}$' THEN p_contact#>>'{whatsapp,value}'
  WHEN p_contact#>>'{phone,value}' ~ '^\+[1-9][0-9]{6,14}$' THEN p_contact#>>'{phone,value}' END
$$;

-- C5. Her published email for a visitor's reply-to (plan §4.7): her email line while shown, else her seller email
-- (always shown, D-138 (5)); NULL when neither exists.
CREATE FUNCTION appointment_system.message_her_email(p_contact jsonb,p_seller jsonb) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_contact#>'{email,shown}'='true'::jsonb AND jsonb_typeof(p_contact#>'{email,value}')='string'
  THEN p_contact#>>'{email,value}' WHEN jsonb_typeof(p_seller->'email')='string' THEN p_seller->>'email' END
$$;

CREATE FUNCTION appointment_system.message_digest(p_destination text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_destination IS NOT NULL THEN encode(sha256(convert_to(p_destination,'UTF8')),'hex') END
$$;

-- C6. Her contact lines now (provider_profiles; '{}' when she has no row).
CREATE FUNCTION appointment_system.message_her_contact(p_provider text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce((SELECT contact FROM appointment_system.provider_profiles WHERE provider_id=p_provider),'{}'::jsonb)
$$;

-- C7. The state facts of a booking (plan §4.6; the same names and meanings as HV_MSG.CONDS): pay from the stored
-- method; other from booking_for; ask = a per-question service (the website's question preparation); birth =
-- the frozen preparation asked for birth details (the site's switch at booking, applied by 042's
-- public_read_preparation in booking_terms_v3) and it is not a question service; pair = the second person is
-- kept (052); wa = her WhatsApp line is shown now; email = an email was given; q = the question or notes text
-- was given.
CREATE FUNCTION appointment_system.message_booking_facts(b appointment_system.bookings,p_contact jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('pay',CASE WHEN b.payment_method='online' THEN 'online' ELSE 'direct' END,
  'other',b.booking_for='other',
  'ask',coalesce(b.service_snapshot#>>'{pricing,kind}'='per_question',false),
  'birth',coalesce(b.service_snapshot#>>'{pricing,kind}' IS DISTINCT FROM 'per_question'
   AND b.service_snapshot->'required_preparation' ?| ARRAY['birth_date','birth_time','birth_place'],false),
  'pair',jsonb_typeof(b.preparation->'person2')='object',
  'wa',coalesce(p_contact#>'{whatsapp,shown}'='true'::jsonb AND p_contact#>>'{whatsapp,value}' ~ '^\+[1-9][0-9]{6,14}$',false),
  'email',coalesce(b.email,'')<>'',
  'q',coalesce(btrim(b.preparation->>'notes'),'')<>'')
$$;

-- C8. The move's earlier time (C21): the revision before, from the staff move's own record, and that revision's
-- calendar UID. NULL when the booking's revision was not made by a move.
CREATE FUNCTION appointment_system.message_previous(p_booking uuid,p_revision integer) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('starts_at',a.before_state->'starts_at','ends_at',a.before_state->'ends_at',
  'revision',a.before_state->'revision','ical_uid',(SELECT m.ical_uid FROM appointment_system.meeting_events m
   WHERE m.booking_id=a.booking_id AND m.booking_revision=(a.before_state->>'revision')::integer))
 FROM appointment_system.staff_appointment_actions a WHERE a.booking_id=p_booking AND a.action='reschedule' AND a.revision=p_revision
 ORDER BY a.created_at DESC LIMIT 1
$$;

-- C9. The frozen facts of a booking's message (S2's answer to S5, requests.md): the booking snapshot (052's keys;
-- meet_url once her Meet is ready), her contact lines, when it was paid, the earlier time of a move, the calendar
-- UID, the change, and the reply-to of a visitor's message.
CREATE FUNCTION appointment_system.message_booking_snapshot(p_booking uuid,p_contact jsonb,p_previous jsonb,p_change text,p_visitor boolean) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('format',3,'booking',appointment_system.booking_snapshot(b.id),'contact',p_contact,
  'paid_at',(SELECT o.observed_at FROM appointment_system.accepted_payments a
   JOIN appointment_system.payment_observations o ON o.id=a.observation_id WHERE a.booking_id=b.id),
  'previous',p_previous,
  'ical_uid',(SELECT m.ical_uid FROM appointment_system.meeting_events m WHERE m.booking_id=b.id AND m.booking_revision=b.revision),
  'change_kind',p_change,
  'reply_to',CASE WHEN p_visitor THEN appointment_system.message_her_email(p_contact,b.service_snapshot->'seller') END)
 FROM appointment_system.bookings b WHERE b.id=p_booking
$$;

-- C9b. The payment under review (main's decision on WT's finding): a review's own key is `<payment id>:<reason>`
-- (036's financial event key, the `payment_review` email job's `event_key`); frozen as `review` so her message can
-- name the payment she must look up. NULL for any other key.
CREATE FUNCTION appointment_system.message_review(p_event_key text) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_event_key ~ '^pay_[A-Za-z0-9]{1,64}:[a-z_]{1,40}$' THEN
  jsonb_build_object('payment_id',split_part(p_event_key,':',1),'reason',split_part(p_event_key,':',2)) END
$$;

-- C10. The frozen facts of a course interest's message (S2's answer to S5): the stored payload, when it arrived,
-- the teacher (her names, contact lines and seller from the saved document and her row now), the course, her
-- message language and the reply-to of the visitor's thank-you.
CREATE FUNCTION appointment_system.message_interest_snapshot(p_request uuid,p_visitor boolean) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('format',3,'interest',e.payload,'request_id',e.request_id,'received_at',e.created_at,
  'teacher',jsonb_build_object('id',e.payload->'teacher_id','names',teacher.item->'names','contact',contact.lines,
   'seller',teacher.item->'seller'),
  'course',CASE WHEN jsonb_typeof(e.payload->'offer_id')='string' THEN (SELECT jsonb_build_object('id',o->'id','names',o->'names')
   FROM jsonb_array_elements(spec.doc->'offers') o WHERE o->'id'=e.payload->'offer_id') END,
  'message_language',coalesce(teacher.item->>'message_language',spec.doc->'languages'->>0),
  'reply_to',CASE WHEN p_visitor THEN appointment_system.message_her_email(contact.lines,teacher.item->'seller') END)
 FROM appointment_system.enquiries e
 CROSS JOIN (SELECT appointment_system.current_business() AS doc) spec
 LEFT JOIN LATERAL (SELECT item FROM jsonb_array_elements(CASE WHEN jsonb_typeof(spec.doc->'providers')='array'
   THEN spec.doc->'providers' ELSE '[]'::jsonb END) item WHERE item->'id'=e.payload->'teacher_id') teacher ON true
 CROSS JOIN LATERAL (SELECT appointment_system.message_her_contact(e.payload->>'teacher_id') AS lines) contact
 WHERE e.request_id=p_request
$$;

-- =====================================================================================================
-- D. The one queueing rule (plan §4.2, C4, C17).
-- =====================================================================================================

-- D1. The day's WhatsApp and SMS count (C17): rows of the `messages` lane made since midnight India time that
-- will be or were sent (every state but not_sent and suppressed; held rows count, they go when the Meet exists).
-- Read without a lock: two transactions at the very limit may each pass one more, never a wait or a deadlock (a
-- cost guard, not a contract).
CREATE FUNCTION appointment_system.message_day_count() RETURNS integer
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT count(*)::integer FROM appointment_system.message_jobs
 WHERE lane='messages' AND channel IN ('whatsapp','sms') AND state NOT IN ('not_sent','suppressed')
  AND created_at>=(date_trunc('day',clock_timestamp() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata')
$$;

-- D2. One row of the outbox, judged at queue time (plan §4.2 "Per channel, at queue time"). In this order a row is
-- written `not_sent` with its reason, never due: the document's channel switch (`channel_off`) and grid cell
-- (`cell_off`) — not for security codes and the team's notices (E5, §4.11); the channel's connection recorded
-- ready (`not_connected`; the team's email needs the mail connection); a pack (`message_pack_missing`); the
-- kind on that channel, the template for this state and, for WhatsApp and SMS, its registration
-- (`template_unregistered`); the destination (`no_destination`); and for WhatsApp and SMS of the `messages`
-- lane the day's limit (`daily_limit`, once a day the team's notice). Otherwise `pending` (due now) or, when
-- the caller holds it for the Meet, `held`. The same row again (same subject, revision, event, kind, recipient,
-- channel) is never written twice. Returns the rows written (0 or 1).
CREATE FUNCTION appointment_system.queue_message_row(p_subject text,p_booking uuid,p_request uuid,p_provider text,p_revision integer,
 p_event_key text,p_kind text,p_recipient text,p_channel text,p_grid text,p_language text,p_facts jsonb,p_snapshot jsonb,
 p_destination text,p_spec jsonb,p_hold boolean,p_values text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE pack appointment_system.message_packs%ROWTYPE; kind_entry jsonb; reason text; state_key text:='-'; keys text[];
 limit_value integer; written integer; lane text:=CASE WHEN p_subject='code' THEN 'verification_sms' ELSE 'messages' END;
BEGIN
 SELECT * INTO pack FROM appointment_system.message_pack_now();
 IF pack.revision IS NOT NULL THEN
  SELECT k INTO kind_entry FROM jsonb_array_elements(pack.pack->'kinds') k WHERE k->>'id'=p_kind;
  IF kind_entry IS NOT NULL THEN state_key:=appointment_system.message_state(kind_entry->'states',p_facts); END IF;
 END IF;
 IF p_grid NOT IN ('security','team') THEN
  IF p_spec#>ARRAY['messages','channels',p_channel] IS DISTINCT FROM 'true'::jsonb THEN reason:='channel_off';
  ELSIF p_spec#>ARRAY['messages','grid',p_grid,p_channel] IS DISTINCT FROM 'true'::jsonb THEN reason:='cell_off'; END IF;
 END IF;
 IF reason IS NULL AND ((p_channel<>'email' AND NOT EXISTS(SELECT 1 FROM appointment_system.message_connections
    WHERE channel=p_channel AND state='ready'))
   OR (p_channel='email' AND NOT EXISTS(SELECT 1 FROM appointment_system.mail_connection WHERE singleton))) THEN
  reason:='not_connected'; END IF;
 IF reason IS NULL AND pack.revision IS NULL THEN reason:='message_pack_missing'; END IF;
 IF reason IS NULL THEN
  keys:=appointment_system.message_template_keys(pack.pack,p_kind,p_channel,p_language,state_key);
  IF kind_entry IS NULL OR NOT kind_entry->'channels' ? p_channel OR keys IS NULL
   OR (p_channel<>'email' AND NOT appointment_system.message_registered(pack.pack,keys,p_channel)) THEN
   reason:='template_unregistered'; END IF;
 END IF;
 IF reason IS NULL AND p_destination IS NULL THEN reason:='no_destination'; END IF;
 IF reason IS NULL AND lane='messages' AND p_channel<>'email' THEN
  limit_value:=CASE WHEN appointment_system.bounded_integer(p_spec#>'{messages,daily_limit}',1,5000)
   THEN (p_spec#>>'{messages,daily_limit}')::integer END;
  IF limit_value IS NULL OR appointment_system.message_day_count()>=limit_value THEN
   reason:='daily_limit';
   IF limit_value IS NOT NULL THEN
    PERFORM appointment_system.queue_team_notice('daylimit',NULL,
     'daily_limit:'||to_char(clock_timestamp() AT TIME ZONE 'Asia/Kolkata','YYYY-MM-DD'),
     jsonb_build_object('limit',limit_value));
   END IF;
  END IF;
 END IF;
 INSERT INTO appointment_system.message_jobs(subject,booking_id,request_id,provider_id,revision,event_key,kind,recipient,channel,lane,
  language,message_state,template_keys,pack_revision,snapshot,values_ciphertext,destination_digest,state,not_sent_reason,next_attempt_at)
 VALUES(p_subject,p_booking,p_request,p_provider,p_revision,coalesce(p_event_key,''),p_kind,p_recipient,p_channel,lane,p_language,state_key,
  CASE WHEN reason IS NULL THEN keys END,CASE WHEN reason IS NULL THEN pack.revision END,p_snapshot,
  CASE WHEN reason IS NULL THEN p_values END,appointment_system.message_digest(p_destination),
  CASE WHEN reason IS NOT NULL THEN 'not_sent' WHEN p_hold THEN 'held' ELSE 'pending' END,reason,
  CASE WHEN reason IS NULL AND NOT p_hold THEN clock_timestamp() END)
 ON CONFLICT ON CONSTRAINT message_jobs_one DO NOTHING;
 GET DIAGNOSTICS written=ROW_COUNT;
 RETURN written;
END $$;

-- D3. A notice to the technical team (plan §4.11, C30): email only, in English, to the installation's
-- `owners.agency_email`, following no switch; once per `event_key`. Forms (w.md §1.2): refused, nokeys,
-- mismatch (a payment account marked), meetwait (a confirmation waiting for its Meet), daylimit (the day's
-- limit reached). Its facts carry no key, secret or visitor detail (meetwait: the booking's number, time and
-- service names, review (a) A1).
CREATE FUNCTION appointment_system.queue_team_notice(p_form text,p_provider text,p_event_key text,p_facts jsonb) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE spec jsonb:=appointment_system.current_business(); provider jsonb; destination text;
BEGIN
 IF p_form IS NULL OR p_form NOT IN ('refused','nokeys','mismatch','meetwait','daylimit') OR coalesce(p_event_key,'')='' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid team notice'; END IF;
 SELECT item INTO provider FROM jsonb_array_elements(CASE WHEN jsonb_typeof(spec->'providers')='array' THEN spec->'providers'
  ELSE '[]'::jsonb END) item WHERE item->>'id'=p_provider;
 destination:=lower(appointment_system.installation_value('owners.agency_email'));
 RETURN appointment_system.queue_message_row('team',NULL,NULL,p_provider,1,p_event_key,'teamNotice','team','email','team','en',
  jsonb_build_object('form',p_form),
  jsonb_build_object('format',3,'notice',CASE WHEN p_form IN ('refused','nokeys','mismatch') THEN 'account'
    WHEN p_form='meetwait' THEN 'meet_waiting' ELSE 'daily_limit' END,
   'provider',CASE WHEN p_provider IS NOT NULL THEN jsonb_build_object('id',p_provider,'names',provider->'names') END,
   'problem',CASE p_form WHEN 'refused' THEN 'credentials_refused' WHEN 'nokeys' THEN 'host_keys_missing'
    WHEN 'mismatch' THEN 'account_mismatch' END,
   'at',clock_timestamp(),'booking_number',p_facts->'booking_number','starts_at',p_facts->'starts_at',
   'service_names',p_facts->'service_names','limit',p_facts->'limit'),
  CASE WHEN destination ~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$' THEN destination END,spec,false,NULL);
END $$;

-- D4. A booking's messages for one event (plan §4.2): the visitor's kind and hers, on WhatsApp and SMS (her and
-- the visitor's emails stay in delivery_jobs, §4.7). confirmed and contact_corrected: booking / bookingTeacher
-- (C31: the approved words again, to the corrected destinations); moved: moved / movedTeacher; cancelled:
-- cancelled / cancelledTeacher; payment_review: paymentReview to her (C9: her kinds follow her `booking_new`
-- row), its facts adding `review` = {payment_id, reason} (C9b). A Google Meet booking's WhatsApp rows of confirmed, moved and contact_corrected are `held` until the
-- meeting of that revision is ready (C7: their button opens the Meet); SMS goes at once. The visitor's
-- language is the booking's (052), hers her saved `message_language` now (else the frozen one, else the
-- document's first language). Versions 1 and 2 never reach here (0).
CREATE FUNCTION appointment_system.queue_format3_booking(p_booking uuid,p_event text,p_previous jsonb,p_event_key text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE b appointment_system.bookings%ROWTYPE; spec jsonb:=appointment_system.current_business(); provider jsonb; contact jsonb;
 facts jsonb; hold boolean; written integer:=0; item record; visitor_language text; her_language text; change text;
BEGIN
 SELECT * INTO b FROM appointment_system.bookings WHERE id=p_booking;
 IF NOT FOUND OR b.service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb THEN RETURN 0; END IF;
 IF p_event NOT IN ('confirmed','moved','cancelled','contact_corrected','payment_review') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message event'; END IF;
 SELECT entry INTO provider FROM jsonb_array_elements(CASE WHEN jsonb_typeof(spec->'providers')='array' THEN spec->'providers'
  ELSE '[]'::jsonb END) entry WHERE entry->>'id'=b.resource_id;
 contact:=appointment_system.message_her_contact(b.resource_id);
 facts:=appointment_system.message_booking_facts(b,contact);
 change:=CASE p_event WHEN 'moved' THEN 'rescheduled' WHEN 'contact_corrected' THEN 'contact_corrected' END;
 visitor_language:=coalesce(to_jsonb(b)->>'language',spec->'languages'->>0,'en');
 her_language:=coalesce(provider->>'message_language',b.service_snapshot->>'message_language',spec->'languages'->>0,'en');
 hold:=p_event IN ('confirmed','moved','contact_corrected') AND b.service_snapshot->>'meeting'='google_meet'
  AND NOT EXISTS(SELECT 1 FROM appointment_system.meeting_events WHERE booking_id=b.id AND booking_revision=b.revision AND state='ready');
 FOR item IN SELECT * FROM (VALUES
   ('confirmed','booking','visitor','booking_confirmation'),('confirmed','bookingTeacher','her','booking_new'),
   ('contact_corrected','booking','visitor','booking_confirmation'),('contact_corrected','bookingTeacher','her','booking_new'),
   ('moved','moved','visitor','booking_changed'),('moved','movedTeacher','her','booking_new'),
   ('cancelled','cancelled','visitor','booking_changed'),('cancelled','cancelledTeacher','her','booking_new'),
   ('payment_review','paymentReview','her','booking_new')) m(event,kind,recipient,grid),
  (VALUES ('whatsapp',1),('sms',2)) c(channel,n)
  WHERE m.event=p_event ORDER BY m.recipient DESC,c.n LOOP
  written:=written+appointment_system.queue_message_row('booking',b.id,NULL,NULL,b.revision,coalesce(p_event_key,''),item.kind,
   item.recipient,item.channel,item.grid,CASE WHEN item.recipient='visitor' THEN visitor_language ELSE her_language END,facts,
   appointment_system.message_booking_snapshot(b.id,contact,p_previous,change,item.recipient='visitor')
    ||CASE WHEN p_event='payment_review' THEN jsonb_build_object('review',
     appointment_system.message_review(substring(coalesce(p_event_key,'') FROM '^payment_review:(.*)$'))) ELSE '{}'::jsonb END,
   CASE WHEN item.recipient='visitor' THEN CASE WHEN b.phone ~ '^\+[1-9][0-9]{6,14}$' THEN b.phone END
    ELSE appointment_system.message_her_phone(contact) END,
   spec,hold AND item.channel='whatsapp',NULL);
 END LOOP;
 RETURN written;
END $$;

-- D5a. The state facts of a course interest (plan §4.6, w.md §4): email, topics, note as given; course = it names a
-- course; wa = the teacher's WhatsApp line is shown now.
CREATE FUNCTION appointment_system.message_interest_facts(p_request uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('email',coalesce(e.payload->>'email','')<>'',
  'topics',coalesce(jsonb_typeof(e.payload->'topics')='array' AND jsonb_array_length(e.payload->'topics')>0,false),
  'note',coalesce(e.payload->>'note','')<>'',
  'course',coalesce(jsonb_typeof(e.payload->'offer_id')='string',false),
  'wa',coalesce(contact.lines#>'{whatsapp,shown}'='true'::jsonb AND contact.lines#>>'{whatsapp,value}' ~ '^\+[1-9][0-9]{6,14}$',false))
 FROM appointment_system.enquiries e
 CROSS JOIN LATERAL (SELECT appointment_system.message_her_contact(e.payload->>'teacher_id') AS lines) contact
 WHERE e.request_id=p_request
$$;

-- D5. A course interest's messages (plan §4.10): the teacher's notice (enqTeacher, her `enquiry_new` row) and the
-- visitor's thank-you (enqAck, `enquiry_received`), on WhatsApp and SMS. Called by the admission (F5).
CREATE FUNCTION appointment_system.queue_format3_interest(p_request uuid) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE e appointment_system.enquiries%ROWTYPE; spec jsonb:=appointment_system.current_business(); teacher jsonb; contact jsonb;
 facts jsonb; written integer:=0; item record;
BEGIN
 SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=p_request;
 IF NOT FOUND OR e.payload->>'format' IS DISTINCT FROM '3' THEN RETURN 0; END IF;
 SELECT entry INTO teacher FROM jsonb_array_elements(CASE WHEN jsonb_typeof(spec->'providers')='array' THEN spec->'providers'
  ELSE '[]'::jsonb END) entry WHERE entry->'id'=e.payload->'teacher_id';
 contact:=appointment_system.message_her_contact(e.payload->>'teacher_id');
 facts:=appointment_system.message_interest_facts(p_request);
 FOR item IN SELECT * FROM (VALUES ('enqTeacher','her','enquiry_new'),('enqAck','visitor','enquiry_received')) m(kind,recipient,grid),
  (VALUES ('whatsapp',1),('sms',2)) c(channel,n) ORDER BY m.recipient,c.n LOOP
  written:=written+appointment_system.queue_message_row('interest',NULL,e.request_id,NULL,1,'',item.kind,item.recipient,item.channel,
   item.grid,CASE WHEN item.recipient='visitor' THEN coalesce(e.payload->>'language',spec->'languages'->>0,'en')
    ELSE coalesce(teacher->>'message_language',spec->'languages'->>0,'en') END,facts,
   appointment_system.message_interest_snapshot(e.request_id,item.recipient='visitor'),
   CASE WHEN item.recipient='visitor' THEN CASE WHEN e.payload->>'phone' ~ '^\+[1-9][0-9]{6,14}$' THEN e.payload->>'phone' END
    ELSE appointment_system.message_her_phone(contact) END,spec,false,NULL);
 END LOOP;
 RETURN written;
END $$;

-- D6. The queueing rule's one entry (interfaces §5): subjects booking (p_id = the booking; events confirmed, moved,
-- cancelled, contact_corrected, payment_review, meeting_ready), interest (p_id = the interest's request id;
-- event interest) and team (team_account: p_id = the payment account row; team_meet_waiting: p_id = the
-- booking; team_daily_limit: p_id NULL). Returns the rows written (meeting_ready: the rows released). The
-- triggers call the same functions directly where they hold facts this signature cannot carry (a move's
-- earlier time, a payment review's own key).
CREATE FUNCTION appointment_system.queue_format3_messages(p_subject text,p_id uuid,p_event text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE b appointment_system.bookings%ROWTYPE; account appointment_system.provider_payment_accounts%ROWTYPE; limit_value integer;
BEGIN
 IF p_subject='booking' AND p_event='meeting_ready' THEN
  RETURN appointment_system.release_format3_messages(p_id,(SELECT revision FROM appointment_system.bookings WHERE id=p_id));
 ELSIF p_subject='booking' AND p_event IN ('confirmed','moved','cancelled','contact_corrected','payment_review') THEN
  SELECT * INTO b FROM appointment_system.bookings WHERE id=p_id;
  RETURN appointment_system.queue_format3_booking(p_id,p_event,CASE WHEN p_event='moved' THEN appointment_system.message_previous(p_id,b.revision) END,
   CASE WHEN p_event='payment_review' THEN 'payment_review' ELSE '' END);
 ELSIF p_subject='interest' AND p_event='interest' THEN
  RETURN appointment_system.queue_format3_interest(p_id);
 ELSIF p_subject='team' AND p_event='team_account' THEN
  SELECT * INTO account FROM appointment_system.provider_payment_accounts WHERE id=p_id;
  IF account.problem IS NULL THEN RETURN 0; END IF;
  RETURN appointment_system.queue_team_notice(CASE account.problem WHEN 'credentials_refused' THEN 'refused'
    WHEN 'host_keys_missing' THEN 'nokeys' ELSE 'mismatch' END,account.provider_id,
   'account:'||account.id||':'||account.problem||':'||floor(extract(epoch FROM account.problem_at))::bigint,'{}'::jsonb);
 ELSIF p_subject='team' AND p_event='team_meet_waiting' THEN
  SELECT * INTO b FROM appointment_system.bookings WHERE id=p_id;
  IF NOT FOUND THEN RETURN 0; END IF;
  RETURN appointment_system.queue_team_notice('meetwait',b.resource_id,'meet_waiting:'||b.id||':'||b.revision,
   jsonb_build_object('booking_number',to_jsonb(b)->'booking_number','starts_at',b.starts_at,'service_names',b.service_snapshot->'names'));
 ELSIF p_subject='team' AND p_event='team_daily_limit' THEN
  limit_value:=CASE WHEN appointment_system.bounded_integer(appointment_system.current_business()#>'{messages,daily_limit}',1,5000)
   THEN (appointment_system.current_business()#>>'{messages,daily_limit}')::integer END;
  RETURN appointment_system.queue_team_notice('daylimit',NULL,
   'daily_limit:'||to_char(clock_timestamp() AT TIME ZONE 'Asia/Kolkata','YYYY-MM-DD'),jsonb_build_object('limit',limit_value));
 END IF;
 RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message event';
END $$;

-- D7. The release when her Meet is ready (C7): the held rows of that revision become due now, with the ready
-- Meet and its calendar UID added to their frozen facts; held rows of a revision that is no longer the
-- booking's (or of a booking no longer confirmed) are suppressed. Returns the rows released.
CREATE FUNCTION appointment_system.release_format3_messages(p_booking uuid,p_revision integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE b appointment_system.bookings%ROWTYPE; link text; uid text; released integer;
BEGIN
 SELECT * INTO b FROM appointment_system.bookings WHERE id=p_booking;
 IF NOT FOUND THEN RETURN 0; END IF;
 UPDATE appointment_system.message_jobs SET state='suppressed',last_error_code='message_obsolete_revision'
 WHERE subject='booking' AND booking_id=b.id AND state='held' AND (revision<>b.revision OR b.state<>'confirmed');
 SELECT meet_url,ical_uid INTO link,uid FROM appointment_system.meeting_events
 WHERE booking_id=b.id AND booking_revision=p_revision AND state='ready';
 IF link IS NULL OR p_revision IS DISTINCT FROM b.revision OR b.state<>'confirmed' THEN RETURN 0; END IF;
 UPDATE appointment_system.message_jobs SET state='pending',next_attempt_at=clock_timestamp(),
  snapshot=CASE WHEN snapshot IS NULL THEN NULL ELSE jsonb_set(snapshot||jsonb_build_object('ical_uid',uid),'{booking,meet_url}',to_jsonb(link)) END
 WHERE subject='booking' AND booking_id=b.id AND revision=p_revision AND state='held';
 GET DIAGNOSTICS released=ROW_COUNT;
 RETURN released;
END $$;

-- D8. The visitor's code SMS (plan §4.13; interfaces §5): one row on the `verification_sms` lane, due at once, for
-- the challenge S3's start or resend has just written (054's phone_code_challenges: id, phone, language,
-- expires_at, verified_at, generation). It follows no switch and no daily limit (E5) but needs the SMS connection,
-- the pack, the `code` template registered and the destination. Nothing is written and NULL is answered when it
-- cannot be sent (S3 then answers `code_unavailable`). One row per send: `challenge:<id>:<generation>` (the same
-- send again answers its row). Owner only (no grant): S3's functions call it.
CREATE FUNCTION appointment_system.queue_phone_code_sms(p_challenge uuid,p_values_ciphertext text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE challenge record; pack appointment_system.message_packs%ROWTYPE; kind_entry jsonb; keys text[]; job uuid; label text;
BEGIN
 IF p_challenge IS NULL OR p_values_ciphertext IS NULL OR length(p_values_ciphertext) NOT BETWEEN 100 AND 8192 THEN RETURN NULL; END IF;
 SELECT c.id,c.phone,c.language,c.expires_at,c.verified_at,c.generation INTO challenge FROM appointment_system.phone_code_challenges c WHERE c.id=p_challenge;
 IF NOT FOUND OR challenge.verified_at IS NOT NULL OR challenge.expires_at<=clock_timestamp()
  OR coalesce(challenge.phone,'') !~ '^\+[1-9][0-9]{6,14}$' OR challenge.language NOT IN ('en','hi')
  OR challenge.generation IS NULL OR challenge.generation NOT BETWEEN 1 AND 3 THEN RETURN NULL; END IF;
 IF NOT EXISTS(SELECT 1 FROM appointment_system.message_connections WHERE channel='sms' AND state='ready') THEN RETURN NULL; END IF;
 SELECT * INTO pack FROM appointment_system.message_pack_now();
 IF pack.revision IS NULL THEN RETURN NULL; END IF;
 SELECT k INTO kind_entry FROM jsonb_array_elements(pack.pack->'kinds') k WHERE k->>'id'='code';
 IF kind_entry IS NULL OR NOT kind_entry->'channels' ? 'sms' THEN RETURN NULL; END IF;
 keys:=appointment_system.message_template_keys(pack.pack,'code','sms',challenge.language,
  appointment_system.message_state(kind_entry->'states','{}'::jsonb));
 IF keys IS NULL OR NOT appointment_system.message_registered(pack.pack,keys,'sms') THEN RETURN NULL; END IF;
 label:='challenge:'||p_challenge||':'||challenge.generation;
 INSERT INTO appointment_system.message_jobs(subject,revision,event_key,kind,recipient,channel,lane,language,message_state,template_keys,
  pack_revision,snapshot,values_ciphertext,destination_digest,state,next_attempt_at)
 VALUES('code',1,label,'code','visitor','sms','verification_sms',challenge.language,
  appointment_system.message_state(kind_entry->'states','{}'::jsonb),keys,pack.revision,
  jsonb_build_object('format',3,'challenge_id',p_challenge,'language',challenge.language),p_values_ciphertext,
  appointment_system.message_digest(challenge.phone),'pending',clock_timestamp())
 ON CONFLICT ON CONSTRAINT message_jobs_one DO NOTHING
 RETURNING id INTO job;
 IF job IS NULL THEN
  SELECT id INTO job FROM appointment_system.message_jobs WHERE subject='code' AND event_key=label AND kind='code' AND channel='sms';
 END IF;
 RETURN job;
END $$;

-- =====================================================================================================
-- E. The triggers that call the rule (plan §4.2, §4.7, §4.11; C4: checkout, payment acceptance, the staff move,
-- the staff cancel and the contact correction are not re-made for messages: the booking's own row is the event).
-- =====================================================================================================

-- E1. A format 3 booking's own transitions (plan §4.2), after its row is written, inside its transaction:
-- inserted already `confirmed` (a direct booking, 050) or `held`/`payment_review`/`expired` -> `confirmed` (a
-- payment accepted) -> confirmed; `confirmed` -> `cancelled` -> cancelled; still `confirmed` with a higher
-- revision and another time (a staff move) -> moved, with the earlier time from the old row; still `confirmed`
-- with a higher revision, the same time and another phone or email (the owner's contact correction, 051:194;
-- re-made by S3 in 054, which keeps this row change) -> contact_corrected. A hold that becomes `expired` never
-- sends anything. Any other update (a receipt revoked, personal details erased by retention, 055) queues
-- nothing. When the revision rises or the booking leaves `confirmed`, the held WhatsApp rows and held
-- confirmation emails of earlier revisions are suppressed (their Meet will never come).
CREATE FUNCTION appointment_system.format3_messages_booking() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF NEW.service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb THEN RETURN NULL; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state='confirmed' THEN PERFORM appointment_system.queue_format3_booking(NEW.id,'confirmed',NULL,''); END IF;
  RETURN NULL;
 END IF;
 IF NEW.revision>OLD.revision OR (OLD.state='confirmed' AND NEW.state<>'confirmed') THEN
  UPDATE appointment_system.message_jobs SET state='suppressed',last_error_code='message_obsolete_revision'
  WHERE subject='booking' AND booking_id=NEW.id AND state='held' AND (revision<NEW.revision OR NEW.state<>'confirmed');
  UPDATE appointment_system.delivery_jobs SET state='suppressed',last_error_code='email_obsolete_revision'
  WHERE booking_id=NEW.id AND kind='booking_ack' AND state='pending' AND next_attempt_at='infinity'
   AND first_attempt_at IS NULL AND lease_token IS NULL AND (booking_revision<NEW.revision OR NEW.state<>'confirmed');
 END IF;
 IF OLD.state IN ('held','payment_review','expired') AND NEW.state='confirmed' THEN
  PERFORM appointment_system.queue_format3_booking(NEW.id,'confirmed',NULL,'');
 ELSIF OLD.state='confirmed' AND NEW.state='cancelled' THEN
  PERFORM appointment_system.queue_format3_booking(NEW.id,'cancelled',NULL,'');
 ELSIF OLD.state='confirmed' AND NEW.state='confirmed' AND NEW.revision>OLD.revision THEN
  IF NEW.starts_at IS DISTINCT FROM OLD.starts_at OR NEW.ends_at IS DISTINCT FROM OLD.ends_at THEN
   PERFORM appointment_system.queue_format3_booking(NEW.id,'moved',jsonb_build_object('starts_at',OLD.starts_at,'ends_at',OLD.ends_at,
    'revision',OLD.revision,'ical_uid',(SELECT ical_uid FROM appointment_system.meeting_events WHERE booking_id=OLD.id AND booking_revision=OLD.revision)),'');
  ELSIF NEW.phone IS DISTINCT FROM OLD.phone OR NEW.email IS DISTINCT FROM OLD.email THEN
   PERFORM appointment_system.queue_format3_booking(NEW.id,'contact_corrected',NULL,'');
  END IF;
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER zz_format3_messages_booking AFTER INSERT OR UPDATE OF state,revision,starts_at,ends_at,email,phone
ON appointment_system.bookings FOR EACH ROW EXECUTE FUNCTION appointment_system.format3_messages_booking();

-- E2. "Payment to review" (plan §4.2, §4.11): a format 3 `payment_review` email job to her (`resource`, after
-- 038's routing) queues `paymentReview` to her on WhatsApp and SMS, once per review (its own event key).
CREATE FUNCTION appointment_system.format3_messages_payment_review() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF NEW.kind='payment_review' AND NEW.recipient_role='resource' AND EXISTS(SELECT 1 FROM appointment_system.bookings
   WHERE id=NEW.booking_id AND service_snapshot->'settings_version'='3'::jsonb) THEN
  PERFORM appointment_system.queue_format3_booking(NEW.booking_id,'payment_review',NULL,'payment_review:'||NEW.event_key);
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER zz_format3_messages_payment_review AFTER INSERT ON appointment_system.delivery_jobs
FOR EACH ROW EXECUTE FUNCTION appointment_system.format3_messages_payment_review();

-- E3. Her Meet made (046's finish writes the meeting record, re-made in F1): the held rows of that revision go.
CREATE FUNCTION appointment_system.format3_messages_meeting() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF NEW.state='ready' AND (TG_OP='INSERT' OR OLD.state IS DISTINCT FROM 'ready') THEN
  PERFORM appointment_system.release_format3_messages(NEW.booking_id,NEW.booking_revision);
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER zz_format3_messages_meeting AFTER INSERT OR UPDATE OF state ON appointment_system.meeting_events
FOR EACH ROW EXECUTE FUNCTION appointment_system.format3_messages_meeting();

-- E4. The team's email when an astrologer's payment account is marked (plan §4.11; the money session's hand-on):
-- `problem` set (from none, or replaced by the mix-up alarm) -> one teamNotice (refused, nokeys or mismatch),
-- once per mark. No key, merchant secret or visitor detail.
CREATE FUNCTION appointment_system.format3_messages_payment_account() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF NEW.problem IS NOT NULL AND NEW.problem IS DISTINCT FROM OLD.problem THEN
  PERFORM appointment_system.queue_format3_messages('team',NEW.id,'team_account');
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER zz_format3_messages_payment_account AFTER UPDATE OF problem ON appointment_system.provider_payment_accounts
FOR EACH ROW EXECUTE FUNCTION appointment_system.format3_messages_payment_account();

-- E5. The confirmation email waits for the Meet link (plan §4.7, C7): a format 3 Google Meet `booking_ack` (the
-- visitor's, hers and an agency copy, any revision) is written `pending` with next_attempt_at 'infinity' and no
-- send deadline unless that revision's meeting is already ready. The email claim never reaches such a row
-- (next_attempt_at <= now()), and the gathered due work leaves it out (055); F1 releases it. And a format 3
-- booking never gets an email of another kind (review (a) A2; C8): `booking_details`, `booking_receipt` and any
-- other email kind would be rendered in version 2's words, so it is written `suppressed`
-- (`email_kind_unavailable`); only booking_ack, booking_cancelled and payment_review are format 3 emails.
-- PostgreSQL fires BEFORE triggers in name order, so this runs after resource_notification_before (038) has set
-- the role.
CREATE FUNCTION appointment_system.hold_format3_confirmation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE snapshot jsonb;
BEGIN
 IF NOT appointment_system.is_email_job(NEW.kind,NEW.recipient_role) OR NEW.state IS DISTINCT FROM 'pending' THEN RETURN NEW; END IF;
 SELECT service_snapshot INTO snapshot FROM appointment_system.bookings WHERE id=NEW.booking_id;
 IF snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb THEN RETURN NEW; END IF;
 IF NEW.kind NOT IN ('booking_ack','booking_cancelled','payment_review') THEN
  NEW.state:='suppressed'; NEW.last_error_code:='email_kind_unavailable';
 ELSIF NEW.kind='booking_ack' AND snapshot->>'meeting'='google_meet'
  AND NOT EXISTS(SELECT 1 FROM appointment_system.meeting_events WHERE booking_id=NEW.booking_id
   AND booking_revision=NEW.booking_revision AND state='ready') THEN
  NEW.next_attempt_at:='infinity'; NEW.send_deadline_at:=NULL;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER resource_notification_zz_hold_for_meet BEFORE INSERT ON appointment_system.delivery_jobs
FOR EACH ROW EXECUTE FUNCTION appointment_system.hold_format3_confirmation();

-- E6. The agency copy (plan §4.7, D-131). Body of 038:843-854 with one gate: a format 3 booking's notice to her is
-- copied to the agency only while the saved document's `messages.team_copy` is true (this website: false); the
-- copy then carries no birth details (the format 3 renderer, S5). Versions 1 and 2 unchanged.
CREATE OR REPLACE FUNCTION appointment_system.copy_management_notification() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF NEW.recipient_role='resource' THEN
  IF EXISTS(SELECT 1 FROM appointment_system.bookings WHERE id=NEW.booking_id AND service_snapshot->'settings_version'='3'::jsonb)
   AND appointment_system.current_business()#>'{messages,team_copy}' IS DISTINCT FROM 'true'::jsonb THEN RETURN NEW; END IF;
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,event_key,payload)
  VALUES(gen_random_uuid(),NEW.booking_id,NEW.kind,'agency',NEW.booking_revision,NEW.event_key,NEW.payload)
  ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
 END IF;
 RETURN NEW;
END $$;

-- =====================================================================================================
-- F. Re-made bodies.
-- =====================================================================================================

-- F1. Her Meet finished (plan §4.7, §4.9). Body of 046:49-111 (the latest copy) with three changes, format 3 only:
-- (1) the meeting record keeps Google's iCalUID when given (a new 8-argument form; the 7-argument one, kept for
-- its callers, records none); (2) no `booking_details` email is queued (C8: the confirmation carries the link);
-- (3) the held confirmation emails of that revision are released (next_attempt_at now). The held WhatsApp rows
-- are released by E3 on the meeting record itself. Versions 1 and 2 unchanged.
CREATE FUNCTION appointment_system.entry_finish_google_delivery(p_job uuid, p_lease uuid, p_state text, p_provider text, p_meet text, p_error text, p_delay integer, p_ical_uid text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $_$
DECLARE j appointment_system.delivery_jobs%ROWTYPE; b appointment_system.bookings%ROWTYPE; booking uuid; stale boolean; expected_event text;in_person boolean; v3 boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
    IF p_state IS NULL OR p_state NOT IN ('done','waiting','failed','attention','obsolete') OR p_delay IS NULL OR p_delay NOT BETWEEN 15 AND 3600
       OR (p_error IS NOT NULL AND p_error !~ '^[a-z_]{1,80}$')
       OR (p_ical_uid IS NOT NULL AND (length(p_ical_uid) NOT BETWEEN 3 AND 255 OR p_ical_uid ~ '[[:cntrl:][:space:]]')) THEN RETURN false; END IF;
    SELECT booking_id INTO booking FROM appointment_system.delivery_jobs WHERE id=p_job;
    SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR SHARE;
    IF NOT FOUND THEN RETURN false; END IF;
    v3:=b.service_snapshot->'settings_version'='3'::jsonb;
    SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=p_job FOR UPDATE;
    IF NOT FOUND OR j.lease_token IS DISTINCT FROM p_lease OR p_lease IS NULL OR j.state<>'processing'
       OR j.lease_expires_at<=clock_timestamp() OR NOT appointment_system.transport_claim_current(to_jsonb(j)) THEN RETURN false; END IF;
    IF j.kind NOT IN ('booking_calendar','sheet_booking') AND NOT(j.kind='booking_cancelled' AND j.recipient_role='calendar') THEN RETURN false; END IF;
    in_person:=j.kind<>'sheet_booking' AND coalesce(j.payload#>>'{service_snapshot,meeting}'='in_person',false);
    IF in_person AND (p_meet IS NOT NULL OR p_state='waiting'
      OR j.payload->>'resource_id' IS DISTINCT FROM j.payload#>>'{service_snapshot,resource_id}'
      OR appointment_system.google_resource_owner('calendar_'||(j.payload->>'resource_id')) IS NULL) THEN RETURN false;END IF;
    IF j.kind<>'sheet_booking' AND NOT in_person AND p_state IN ('done','waiting','obsolete')
      AND (j.payload#>'{service_snapshot,settings_version}'='3'::jsonb
       OR EXISTS(SELECT 1 FROM appointment_system.booking_policies WHERE version=b.policy_version AND specification->'version'='3'::jsonb))
      AND (j.payload->>'resource_id' IS DISTINCT FROM j.payload#>>'{service_snapshot,resource_id}'
       OR j.payload->>'resource_id' IS DISTINCT FROM b.resource_id
       OR appointment_system.google_resource_owner('calendar_'||(j.payload->>'resource_id')) IS NULL) THEN RETURN false;END IF;
    stale:=b.state<>'confirmed' OR b.revision<>j.booking_revision;
    IF p_state='obsolete' THEN
      IF j.kind<>'booking_calendar' OR NOT stale THEN RETURN false; END IF;
      IF NOT in_person THEN UPDATE appointment_system.meeting_events SET state='cancelled',meet_url=NULL WHERE booking_id=b.id AND booking_revision=j.booking_revision;END IF;
    ELSIF j.kind='booking_calendar' AND p_state IN ('done','waiting') THEN
      expected_event:=appointment_system.calendar_event_identity(b.id,j.booking_revision,b.calendar_protocol);
      IF p_provider IS DISTINCT FROM expected_event THEN RETURN false; END IF;
      IF NOT in_person THEN
      INSERT INTO appointment_system.meeting_events(booking_id,booking_revision,event_id,state,meet_url,ical_uid)
        VALUES(b.id,j.booking_revision,p_provider,CASE WHEN p_state='done' THEN 'ready' ELSE 'waiting' END,p_meet,p_ical_uid)
        ON CONFLICT(booking_id,booking_revision) DO UPDATE SET state=excluded.state,meet_url=excluded.meet_url,
         ical_uid=coalesce(excluded.ical_uid,appointment_system.meeting_events.ical_uid);
      END IF;
      IF stale THEN
        INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
          VALUES(gen_random_uuid(),b.id,'booking_cancelled','calendar',j.booking_revision,j.payload)
          ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO UPDATE
          SET state='pending',next_attempt_at=clock_timestamp(),lease_token=NULL,lease_expires_at=NULL;
      ELSIF p_state='done' AND NOT in_person THEN
        INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,event_key,payload) SELECT gen_random_uuid(),b.id,'sheet_booking',destination,j.booking_revision,'meeting-ready',appointment_system.booking_snapshot(b.id) FROM unnest(ARRAY['client_sheet','agency_sheet'])destination ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
        IF v3 THEN
         UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp()
          WHERE booking_id=b.id AND booking_revision=j.booking_revision AND kind='booking_ack' AND state='pending' AND next_attempt_at='infinity';
        ELSIF b.email IS NOT NULL THEN
         INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision)
          VALUES(gen_random_uuid(),b.id,'booking_details','customer',j.booking_revision)
          ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
        END IF;
      END IF;
    ELSIF j.kind='booking_cancelled' AND p_state='done' AND NOT in_person THEN
      UPDATE appointment_system.meeting_events SET state='cancelled',meet_url=NULL
        WHERE booking_id=b.id AND booking_revision=j.booking_revision;
    END IF;
    UPDATE appointment_system.delivery_jobs SET state=CASE WHEN p_state='obsolete' THEN 'suppressed' WHEN stale AND j.kind='booking_calendar' AND p_state IN ('done','waiting') THEN 'suppressed'
      WHEN p_state='done' THEN 'completed' WHEN p_state='attention' THEN 'needs_review' WHEN p_state='waiting' THEN 'retry_wait' ELSE 'retry_wait' END,
      provider_id=coalesce(p_provider,provider_id),last_error_code=p_error,
      next_attempt_at=clock_timestamp()+make_interval(secs=>p_delay),lease_token=NULL,lease_expires_at=NULL WHERE id=p_job;
    RETURN true;
END
$_$;

-- The 7-argument form (046's signature, owner and grants kept): the same, with no iCalUID.
CREATE OR REPLACE FUNCTION appointment_system.entry_finish_google_delivery(p_job uuid, p_lease uuid, p_state text, p_provider text, p_meet text, p_error text, p_delay integer) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 RETURN appointment_system.entry_finish_google_delivery(p_job,p_lease,p_state,p_provider,p_meet,p_error,p_delay,NULL::text);
END $$;

-- The worker's 8-argument entry (as 001:4647's 7-argument one).
CREATE FUNCTION appointment_system.finish_google_delivery(p_job uuid, p_lease uuid, p_state text, p_provider text, p_meet text, p_error text, p_delay integer, p_ical_uid text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['worker']); RETURN appointment_system.entry_finish_google_delivery(p_job, p_lease, p_state, p_provider, p_meet, p_error, p_delay, p_ical_uid); END $$;

-- F2. A format 3 email's frozen facts (S2's answer to S5, with S5's 14:20 request): built once, at the job's first
-- claim (the email claims, re-made below, keep them for every retry). The booking's or interest's facts (C9, C10)
-- plus the pack kind this email is, its state (C1, exactly as a message_jobs row of that kind gets it), its language
-- (the visitor's booking or interest language; hers from the saved document, else frozen, else the document's
-- first) and the pack revision the state was judged with. `previous` and a cancellation's `ical_uid`: F2a; a
-- payment review's `review`: C9b.
-- Booking emails: booking_ack -> booking / bookingTeacher (moved / movedTeacher after a move; booking after a
-- contact correction), booking_cancelled -> cancelled / cancelledTeacher, payment_review -> paymentReview; the
-- agency copy (team_copy) is her kind. Interest emails: acknowledgement -> enqAck, teacher_notice -> enqTeacher.
-- F2a. The latest meeting of a booking that was made before a revision (WT's finding): the event a visitor's calendar
-- may hold, since her confirmation and move emails go only once their Meet is ready (C7): the highest revision
-- below `p_below` whose meeting was made (`ready`, or `cancelled` after it was), with its iCalUID and the times of
-- that revision (from the first staff move after it, else the booking's own). NULL when none was made.
CREATE FUNCTION appointment_system.message_meeting_made(p_booking uuid,p_below integer) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('starts_at',coalesce(moved.before_state->'starts_at',to_jsonb(b.starts_at)),
  'ends_at',coalesce(moved.before_state->'ends_at',to_jsonb(b.ends_at)),'revision',m.booking_revision,'ical_uid',m.ical_uid)
 FROM appointment_system.bookings b
 JOIN LATERAL (SELECT e.booking_revision,e.ical_uid FROM appointment_system.meeting_events e WHERE e.booking_id=b.id
  AND e.booking_revision<p_below AND e.state IN ('ready','cancelled') ORDER BY e.booking_revision DESC LIMIT 1) m ON true
 LEFT JOIN LATERAL (SELECT a.before_state FROM appointment_system.staff_appointment_actions a WHERE a.booking_id=b.id
  AND a.action='reschedule' AND a.previous_revision>=m.booking_revision ORDER BY a.previous_revision,a.created_at LIMIT 1) moved ON true
 WHERE b.id=p_booking
$$;

CREATE FUNCTION appointment_system.message_email_payload(p_booking uuid,p_revision integer,p_kind text,p_role text,p_payload jsonb,p_event_key text) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE b appointment_system.bookings%ROWTYPE; spec jsonb:=appointment_system.current_business(); provider jsonb; contact jsonb;
 change text; pack_kind text; pack appointment_system.message_packs%ROWTYPE; states jsonb; visitor boolean:=p_role='customer';
 made jsonb; earlier jsonb;
BEGIN
 SELECT * INTO b FROM appointment_system.bookings WHERE id=p_booking;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT entry INTO provider FROM jsonb_array_elements(CASE WHEN jsonb_typeof(spec->'providers')='array' THEN spec->'providers'
  ELSE '[]'::jsonb END) entry WHERE entry->>'id'=b.resource_id;
 contact:=appointment_system.message_her_contact(b.resource_id);
 change:=CASE WHEN p_payload->>'change_kind' IN ('rescheduled','contact_corrected') THEN p_payload->>'change_kind' END;
 pack_kind:=CASE p_kind
  WHEN 'booking_ack' THEN CASE WHEN change='rescheduled' THEN CASE WHEN visitor THEN 'moved' ELSE 'movedTeacher' END
   WHEN visitor THEN 'booking' ELSE 'bookingTeacher' END
  WHEN 'booking_cancelled' THEN CASE WHEN visitor THEN 'cancelled' ELSE 'cancelledTeacher' END
  WHEN 'payment_review' THEN 'paymentReview' END;
 SELECT * INTO pack FROM appointment_system.message_pack_now();
 SELECT k->'states' INTO states FROM jsonb_array_elements(CASE WHEN pack.revision IS NOT NULL THEN pack.pack->'kinds' ELSE '[]'::jsonb END) k
 WHERE k->>'id'=pack_kind;
 -- The event to cancel (WT's finding): a move's `previous` is the time before it (its UID, else the latest meeting
 -- made before it); a contact correction's and a cancellation's `previous` is the latest meeting made before this
 -- revision, and a cancellation's `ical_uid` is that meeting's (a staff cancel raises the revision past it).
 made:=appointment_system.message_meeting_made(b.id,p_revision);
 earlier:=CASE WHEN change='rescheduled' THEN appointment_system.message_previous(b.id,p_revision)
  WHEN change='contact_corrected' OR p_kind='booking_cancelled' THEN made END;
 IF change='rescheduled' AND earlier IS NOT NULL AND earlier->>'ical_uid' IS NULL AND made IS NOT NULL THEN
  earlier:=earlier||jsonb_build_object('ical_uid',made->'ical_uid'); END IF;
 RETURN appointment_system.message_booking_snapshot(b.id,contact,earlier,change,visitor)
  ||CASE WHEN p_kind='booking_cancelled' THEN jsonb_build_object('ical_uid',made->'ical_uid') ELSE '{}'::jsonb END
  ||CASE WHEN p_kind='payment_review' THEN jsonb_build_object('review',appointment_system.message_review(p_event_key)) ELSE '{}'::jsonb END
  ||jsonb_build_object('pack_kind',pack_kind,'pack_revision',pack.revision,
   'state',CASE WHEN states IS NOT NULL THEN appointment_system.message_state(states,appointment_system.message_booking_facts(b,contact)) END,
   'language',CASE WHEN visitor THEN coalesce(to_jsonb(b)->>'language',spec->'languages'->>0,'en')
    ELSE coalesce(provider->>'message_language',b.service_snapshot->>'message_language',spec->'languages'->>0,'en') END);
END $$;

CREATE FUNCTION appointment_system.message_interest_email_payload(p_request uuid,p_kind text) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE facts jsonb; pack appointment_system.message_packs%ROWTYPE; pack_kind text:=CASE p_kind WHEN 'acknowledgement' THEN 'enqAck'
  WHEN 'teacher_notice' THEN 'enqTeacher' END; states jsonb;
BEGIN
 facts:=appointment_system.message_interest_snapshot(p_request,p_kind='acknowledgement');
 IF facts IS NULL OR pack_kind IS NULL THEN RETURN facts; END IF;
 SELECT * INTO pack FROM appointment_system.message_pack_now();
 SELECT k->'states' INTO states FROM jsonb_array_elements(CASE WHEN pack.revision IS NOT NULL THEN pack.pack->'kinds' ELSE '[]'::jsonb END) k
 WHERE k->>'id'=pack_kind;
 RETURN facts||jsonb_build_object('pack_kind',pack_kind,'pack_revision',pack.revision,
  'state',CASE WHEN states IS NOT NULL THEN appointment_system.message_state(states,appointment_system.message_interest_facts(p_request)) END,
  'language',CASE WHEN p_kind='acknowledgement' THEN coalesce(facts#>>'{interest,language}','en') ELSE coalesce(facts->>'message_language','en') END);
END $$;

-- F3. Channel readiness (plan §4.12, S13): a visitor-facing kind lists a channel only while its switch and grid
-- cell are on and the channel is really usable. Email as 042:91 (the mail allowance, `p_email`). WhatsApp and
-- SMS: the connection recorded ready, a pack loaded, and every message of every pack kind on that grid row and
-- channel, in every language of the document, registered (C3). Order whatsapp, sms, email (the website's
-- contract.ts). STABLE now: it reads the connections and the pack.
CREATE FUNCTION appointment_system.message_channel_ready(p_spec jsonb,p_grid text,p_channel text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 WITH pack AS (SELECT p.pack FROM appointment_system.message_pack_now() p WHERE p.revision IS NOT NULL),
 kinds AS (SELECT k->>'id' AS id FROM pack CROSS JOIN LATERAL jsonb_array_elements(pack.pack->'kinds') k
  WHERE k->>'grid'=p_grid AND k->'channels' ? p_channel),
 langs AS (SELECT l FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(p_spec->'languages')='array' THEN p_spec->'languages' ELSE '[]'::jsonb END) l),
 entries AS (SELECT kinds.id,langs.l,e.value FROM kinds CROSS JOIN langs CROSS JOIN pack
  CROSS JOIN LATERAL jsonb_each(pack.pack->'index') e
  WHERE split_part(e.key,'|',1)=kinds.id AND split_part(e.key,'|',2)=p_channel AND split_part(e.key,'|',3)=langs.l)
 SELECT EXISTS(SELECT 1 FROM appointment_system.message_connections WHERE channel=p_channel AND state='ready')
  AND EXISTS(SELECT 1 FROM kinds) AND EXISTS(SELECT 1 FROM langs)
  AND NOT EXISTS(SELECT 1 FROM kinds CROSS JOIN langs WHERE NOT EXISTS(SELECT 1 FROM entries WHERE entries.id=kinds.id AND entries.l=langs.l))
  AND NOT EXISTS(SELECT 1 FROM entries CROSS JOIN pack WHERE NOT appointment_system.message_registered(pack.pack,
   ARRAY(SELECT jsonb_array_elements_text(entries.value)),p_channel))
$$;

-- Body of 042:91 (the latest copy) with WhatsApp and SMS joined.
CREATE OR REPLACE FUNCTION appointment_system.public_read_channels(p_spec jsonb,p_kind text,p_email boolean) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT to_jsonb(array_remove(ARRAY[
  CASE WHEN p_spec#>'{messages,channels,whatsapp}'='true'::jsonb AND p_spec#>ARRAY['messages','grid',p_kind,'whatsapp']='true'::jsonb
   AND appointment_system.message_channel_ready(p_spec,p_kind,'whatsapp') THEN 'whatsapp' END,
  CASE WHEN p_spec#>'{messages,channels,sms}'='true'::jsonb AND p_spec#>ARRAY['messages','grid',p_kind,'sms']='true'::jsonb
   AND appointment_system.message_channel_ready(p_spec,p_kind,'sms') THEN 'sms' END,
  CASE WHEN p_email AND p_spec#>'{messages,channels,email}'='true'::jsonb AND p_spec#>ARRAY['messages','grid',p_kind,'email']='true'::jsonb
   THEN 'email' END],NULL::text))
$$;

-- F4. A course interest's shape (045's interest_payload_valid, the latest copy), with the visitor's `language`:
-- exactly 15 keys now. Everything else unchanged.
CREATE OR REPLACE FUNCTION appointment_system.interest_payload_valid(p_payload jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE topics jsonb; note text; expected text;
BEGIN
 IF NOT coalesce(appointment_system.exact_keys(p_payload,ARRAY['format','teacher_id','offer_id','name','phone','email','topics',
   'note','consent','subject','message','source','kind','service_interest','language']),false) THEN RETURN false; END IF;
 IF octet_length(p_payload::text)>16000
  OR jsonb_typeof(p_payload->'format') IS DISTINCT FROM 'number' OR p_payload->>'format' IS DISTINCT FROM '3'
  OR NOT appointment_system.settings_id(p_payload->'teacher_id')
  OR jsonb_typeof(p_payload->'offer_id') NOT IN ('null','string')
  OR (jsonb_typeof(p_payload->'offer_id')='string' AND NOT appointment_system.settings_id(p_payload->'offer_id'))
  OR NOT appointment_system.bounded_text(p_payload->'name',2,100) OR NOT appointment_system.no_control_characters(p_payload->'name')
  OR jsonb_typeof(p_payload->'phone') IS DISTINCT FROM 'string' OR p_payload->>'phone' !~ '^\+[1-9][0-9]{6,14}$'
  OR jsonb_typeof(p_payload->'email') IS DISTINCT FROM 'string'
  OR (p_payload->>'email'<>'' AND (p_payload->>'email' !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$'
   OR length(p_payload->>'email') NOT BETWEEN 3 AND 254))
  OR jsonb_typeof(p_payload->'topics') IS DISTINCT FROM 'array'
  OR jsonb_typeof(p_payload->'note') IS DISTINCT FROM 'string'
  OR p_payload->'consent' IS DISTINCT FROM 'true'::jsonb
  OR p_payload->'source' IS DISTINCT FROM '"course"'::jsonb OR p_payload->'kind' IS DISTINCT FROM '"interest"'::jsonb
  OR p_payload->'service_interest' IS DISTINCT FROM p_payload->'offer_id'
  OR jsonb_typeof(p_payload->'subject') IS DISTINCT FROM 'string' OR jsonb_typeof(p_payload->'message') IS DISTINCT FROM 'string'
  OR p_payload->'language' NOT IN ('"en"'::jsonb,'"hi"'::jsonb) OR p_payload->'language' IS NULL
 THEN RETURN false; END IF;
 topics:=p_payload->'topics'; note:=p_payload->>'note';
 IF jsonb_array_length(topics)>6 OR (jsonb_array_length(topics)>0 AND p_payload->'offer_id'='null'::jsonb)
  OR length(note)>1000 OR note ~ '[\u0001-\u0009\u000B-\u001F\u007F-\u009F]'
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(topics) topic WHERE jsonb_typeof(topic)<>'string'
   OR length(topic#>>'{}') NOT BETWEEN 1 AND 40 OR NOT appointment_system.no_control_characters(topic))
 THEN RETURN false; END IF;
 IF p_payload->>'subject' IS DISTINCT FROM
   'Course interest: '||coalesce(p_payload->>'offer_id','not decided yet')||' '||chr(183)||' '||(p_payload->>'teacher_id')
 THEN RETURN false; END IF;
 expected:=CASE WHEN jsonb_array_length(topics)=0 THEN note
  ELSE note||CASE WHEN note<>'' THEN chr(10) ELSE '' END||'Topics: '||
   (SELECT string_agg(topic,', ' ORDER BY n) FROM jsonb_array_elements_text(topics) WITH ORDINALITY entry(topic,n)) END;
 RETURN p_payload->>'message' IS NOT DISTINCT FROM expected;
END $_$;

-- F5. Admission of a course interest under format 3 (plan §4.10, C19). Body of 045's entry_start_interest_v3 (the
-- latest copy) as a new 8-argument form with these changes: `p_turnstile` (S3's shape, requests.md) is 'verified'
-- only after Python's passing Turnstile check (§4.14; a visitor can never set it), else `turnstile_required`; the
-- payload's `language` (15 keys, F4) must be one of the document's languages;
-- after 045's quotas, at most 3 interests per mobile number in 24 hours and 60 an hour for the whole website
-- (`interest_limit_reached`), counted on admitted interests under one interest lock; jobs: the two Sheets rows as
-- today, the visitor's email thank-you (`acknowledgement`, only with an email and while the read lists email
-- for enquiry_received), the teacher's own email notice (`teacher_notice`, to her notification address, while
-- the email switch and her `enquiry_new` email cell are on and email is ready), the WhatsApp and SMS messages of
-- both (D5); no `practice_notice` (D-131). Lock order: 045's, then the interest lock after intake_settings.
CREATE FUNCTION appointment_system.entry_start_interest_v3(p_id uuid, p_receipt text, p_fingerprint text, p_payload jsonb, p_phone_key text, p_email_key text, p_receipt_key text, p_turnstile text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE e appointment_system.enquiries%ROWTYPE; saved appointment_system.intake_settings%ROWTYPE; spec jsonb;
 offer jsonb; teacher jsonb; phone_quota jsonb; email_quota jsonb; acknowledged boolean; noticed boolean; instant timestamptz;
 teacher_address text;
BEGIN
 -- 1. The enquiries' own request lock (001), before any row is read.
 PERFORM pg_advisory_xact_lock(hashtextextended('appointment-contact:'||p_id::text,0));
 -- 2. Replay: the same receipt, fingerprint and payload answer what was saved, even after a switch went off.
 SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=p_id FOR UPDATE;
 IF FOUND THEN
  IF e.receipt_digest IS DISTINCT FROM p_receipt OR e.request_fingerprint IS DISTINCT FROM p_fingerprint
   OR e.payload IS DISTINCT FROM p_payload THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN appointment_system.enquiry_view(p_id,p_receipt);
 END IF;
 -- 3. The flag row FOR SHARE (S3), then the saved document. Only format 3 has interests.
 SELECT * INTO saved FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=saved.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','contact_unavailable'); END IF;
 -- 4. Shape, the request's own values and the visitor's language; the email key exactly when an email was given.
 IF p_id IS NULL OR p_receipt IS NULL OR p_receipt !~ '^[a-f0-9]{64}$' OR p_fingerprint IS NULL OR p_fingerprint !~ '^[a-f0-9]{64}$'
  OR p_phone_key IS NULL OR p_phone_key !~ '^[a-f0-9]{64}$'
  OR p_receipt_key IS NULL OR p_receipt_key !~ '^[a-z0-9][a-z0-9_-]{0,31}$'
  OR NOT appointment_system.interest_payload_valid(p_payload)
  OR NOT spec->'languages' @> jsonb_build_array(p_payload->'language') THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 IF (p_payload->>'email'='') IS DISTINCT FROM (p_email_key IS NULL)
  OR (p_email_key IS NOT NULL AND p_email_key !~ '^[a-f0-9]{64}$') THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 -- 4b. The "are you a person" check (plan §4.14, C13): Python's verified Turnstile token.
 IF p_turnstile IS DISTINCT FROM 'verified' THEN RETURN jsonb_build_object('code','turnstile_required'); END IF;
 -- 5. Switches (D14), by the read's own rule.
 IF spec#>'{site,enquiry}' IS DISTINCT FROM 'true'::jsonb THEN RETURN jsonb_build_object('code','enquiry_closed'); END IF;
 IF p_payload->'offer_id'='null'::jsonb THEN
  IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'offers') course(item)
   CROSS JOIN LATERAL jsonb_array_elements(course.item->'teachers') listed(entry)
   WHERE listed.entry->'provider_id'=p_payload->'teacher_id' AND appointment_system.public_read_teacher_listed(spec,course.item,listed.entry))
  THEN RETURN jsonb_build_object('code','offer_unavailable'); END IF;
 ELSE
  SELECT item INTO offer FROM jsonb_array_elements(spec->'offers') item WHERE item->'id'=p_payload->'offer_id';
  SELECT entry INTO teacher FROM jsonb_array_elements(offer->'teachers') entry WHERE entry->'provider_id'=p_payload->'teacher_id';
  IF offer IS NULL OR teacher IS NULL OR NOT appointment_system.public_read_teacher_listed(spec,offer,teacher) THEN
   RETURN jsonb_build_object('code','offer_unavailable'); END IF;
 END IF;
 -- 6. Quotas (045): every attempt counts against each key it names, then either limit refuses it.
 phone_quota:=appointment_system.consume_request_limit('contact_phone',p_phone_key);
 IF p_email_key IS NOT NULL THEN email_quota:=appointment_system.consume_request_limit('contact_email',p_email_key); END IF;
 IF phone_quota->>'allowed' IS DISTINCT FROM 'true' OR (p_email_key IS NOT NULL AND email_quota->>'allowed' IS DISTINCT FROM 'true') THEN
  RETURN jsonb_build_object('code','please_wait'); END IF;
 -- 6b. The interest limits (C19, chunk 03 review R-5), on admitted interests, under one lock only interests take.
 instant:=clock_timestamp();
 PERFORM pg_advisory_xact_lock(hashtextextended('appointment-interest-limits',0));
 IF (SELECT count(*) FROM appointment_system.enquiries WHERE email_key=p_phone_key AND payload->>'format'='3'
     AND created_at>instant-interval '24 hours')>=3
  OR (SELECT count(*) FROM appointment_system.enquiries WHERE payload->>'format'='3' AND created_at>instant-interval '1 hour')>=60 THEN
  RETURN jsonb_build_object('code','interest_limit_reached'); END IF;
 -- 7. The row, received at once (D12); email_key holds this row's quota key, the keyed digest of the mobile number.
 INSERT INTO appointment_system.enquiries(request_id,email_key,receipt_digest,request_fingerprint,payload,code_expires_at,resend_after,verified_at,receipt_key_id,created_at)
 VALUES(p_id,p_phone_key,p_receipt,p_fingerprint,p_payload,instant,instant,instant,p_receipt_key,instant);
 -- 8. Jobs. Emails: the visitor's thank-you only with an email and while the read lists email for
 -- enquiry_received; the teacher's notice while email is on for her `enquiry_new` row and she has a
 -- notification address. Both Sheets always. Then WhatsApp and SMS (D5).
 acknowledged:=p_payload->>'email'<>''
  AND (appointment_system.public_read_channels(spec,'enquiry_received',appointment_system.public_read_email_ready(spec)) ? 'email');
 teacher_address:=lower(appointment_system.installation_value('resource_notifications.'||(p_payload->>'teacher_id')));
 noticed:=teacher_address ~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$'
  AND spec#>'{messages,channels,email}'='true'::jsonb AND spec#>'{messages,grid,enquiry_new,email}'='true'::jsonb
  AND appointment_system.public_read_email_ready(spec);
 INSERT INTO appointment_system.enquiry_delivery_jobs(request_id,kind,generation,deadline_at,destination)
 SELECT p_id,k,0,instant+interval '24 hours',CASE WHEN k='teacher_notice' THEN teacher_address END
 FROM unnest(ARRAY['acknowledgement','teacher_notice','client_sheet','agency_sheet']) k
 WHERE (k<>'acknowledgement' OR acknowledged) AND (k<>'teacher_notice' OR noticed);
 PERFORM appointment_system.queue_format3_interest(p_id);
 -- 9. The enquiry view, whose state is `received`.
 RETURN appointment_system.enquiry_view(p_id,p_receipt);
END $_$;

-- The 7-argument forms (045's signatures, owners and grants kept) carry no Turnstile check: under format 3 they
-- answer `turnstile_required` (fail closed) after the same replay, shape and switch steps.
CREATE OR REPLACE FUNCTION appointment_system.entry_start_interest_v3(p_id uuid, p_receipt text, p_fingerprint text, p_payload jsonb, p_phone_key text, p_email_key text, p_receipt_key text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 RETURN appointment_system.entry_start_interest_v3(p_id,p_receipt,p_fingerprint,p_payload,p_phone_key,p_email_key,p_receipt_key,NULL::text);
END $$;

-- The web entry, in 045's pattern (the maintenance barrier, the caller check, then the entry), 8 arguments.
CREATE FUNCTION appointment_system.api_start_interest(p_id uuid, p_receipt text, p_fingerprint text, p_payload jsonb, p_phone_key text, p_email_key text, p_receipt_key text, p_turnstile text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 RETURN appointment_system.entry_start_interest_v3(p_id,p_receipt,p_fingerprint,p_payload,p_phone_key,p_email_key,p_receipt_key,p_turnstile);
END $$;

-- =====================================================================================================
-- G. The worker's side (interfaces §5, §7; S4's requests).
-- =====================================================================================================

-- G1. "A confirmation is waiting for its Meet" (plan §4.2, §4.11): a format 3 Google Meet booking, confirmed, whose
-- meeting for its current revision is not ready 30 minutes after that revision's confirmation messages were
-- queued (any state; they are always written, D2), and whose team notice is not yet queued. One rule for the
-- due row (S6, "Due work") and the queueing (G2).
CREATE VIEW appointment_system.message_meet_waiting AS
 SELECT b.id AS booking_id,b.revision,first.queued_at+interval '30 minutes' AS due
 FROM appointment_system.bookings b
 CROSS JOIN LATERAL (SELECT min(m.created_at) AS queued_at FROM appointment_system.message_jobs m
  WHERE m.subject='booking' AND m.booking_id=b.id AND m.revision=b.revision AND m.kind IN ('booking','moved')) first
 WHERE b.state='confirmed' AND b.service_snapshot->'settings_version'='3'::jsonb AND b.service_snapshot->>'meeting'='google_meet'
  AND first.queued_at IS NOT NULL
  AND NOT EXISTS(SELECT 1 FROM appointment_system.meeting_events e WHERE e.booking_id=b.id AND e.booking_revision=b.revision AND e.state='ready')
  AND NOT EXISTS(SELECT 1 FROM appointment_system.message_jobs t WHERE t.subject='team' AND t.kind='teamNotice'
   AND t.event_key='meet_waiting:'||b.id||':'||b.revision);
REVOKE ALL ON appointment_system.message_meet_waiting FROM PUBLIC;

CREATE FUNCTION appointment_system.queue_meet_waiting_notices() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE item record; written integer:=0;
BEGIN
 FOR item IN SELECT booking_id FROM appointment_system.message_meet_waiting WHERE due<=clock_timestamp() ORDER BY due,booking_id LIMIT 20 LOOP
  written:=written+appointment_system.queue_format3_messages('team',item.booking_id,'team_meet_waiting');
 END LOOP;
 RETURN written;
END $$;

-- G2. The claim (worker): one due row of that lane, leased for 90 seconds, with its real destination resolved now
-- (the visitor's phone from the booking or interest; her mobile from her row; the team's address; the code's
-- number from its challenge). The `messages` lane first queues the due "Meet waiting" notices. On the way it
-- closes rows that can no longer be sent: a booking's message of another revision or state (suppressed; a
-- payment review is not revision-bound), a confirmation or change after the consultation began (suppressed), a
-- code whose challenge is expired or verified, or replaced by a later send (suppressed: only the latest code
-- goes), a row whose destination is gone (not_sent `no_destination`); and a lost lease (S4's request): the
-- send may have reached MSG91, which has no idempotency key, so the row becomes `delivery_unknown` and is never
-- sent again by itself (one rule for every channel). SQL null when nothing is due.
CREATE FUNCTION appointment_system.entry_claim_message_job(p_lane text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE candidate record; j appointment_system.message_jobs%ROWTYPE; b appointment_system.bookings%ROWTYPE;
 e appointment_system.enquiries%ROWTYPE; challenge record; destination text; closed text;
BEGIN
 IF p_lane IS NULL OR p_lane NOT IN ('verification_sms','messages') THEN RETURN NULL; END IF;
 IF p_lane='messages' THEN PERFORM appointment_system.queue_meet_waiting_notices(); END IF;
 FOR candidate IN SELECT id,booking_id FROM appointment_system.message_jobs
  WHERE lane=p_lane AND state IN ('pending','processing') AND next_attempt_at<=clock_timestamp()
   AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) ORDER BY next_attempt_at,id LIMIT 20 LOOP
  IF candidate.booking_id IS NOT NULL THEN
   SELECT * INTO b FROM appointment_system.bookings WHERE id=candidate.booking_id FOR SHARE SKIP LOCKED;
   IF NOT FOUND THEN CONTINUE; END IF;
  END IF;
  SELECT * INTO j FROM appointment_system.message_jobs WHERE id=candidate.id AND state IN ('pending','processing')
   AND next_attempt_at<=clock_timestamp() AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  IF j.state='processing' THEN
   UPDATE appointment_system.message_jobs SET state='delivery_unknown',lease_token=NULL,lease_expires_at=NULL,values_ciphertext=NULL,
    last_error_code='message_lease_lost' WHERE id=j.id;
   CONTINUE;
  END IF;
  closed:=NULL; destination:=NULL;
  IF j.subject='booking' THEN
   IF j.kind<>'paymentReview' AND (b.revision<>j.revision OR (j.kind IN ('cancelled','cancelledTeacher') AND b.state<>'cancelled')
     OR (j.kind NOT IN ('cancelled','cancelledTeacher') AND b.state<>'confirmed')) THEN closed:='message_obsolete_revision';
   ELSIF j.kind IN ('booking','bookingTeacher','moved','movedTeacher') AND b.starts_at<=clock_timestamp() THEN closed:='message_deadline_passed';
   ELSIF j.recipient='visitor' THEN destination:=CASE WHEN b.phone ~ '^\+[1-9][0-9]{6,14}$' THEN b.phone END;
   ELSE destination:=appointment_system.message_her_phone(appointment_system.message_her_contact(b.resource_id)); END IF;
  ELSIF j.subject='interest' THEN
   SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=j.request_id;
   destination:=CASE WHEN j.recipient='visitor' THEN CASE WHEN e.payload->>'phone' ~ '^\+[1-9][0-9]{6,14}$' THEN e.payload->>'phone' END
    ELSE appointment_system.message_her_phone(appointment_system.message_her_contact(e.payload->>'teacher_id')) END;
  ELSIF j.subject='team' THEN
   destination:=lower(appointment_system.installation_value('owners.agency_email'));
   IF destination !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$' THEN destination:=NULL; END IF;
  ELSE
   SELECT c.phone,c.expires_at,c.verified_at,c.generation INTO challenge FROM appointment_system.phone_code_challenges c
   WHERE c.id=substring(j.event_key FROM '^challenge:([0-9a-f-]{36}):')::uuid;
   IF NOT FOUND OR challenge.verified_at IS NOT NULL OR challenge.expires_at<=clock_timestamp() THEN closed:='message_code_expired';
   ELSIF substring(j.event_key FROM ':([0-9]+)$')::integer<challenge.generation THEN closed:='message_code_replaced';
   ELSIF challenge.phone ~ '^\+[1-9][0-9]{6,14}$' THEN destination:=challenge.phone; END IF;
  END IF;
  IF closed IS NOT NULL THEN
   UPDATE appointment_system.message_jobs SET state='suppressed',last_error_code=closed,values_ciphertext=NULL WHERE id=j.id;
   CONTINUE;
  END IF;
  IF destination IS NULL THEN
   UPDATE appointment_system.message_jobs SET state='not_sent',not_sent_reason='no_destination',values_ciphertext=NULL WHERE id=j.id;
   CONTINUE;
  END IF;
  UPDATE appointment_system.message_jobs SET state='processing',lease_token=gen_random_uuid(),lease_expires_at=clock_timestamp()+interval '90 seconds',
   attempts=attempts+1,destination_digest=appointment_system.message_digest(destination) WHERE id=j.id RETURNING * INTO j;
  RETURN jsonb_build_object('id',j.id,'lease_token',j.lease_token,'subject',j.subject,'booking_id',j.booking_id,'request_id',j.request_id,
   'provider_id',j.provider_id,'revision',j.revision,'event_key',j.event_key,'kind',j.kind,'recipient',j.recipient,'channel',j.channel,
   'lane',j.lane,'language',j.language,'state',j.message_state,'template_keys',to_jsonb(j.template_keys),'pack_revision',j.pack_revision,
   'values_ciphertext',j.values_ciphertext,'redirected_hint',j.redirected,'attempts',j.attempts,'created_at',j.created_at,
   'snapshot',j.snapshot,'destination',destination);
 END LOOP;
 RETURN NULL;
END $$;

-- G3. The outcome of one claimed row (worker). sent (MSG91's or Resend's request id), delivery_unknown (the answer
-- was lost: never sent again by itself), failed (refused for good), not_sent (the worker's mode rule or the
-- renderer: `p_error` is the reason), retry (an outage: again after 30 s, 2 min, 10 min, 30 min, 2 h; the code
-- lane after 15 s, 30 s, 60 s, 120 s, 240 s; failed `message_attempt_limit` at the 6th attempt). The code's
-- encrypted values are erased on every outcome but retry. False when the lease is not current.
CREATE FUNCTION appointment_system.entry_finish_message_job(p_id uuid,p_lease uuid,p_outcome text,p_provider_request_id text,p_error text,p_redirected boolean) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE j appointment_system.message_jobs%ROWTYPE; delay interval;
BEGIN
 IF p_outcome IS NULL OR p_outcome NOT IN ('sent','delivery_unknown','failed','retry','not_sent')
  OR (p_error IS NOT NULL AND p_error !~ '^[a-z0-9_]{1,80}$')
  OR (p_outcome='not_sent' AND (p_error IS NULL OR p_error NOT IN ('channel_off','cell_off','not_connected','message_pack_missing',
   'template_unregistered','no_destination','daily_limit','message_mode_missing','practice_recipients_missing')))
  OR (p_provider_request_id IS NOT NULL AND (length(p_provider_request_id) NOT BETWEEN 1 AND 200 OR p_provider_request_id ~ '[[:cntrl:][:space:]]'))
  OR (p_outcome='sent' AND p_provider_request_id IS NULL) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message outcome'; END IF;
 SELECT * INTO j FROM appointment_system.message_jobs WHERE id=p_id FOR UPDATE;
 IF NOT FOUND OR p_lease IS NULL OR j.lease_token IS DISTINCT FROM p_lease OR j.state<>'processing'
  OR j.lease_expires_at<=clock_timestamp() THEN RETURN false; END IF;
 IF p_outcome='retry' AND j.attempts<6 THEN
  delay:=CASE WHEN j.lane='verification_sms' THEN make_interval(secs=>15*power(2,least(j.attempts,5)-1))
   ELSE (ARRAY[interval '30 seconds',interval '2 minutes',interval '10 minutes',interval '30 minutes',interval '2 hours'])[least(j.attempts,5)] END;
  UPDATE appointment_system.message_jobs SET state='pending',next_attempt_at=clock_timestamp()+delay,lease_token=NULL,lease_expires_at=NULL,
   last_error_code=p_error,redirected=coalesce(p_redirected,redirected) WHERE id=j.id;
  RETURN true;
 END IF;
 UPDATE appointment_system.message_jobs SET
  state=CASE p_outcome WHEN 'retry' THEN 'failed' ELSE p_outcome END,
  not_sent_reason=CASE WHEN p_outcome='not_sent' THEN p_error END,
  provider_request_id=coalesce(p_provider_request_id,provider_request_id),
  last_error_code=CASE WHEN p_outcome='retry' THEN 'message_attempt_limit' WHEN p_outcome='sent' THEN NULL ELSE p_error END,
  sent_at=CASE WHEN p_outcome='sent' THEN clock_timestamp() END,
  redirected=coalesce(p_redirected,redirected),values_ciphertext=NULL,lease_token=NULL,lease_expires_at=NULL
 WHERE id=j.id;
 RETURN true;
END $$;

-- G4. MSG91's report (plan §4.4): a hint for a row we sent. Recorded once per (request id, status) and only for a
-- request id of ours; `delivery` keeps the furthest news (read, then delivered, then failed). Nothing else
-- changes and nothing becomes due. True when the report was new.
CREATE FUNCTION appointment_system.entry_note_message_delivery(p_provider_request_id text,p_status text,p_failure text,p_reported_at timestamptz) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF p_provider_request_id IS NULL OR length(p_provider_request_id) NOT BETWEEN 1 AND 200 OR p_provider_request_id ~ '[[:cntrl:][:space:]]'
  OR p_status IS NULL OR p_status NOT IN ('delivered','read','failed')
  OR (p_failure IS NOT NULL AND p_failure !~ '^[A-Za-z0-9_.:-]{1,80}$') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message report'; END IF;
 IF NOT EXISTS(SELECT 1 FROM appointment_system.message_jobs WHERE provider_request_id=p_provider_request_id) THEN RETURN false; END IF;
 INSERT INTO appointment_system.message_delivery_events(provider_request_id,status,failure_code,reported_at)
 VALUES(p_provider_request_id,p_status,p_failure,CASE WHEN p_reported_at BETWEEN clock_timestamp()-interval '400 days'
  AND clock_timestamp()+interval '1 day' THEN p_reported_at END)
 ON CONFLICT DO NOTHING;
 IF NOT FOUND THEN RETURN false; END IF;
 UPDATE appointment_system.message_jobs SET delivery=p_status WHERE provider_request_id=p_provider_request_id
  AND CASE p_status WHEN 'read' THEN 3 WHEN 'delivered' THEN 2 ELSE 1 END
   >coalesce(CASE delivery WHEN 'read' THEN 3 WHEN 'delivered' THEN 2 WHEN 'failed' THEN 1 END,0);
 RETURN true;
END $$;

-- G5. The entries behind the caller check (the maintenance barrier first, as 049's).
CREATE FUNCTION appointment_system.api_claim_message_job(p_lane text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 RETURN appointment_system.entry_claim_message_job(p_lane);
END $$;

CREATE FUNCTION appointment_system.api_finish_message_job(p_id uuid,p_lease uuid,p_outcome text,p_provider_request_id text,p_error text,p_redirected boolean) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 RETURN appointment_system.entry_finish_message_job(p_id,p_lease,p_outcome,p_provider_request_id,p_error,p_redirected);
END $$;

CREATE FUNCTION appointment_system.api_note_message_delivery(p_provider_request_id text,p_status text,p_failure text,p_reported_at timestamptz) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web','worker']);
 RETURN appointment_system.entry_note_message_delivery(p_provider_request_id,p_status,p_failure,p_reported_at);
END $$;

-- G6. Bodies re-made from their live definitions (pg_get_functiondef after 001-052, so the 030 maintenance barrier
-- is kept), each changed only as listed; signatures, owners and grants kept:
--  * append_mail_acceptance (latest 024:30), entry_begin_enquiry_send (001:2315), entry_finish_enquiry_delivery
--    (038:1099), entry_reconcile_email_event (038:1032), entry_reconcile_enquiry_email_event (038:1134),
--    entry_studio_inbox_retry (001:4323), finish_email_delivery (038:1005), resolved_mail_job (014:4): the new
--    enquiry email kind `teacher_notice` joins each list of enquiry email kinds beside `practice_notice` (A7).
--  * claim_recovery_turn (001:732): the lanes `verification_sms` (resource `code`) and `messages` (resource
--    `message`) (A8). begin_recovery_run (001:380): the run cursor turns over 11 lanes, not 9.
--  * entry_begin_email_send (001:2270, never re-made before; the walk-through's finding): a format 3 booking's
--    email (its claim payload's `format` 3) must carry exactly the job's frozen `reply_to` (her published email
--    for the visitor's, none at all for hers and the agency copy) instead of the installation's one address;
--    `from`, `tags` and every other check unchanged; versions 1/2 byte-identical.
--  * entry_request_receipt_copy (036:821; review (a) A2): a format 3 booking's "email me the details" answers
--    `copy_unavailable` (its `booking_receipt` would be version 2's words; E5 also suppresses any such job).
--  * entry_claim_email_delivery (051:135): a format 3 booking's `booking_ack`, `booking_cancelled` and
--    `payment_review` take the frozen facts of F2 (with pack_kind, state, language, pack_revision; a review's
--    `review`) as their payload
--    at the first claim; every other job and every
--    version 1/2 job builds exactly today's payload.
--  * entry_claim_enquiry_delivery (001:2434): `teacher_notice` keeps the quota-retry exemption of the two notice
--    kinds; a format 3 interest's `acknowledgement` and `teacher_notice` carry the interest's frozen facts
--    (C10, F2's second function) as `payload`; its Sheets rows and every version 1/2 job keep the stored payload. The teacher's
--    notice already carries its destination (F5), which the claim keeps.
--  * public_read_body (042:176): `site.phone_code`, the effective `booking_verification.sms` (plan §4.12, C25).
-- Live body (latest copy 024:30, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.append_mail_acceptance(p_kind text, p_job uuid, p_hash text, p_provider uuid)
 RETURNS text
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE data jsonb;acceptance_result text:='accepted';
BEGIN
 IF p_kind IS NULL OR p_hash IS NULL OR p_kind NOT IN('booking','contact','verification') OR p_job IS NULL OR p_provider IS NULL OR p_hash !~ '^[a-f0-9]{64}$' THEN RETURN 'invalid';END IF;
 IF p_kind='booking' THEN
  SELECT to_jsonb(j) INTO data FROM appointment_system.delivery_jobs j WHERE id=p_job AND appointment_system.is_email_job(j.kind,j.recipient_role) FOR UPDATE;
 ELSIF p_kind='verification' THEN
  SELECT to_jsonb(j) INTO data FROM appointment_system.booking_verification_mail j WHERE id=p_job FOR UPDATE;
 ELSE
  SELECT to_jsonb(j) INTO data FROM appointment_system.enquiry_delivery_jobs j WHERE id=p_job AND kind IN('verification','acknowledgement','practice_notice','teacher_notice') FOR UPDATE;
 END IF;
 IF data IS NULL OR data->>'first_attempt_at' IS NULL OR coalesce(data->>'message_hash',data->>'message_digest') IS DISTINCT FROM p_hash THEN RETURN 'invalid';END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('appointment-mail-provider:'||p_provider::text,0));
 IF EXISTS(SELECT 1 FROM appointment_system.historical_verification_receipts WHERE provider_id=p_provider)
 OR EXISTS(SELECT 1 FROM appointment_system.mail_acceptance_claims WHERE provider_id=p_provider AND result='accepted' AND(kind<>p_kind OR job_id<>p_job))
 OR EXISTS(SELECT 1 FROM appointment_system.mail_acceptance_claims WHERE kind=p_kind AND job_id=p_job AND result='accepted' AND(provider_id<>p_provider OR message_hash<>p_hash))
 OR EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE provider_id=p_provider::text AND recipient_role IN('customer','client') AND(p_kind<>'booking' OR id<>p_job))
 OR EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs WHERE provider_id=p_provider::text AND kind IN('verification','acknowledgement','practice_notice','teacher_notice') AND(p_kind<>'contact' OR id<>p_job))
 OR EXISTS(SELECT 1 FROM appointment_system.booking_verification_mail WHERE provider_id=p_provider AND(p_kind<>'verification' OR id<>p_job))
 OR(data->>'provider_id' IS NOT NULL AND data->>'provider_id'<>p_provider::text) THEN acceptance_result:='conflict';END IF;
 INSERT INTO appointment_system.mail_acceptance_claims(kind,job_id,provider_id,message_hash,result)
 VALUES(p_kind,p_job,p_provider,p_hash,acceptance_result) ON CONFLICT DO NOTHING;
 RETURN acceptance_result;
END $function$;

-- Live body (latest copy 001:2315, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.entry_begin_enquiry_send(p_job uuid, p_lease uuid, p_cipher text, p_digest text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE e appointment_system.enquiries%ROWTYPE;j appointment_system.enquiry_delivery_jobs%ROWTYPE;
 owner_id uuid; policy appointment_system.email_policy%ROWTYPE; instant timestamptz:=clock_timestamp();blocked text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT request_id INTO owner_id FROM appointment_system.enquiry_delivery_jobs WHERE id=p_job;
 SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=owner_id FOR SHARE;
 SELECT * INTO j FROM appointment_system.enquiry_delivery_jobs WHERE id=p_job FOR UPDATE;
 IF NOT FOUND OR j.kind NOT IN ('verification','acknowledgement','practice_notice','teacher_notice') OR p_lease IS NULL
  OR j.lease_token IS DISTINCT FROM p_lease OR j.state<>'processing' OR j.lease_expires_at<=clock_timestamp() OR NOT appointment_system.transport_claim_current(to_jsonb(j)) THEN RETURN NULL; END IF;
 IF NOT appointment_system.contact_job_eligible(e,j) OR (j.deadline_at<=instant AND (j.kind NOT IN('acknowledgement','practice_notice','teacher_notice') OR j.send_uncertain OR coalesce(j.last_error_code,'') NOT IN('daily_quota_exceeded','monthly_quota_exceeded','provider_rate_limited'))) THEN blocked:='contact_deadline_or_state';
 ELSIF j.first_attempt_at IS NOT NULL AND instant>=j.first_attempt_at+interval '23 hours' THEN blocked:='email_retry_window_closed';
 ELSIF appointment_system.email_recipient_suppressed(j.destination) THEN blocked:='email_recipient_suppressed'; END IF;
 IF blocked IS NOT NULL THEN
  UPDATE appointment_system.enquiry_delivery_jobs SET state=CASE WHEN kind='verification' THEN 'suppressed' ELSE 'needs_review' END,
   last_error_code=blocked,lease_token=NULL,lease_expires_at=NULL WHERE id=j.id; RETURN NULL;
 END IF;
 IF j.provider_id IS NOT NULL THEN
  UPDATE appointment_system.enquiry_delivery_jobs SET state='completed',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id; RETURN NULL;
 END IF;
 IF p_cipher IS NULL OR length(p_cipher) NOT BETWEEN 100 AND 32768 OR p_digest IS NULL OR p_digest !~ '^[a-f0-9]{64}$'
  OR (j.first_attempt_at IS NOT NULL AND (j.message_ciphertext IS DISTINCT FROM p_cipher OR j.message_digest IS DISTINCT FROM p_digest)) THEN RETURN NULL; END IF;
 blocked:=appointment_system.reserve_mail_budget(NULL,j.id,j.kind='verification');
 IF blocked IS NOT NULL THEN
  UPDATE appointment_system.enquiry_delivery_jobs SET state='pending',last_error_code=blocked,
   next_attempt_at=CASE WHEN kind='verification' THEN least(deadline_at,instant+interval '15 minutes') ELSE instant+interval '15 minutes' END,lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
  RETURN NULL;
 END IF;
 UPDATE appointment_system.enquiry_delivery_jobs SET message_ciphertext=p_cipher,message_digest=p_digest,message_format=CASE WHEN j.message_ciphertext IS NULL THEN 'v1' ELSE j.message_format END,message_digest_format=CASE WHEN j.message_ciphertext IS NULL THEN 'v1' ELSE j.message_digest_format END,
  first_attempt_at=coalesce(first_attempt_at,instant),prior_send_uncertain=send_uncertain,send_uncertain=true WHERE id=j.id RETURNING * INTO j;
 RETURN to_jsonb(j);
END $function$;

-- Live body (latest copy 038:1099, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.entry_finish_enquiry_delivery(p_job uuid, p_lease uuid, p_provider text, p_error text, p_attention boolean, p_delay integer)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE e appointment_system.enquiries%ROWTYPE;j appointment_system.enquiry_delivery_jobs%ROWTYPE;owner_id uuid;is_mail boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_delay IS NULL OR p_delay NOT BETWEEN 15 AND 86400 OR p_attention IS NULL
   OR (p_error IS NOT NULL AND p_error !~ '^[a-z_]{1,80}$') THEN RETURN false; END IF;
 SELECT request_id INTO owner_id FROM appointment_system.enquiry_delivery_jobs WHERE id=p_job;
 SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=owner_id FOR SHARE;
 SELECT * INTO j FROM appointment_system.enquiry_delivery_jobs WHERE id=p_job FOR UPDATE;
 IF NOT FOUND OR p_lease IS NULL OR j.lease_token IS DISTINCT FROM p_lease OR j.state<>'processing'
   OR j.lease_expires_at<=clock_timestamp() OR NOT appointment_system.transport_claim_current(to_jsonb(j)) THEN RETURN false; END IF;
 is_mail:=j.kind IN ('verification','acknowledgement','practice_notice','teacher_notice');
 IF NOT appointment_system.contact_job_eligible(e,j) THEN RETURN false; END IF;
 IF p_provider IS NOT NULL THEN
  IF is_mail THEN
   IF j.first_attempt_at IS NULL OR j.message_digest IS NULL OR p_provider !~ '^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$' THEN RETURN false; END IF;
   PERFORM pg_advisory_xact_lock(hashtextextended('appointment-mail-provider:'||p_provider,0));
   IF EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE provider_id=p_provider AND recipient_role IN ('customer','client','resource','agency'))
    OR EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs WHERE provider_id=p_provider AND id<>j.id AND kind IN ('verification','acknowledgement','practice_notice','teacher_notice')) THEN
    UPDATE appointment_system.enquiry_delivery_jobs SET state='needs_review',last_error_code='email_provider_conflict',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
    RETURN false;
   END IF;
  ELSIF p_provider !~ '^[A-Za-z0-9_-]{1,200}$' THEN RETURN false; END IF;
  IF j.provider_id IS NOT NULL AND j.provider_id<>p_provider THEN RETURN false; END IF;
 END IF;
 UPDATE appointment_system.enquiry_delivery_jobs SET provider_id=coalesce(p_provider,provider_id),
  state=CASE WHEN p_provider IS NOT NULL OR provider_id IS NOT NULL THEN CASE WHEN is_mail THEN 'completed' ELSE 'completed' END
   WHEN p_attention THEN 'needs_review' ELSE 'delivery_unknown' END,last_error_code=p_error,
  next_attempt_at=clock_timestamp()+make_interval(secs=>p_delay),lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
 RETURN true;
END $function$;

-- Live body (latest copy 038:1032, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.entry_reconcile_email_event()
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE e appointment_system.provider_inbox%ROWTYPE; j appointment_system.delivery_jobs%ROWTYPE;
 candidate record; provider_uuid uuid; job_uuid uuid; occurred timestamptz; code text;
BEGIN
 FOR candidate IN SELECT p.account_id,p.event_id,p.payload FROM appointment_system.provider_inbox p
   WHERE p.provider='resend' AND p.environment='live' AND p.processed_at IS NULL AND p.next_attempt_at<=clock_timestamp()
    AND (p.account_id=appointment_system.installation_value('sender.email')
     OR EXISTS(SELECT 1 FROM appointment_system.mail_connection m WHERE p.account_id=m.account_id
      OR EXISTS(SELECT 1 FROM jsonb_array_elements(m.legacy_identities) a WHERE a->>'event_account_id'=p.account_id)))
    AND NOT EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs c WHERE c.id::text=appointment_system.resolved_mail_job(p.account_id,p.payload)::text)
    AND NOT EXISTS(SELECT 1 FROM appointment_system.booking_verification_mail c WHERE c.id::text=appointment_system.resolved_mail_job(p.account_id,p.payload)::text)
   ORDER BY p.next_attempt_at,p.received_at,p.event_id LIMIT 20 LOOP
  code:=NULL;
  BEGIN
    job_uuid:=(appointment_system.resolved_mail_job(candidate.account_id,candidate.payload)::text)::uuid;
    provider_uuid:=(candidate.payload->>'email_id')::uuid;
    occurred:=(candidate.payload->>'occurred_at')::timestamptz;
  EXCEPTION WHEN invalid_text_representation OR invalid_datetime_format OR datetime_field_overflow THEN
    job_uuid:=NULL;provider_uuid:=NULL;occurred:=NULL;
  END;
  SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=job_uuid FOR UPDATE SKIP LOCKED;
  IF NOT FOUND AND EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE id=job_uuid) THEN CONTINUE; END IF;
  SELECT * INTO e FROM appointment_system.provider_inbox WHERE provider='resend'
    AND account_id=candidate.account_id AND environment='live' AND event_id=candidate.event_id
    AND processed_at IS NULL AND next_attempt_at<=clock_timestamp() FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  IF provider_uuid IS NOT NULL THEN PERFORM pg_advisory_xact_lock(hashtextextended('appointment-mail-provider:'||provider_uuid::text,0)); END IF;
  IF j.id IS NULL OR e.account_id IS DISTINCT FROM coalesce(j.mail_event_account_id,appointment_system.installation_value('sender.email')) OR provider_uuid IS NULL OR occurred IS NULL OR
    NOT appointment_system.is_email_job(j.kind,j.recipient_role) OR j.first_attempt_at IS NULL OR j.message_snapshot IS NULL THEN
    code:='email_event_job_unmatched';
  ELSIF (j.provider_id IS NOT NULL AND j.provider_id<>provider_uuid::text) OR
    EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE provider_id=provider_uuid::text AND id<>j.id AND recipient_role IN ('customer','client','resource','agency')) OR
    EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs WHERE provider_id=provider_uuid::text AND kind IN ('verification','acknowledgement','practice_notice','teacher_notice')) THEN
    code:='email_event_provider_conflict';
  ELSIF e.payload->>'event' NOT IN ('email.sent','email.delivered','email.delivery_delayed','email.bounced','email.complained','email.failed','email.suppressed')
    OR e.payload->>'event' IS NULL THEN code:='email_event_invalid';
  END IF;
  IF code IS NULL AND (occurred>clock_timestamp()+interval '5 minutes' OR NOT isfinite(occurred)) THEN
   code:='email_event_invalid'; END IF;
  IF code IS NULL AND e.payload->>'binding_version' IS NOT NULL AND (
   e.payload->>'binding_version'<>'2' OR (e.payload->>'mail_format' IS NOT NULL AND e.payload->>'mail_format' IS DISTINCT FROM j.mail_format) OR e.payload->>'recipient_hash' IS DISTINCT FROM
   encode(sha256(convert_to(lower(trim(j.destination)),'UTF8')),'hex') OR
   (e.payload->>'message_version' IS NOT NULL AND e.payload->>'message_version'<>j.template_version::text)) THEN
   code:='email_event_job_unmatched'; END IF;
  IF code IS NULL AND appointment_system.append_mail_acceptance('booking',j.id,j.message_hash,provider_uuid)<>'accepted' THEN
   code:='email_event_provider_conflict'; END IF;
  IF code IS NOT NULL THEN
    UPDATE appointment_system.provider_inbox SET attempts=attempts+1,last_error_code=code,
      next_attempt_at=clock_timestamp()+interval '1 hour' WHERE provider=e.provider AND account_id=e.account_id
      AND environment=e.environment AND event_id=e.event_id;
    RETURN false;
  END IF;
  INSERT INTO appointment_system.email_observations(event_id,job_id,provider_id,event_type,occurred_at)
    VALUES(e.event_id,j.id,provider_uuid,e.payload->>'event',occurred) ON CONFLICT(event_id) DO NOTHING;
  UPDATE appointment_system.delivery_jobs SET provider_id=provider_uuid::text,accepted_at=coalesce(accepted_at,clock_timestamp()),
    state=CASE WHEN state IN ('needs_review','suppressed') THEN state ELSE 'completed' END
    WHERE id=j.id AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp());
  UPDATE appointment_system.provider_inbox SET processed_at=clock_timestamp(),last_error_code=NULL,attempts=attempts+1
    WHERE provider=e.provider AND account_id=e.account_id AND environment=e.environment AND event_id=e.event_id;
  RETURN true;
 END LOOP;
 RETURN false;
END $function$;

-- Live body (latest copy 038:1134, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.entry_reconcile_enquiry_email_event()
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE candidate record;e appointment_system.provider_inbox%ROWTYPE;j appointment_system.enquiry_delivery_jobs%ROWTYPE;provider_uuid uuid;occurred timestamptz;fault text;
BEGIN
 FOR candidate IN SELECT p.account_id,p.event_id,p.payload FROM appointment_system.provider_inbox p
  JOIN appointment_system.enquiry_delivery_jobs d ON d.id::text=appointment_system.resolved_mail_job(p.account_id,p.payload)::text
  WHERE p.provider='resend' AND p.account_id=coalesce(d.mail_event_account_id,appointment_system.installation_value('sender.email')) AND p.environment='live'
    AND p.processed_at IS NULL AND p.next_attempt_at<=clock_timestamp() ORDER BY p.next_attempt_at,p.received_at LIMIT 20 LOOP
  SELECT * INTO j FROM appointment_system.enquiry_delivery_jobs WHERE id::text=appointment_system.resolved_mail_job(candidate.account_id,candidate.payload)::text FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  SELECT * INTO e FROM appointment_system.provider_inbox WHERE provider='resend' AND account_id=candidate.account_id
   AND environment='live' AND event_id=candidate.event_id AND processed_at IS NULL AND next_attempt_at<=clock_timestamp() FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  fault:=NULL;
  BEGIN
   provider_uuid:=(e.payload->>'email_id')::uuid;occurred:=(e.payload->>'occurred_at')::timestamptz;
  EXCEPTION WHEN invalid_text_representation OR invalid_datetime_format OR datetime_field_overflow THEN provider_uuid:=NULL;occurred:=NULL; END;
  IF provider_uuid IS NOT NULL THEN PERFORM pg_advisory_xact_lock(hashtextextended('appointment-mail-provider:'||provider_uuid::text,0)); END IF;
  IF j.kind NOT IN ('verification','acknowledgement','practice_notice','teacher_notice') OR j.first_attempt_at IS NULL OR j.message_digest IS NULL
   OR provider_uuid IS NULL OR occurred IS NULL OR NOT isfinite(occurred)
   OR e.payload->>'event' IS NULL OR e.payload->>'event' NOT IN ('email.sent','email.delivered','email.delivery_delayed','email.bounced','email.complained','email.failed','email.suppressed') THEN fault:='email_event_job_unmatched';
  ELSIF (j.provider_id IS NOT NULL AND j.provider_id<>provider_uuid::text)
   OR EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs WHERE provider_id=provider_uuid::text AND id<>j.id)
   OR EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE provider_id=provider_uuid::text AND recipient_role IN ('customer','client','resource','agency'))
   THEN fault:='email_event_provider_conflict'; END IF;
  IF fault IS NULL AND (occurred>clock_timestamp()+interval '5 minutes' OR NOT isfinite(occurred)) THEN
   fault:='email_event_invalid'; END IF;
  IF fault IS NULL AND e.payload->>'binding_version' IS NOT NULL AND (
   e.payload->>'binding_version'<>'2' OR (e.payload->>'mail_format' IS NOT NULL AND e.payload->>'mail_format' IS DISTINCT FROM j.mail_format) OR e.payload->>'recipient_hash' IS DISTINCT FROM
   encode(sha256(convert_to(lower(trim(j.destination)),'UTF8')),'hex') OR
   (e.payload->>'message_version' IS NOT NULL AND e.payload->>'message_version'<>j.template_version::text)) THEN
   fault:='email_event_job_unmatched'; END IF;
  IF fault IS NULL AND appointment_system.append_mail_acceptance('contact',j.id,j.message_digest,provider_uuid)<>'accepted' THEN
   fault:='email_event_provider_conflict'; END IF;
  IF fault IS NOT NULL THEN
   UPDATE appointment_system.provider_inbox SET attempts=attempts+1,last_error_code=fault,next_attempt_at=clock_timestamp()+interval '1 hour'
    WHERE provider=e.provider AND account_id=e.account_id AND environment=e.environment AND event_id=e.event_id; RETURN false;
  END IF;
  INSERT INTO appointment_system.enquiry_email_observations(event_id,job_id,provider_id,event_type,occurred_at)
   VALUES(e.event_id,j.id,provider_uuid,e.payload->>'event',occurred) ON CONFLICT(event_id) DO NOTHING;
  UPDATE appointment_system.enquiry_delivery_jobs SET provider_id=provider_uuid::text,
   state=CASE WHEN state IN ('needs_review','suppressed','suppressed') THEN state ELSE 'completed' END WHERE id=j.id
    AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp());
  UPDATE appointment_system.provider_inbox SET processed_at=clock_timestamp(),last_error_code=NULL,attempts=attempts+1
   WHERE provider=e.provider AND account_id=e.account_id AND environment=e.environment AND event_id=e.event_id;
  RETURN true;
 END LOOP; RETURN false;
END $function$;

-- Live body (latest copy 001:4323, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_inbox_retry(p_session text, p_client text, p_origin text, p_operation uuid, p_item text, p_revision integer, p_note text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE a jsonb;prior appointment_system.staff_reviews%ROWTYPE;current_revision integer;identity uuid;booking uuid;enquiry uuid;b appointment_system.bookings%ROWTYPE;
 j appointment_system.delivery_jobs%ROWTYPE;e appointment_system.enquiry_delivery_jobs%ROWTYPE;p appointment_system.payment_orders%ROWTYPE;instant timestamptz;
BEGIN
 a:=appointment_system.staff_actor(p_session,p_client,p_origin,CASE WHEN p_item LIKE 'enquiry:%' OR p_item LIKE 'enquiry-delivery:%' THEN 'enquiry' ELSE 'booking' END);
 IF a IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 IF p_operation IS NULL OR p_item IS NULL OR p_item !~ '^(payment|delivery|enquiry-delivery):[a-f0-9-]{36}$'
 OR p_revision IS NULL OR p_revision<0 OR p_revision>=2147483647 OR coalesce(length(btrim(p_note)),0) NOT BETWEEN 2 AND 1000 OR p_note ~ '[[:cntrl:]]'
 THEN RETURN jsonb_build_object('code','invalid_request');END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('appointment-staff-review:'||p_item,0));
 a:=appointment_system.staff_actor(p_session,p_client,p_origin,CASE WHEN p_item LIKE 'enquiry:%' OR p_item LIKE 'enquiry-delivery:%' THEN 'enquiry' ELSE 'booking' END);
 IF a IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 SELECT * INTO prior FROM appointment_system.staff_reviews WHERE operation_id=p_operation;
 IF FOUND THEN
  IF prior.action<>'retry' OR prior.item_key<>p_item OR prior.actor<>a->>'actor' OR prior.note<>p_note OR prior.revision<>p_revision+1 THEN RETURN jsonb_build_object('code','request_conflict');END IF;
  RETURN jsonb_build_object('code','retry_queued','revision',prior.revision);
 END IF;
 IF NOT EXISTS(SELECT 1 FROM appointment_system.staff_items(a->>'role') WHERE item_key=p_item) THEN RETURN jsonb_build_object('code','item_unavailable');END IF;
 SELECT coalesce(max(revision),0) INTO current_revision FROM appointment_system.staff_reviews WHERE item_key=p_item;
 IF current_revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed');END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.staff_reviews WHERE item_key=p_item AND action='retry' AND created_at>clock_timestamp()-interval '1 minute') THEN RETURN jsonb_build_object('code','retry_wait');END IF;
 identity:=split_part(p_item,':',2)::uuid;instant:=clock_timestamp();
 IF p_item LIKE 'delivery:%' THEN
  SELECT booking_id INTO booking FROM appointment_system.delivery_jobs WHERE id=identity;
  SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR SHARE;
  SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=identity FOR UPDATE;
  IF j.state NOT IN ('needs_review','retry_wait','delivery_unknown','pending','processing') OR j.lease_expires_at>instant THEN RETURN jsonb_build_object('code','retry_unavailable');END IF;
  IF appointment_system.is_email_job(j.kind,j.recipient_role) THEN
   IF j.provider_id IS NOT NULL OR (j.first_attempt_at IS NOT NULL AND instant>=j.first_attempt_at+interval '23 hours')
    OR (j.send_deadline_at IS NOT NULL AND j.send_deadline_at<=instant)
    OR (j.kind IN ('booking_ack','booking_details') AND b.starts_at<=instant)
    OR (j.kind<>'payment_review' AND (j.booking_revision<>b.revision OR (j.kind='booking_cancelled' AND b.state<>'cancelled') OR(j.kind<>'booking_cancelled' AND b.state<>'confirmed')))
    OR EXISTS(SELECT 1 FROM appointment_system.email_observations o JOIN appointment_system.delivery_jobs d ON d.id=o.job_id WHERE d.destination=j.destination AND o.event_type IN ('email.bounced','email.complained','email.suppressed'))
   THEN RETURN jsonb_build_object('code','retry_unavailable');END IF;
  ELSIF j.kind NOT IN ('booking_calendar','sheet_booking','booking_cancelled') THEN RETURN jsonb_build_object('code','retry_unavailable');END IF;
  UPDATE appointment_system.delivery_jobs SET state='pending',next_attempt_at=instant,lease_token=NULL,lease_expires_at=NULL WHERE id=identity;
 ELSIF p_item LIKE 'enquiry-delivery:%' THEN
  SELECT request_id INTO enquiry FROM appointment_system.enquiry_delivery_jobs WHERE id=identity;
  PERFORM 1 FROM appointment_system.enquiries WHERE request_id=enquiry FOR SHARE;
  SELECT * INTO e FROM appointment_system.enquiry_delivery_jobs WHERE id=identity FOR UPDATE;
  IF e.kind='verification' OR e.state NOT IN ('needs_review','retry_wait','delivery_unknown','pending','processing') OR e.lease_expires_at>instant OR e.deadline_at<=instant THEN RETURN jsonb_build_object('code','retry_unavailable');END IF;
  IF e.kind IN ('acknowledgement','practice_notice','teacher_notice') AND(e.provider_id IS NOT NULL OR(e.first_attempt_at IS NOT NULL AND instant>=e.first_attempt_at+interval '23 hours')
   OR EXISTS(SELECT 1 FROM appointment_system.enquiry_email_observations WHERE job_id=e.id AND event_type IN ('email.bounced','email.complained','email.suppressed')))
  THEN RETURN jsonb_build_object('code','retry_unavailable');END IF;
  UPDATE appointment_system.enquiry_delivery_jobs SET state='pending',next_attempt_at=instant,lease_token=NULL,lease_expires_at=NULL WHERE id=identity;
 ELSE
  IF a->>'role'<>'client' THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
  SELECT booking_id INTO booking FROM appointment_system.payment_cases WHERE id=identity AND resolved_at IS NULL;
  SELECT * INTO p FROM appointment_system.payment_orders WHERE booking_id=booking FOR UPDATE;
  IF NOT FOUND OR p.lease_expires_at>instant OR (p.resolved_at IS NOT NULL AND p.resolution<>'confirmed') THEN RETURN jsonb_build_object('code','retry_unavailable');END IF;
  UPDATE appointment_system.payment_orders SET recovery_followup=true,next_check_at=instant WHERE booking_id=booking;
 END IF;
 INSERT INTO appointment_system.staff_reviews(operation_id,item_key,revision,actor,note,action) VALUES(p_operation,p_item,current_revision+1,a->>'actor',p_note,'retry');
 RETURN jsonb_build_object('code','retry_queued','revision',current_revision+1);
EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
END $function$;

-- Live body (latest copy 038:1005, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.finish_email_delivery(p_job uuid, p_lease uuid, p_provider uuid, p_error text, p_attention boolean, p_delay integer)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE j appointment_system.delivery_jobs%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_delay IS NULL OR p_delay NOT BETWEEN 15 AND 86400 OR p_attention IS NULL
   OR(p_error IS NOT NULL AND p_error !~ '^[a-z_]{1,80}$') THEN RETURN false; END IF;
 SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=p_job FOR UPDATE;
 IF NOT FOUND OR NOT appointment_system.is_email_job(j.kind,j.recipient_role) OR j.lease_token IS DISTINCT FROM p_lease
   OR p_lease IS NULL OR j.state<>'processing' OR j.lease_expires_at<=clock_timestamp() OR NOT appointment_system.transport_claim_current(to_jsonb(j)) THEN RETURN false; END IF;
 IF p_provider IS NOT NULL AND (j.first_attempt_at IS NULL OR j.message_snapshot IS NULL) THEN RETURN false; END IF;
 IF p_provider IS NOT NULL THEN PERFORM pg_advisory_xact_lock(hashtextextended('appointment-mail-provider:'||p_provider::text,0)); END IF;
 IF p_provider IS NOT NULL AND ((j.provider_id IS NOT NULL AND j.provider_id<>p_provider::text)
   OR EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE provider_id=p_provider::text AND id<>j.id AND recipient_role IN ('customer','client','resource','agency'))
   OR EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs WHERE provider_id=p_provider::text AND kind IN ('verification','acknowledgement','practice_notice','teacher_notice'))) THEN
   UPDATE appointment_system.delivery_jobs SET state='needs_review',last_error_code='email_provider_conflict',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
   RETURN false;
 END IF;
 UPDATE appointment_system.delivery_jobs SET provider_id=coalesce(p_provider::text,provider_id),
   accepted_at=CASE WHEN p_provider IS NOT NULL THEN coalesce(accepted_at,clock_timestamp()) ELSE accepted_at END,
   state=CASE WHEN p_provider IS NOT NULL OR provider_id IS NOT NULL THEN 'completed' WHEN p_attention THEN 'needs_review' ELSE 'delivery_unknown' END,
   last_error_code=p_error,next_attempt_at=clock_timestamp()+make_interval(secs=>p_delay),lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
 RETURN true;
END $function$;

-- Live body (latest copy 014:4, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.resolved_mail_job(p_account text, p_payload jsonb)
 RETURNS uuid
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT CASE WHEN p_payload->>'job_id' ~ '^[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}$'
  THEN (p_payload->>'job_id')::uuid ELSE
  (SELECT CASE WHEN count(*)=1 THEN min(id::text)::uuid END FROM (
   SELECT id FROM appointment_system.delivery_jobs WHERE provider_id=p_payload->>'email_id'
    AND mail_event_account_id=p_account AND mail_format='resend-legacy-untagged-job-v1'
    AND first_attempt_at IS NOT NULL AND appointment_system.is_email_job(kind,recipient_role)
    AND encode(sha256(convert_to(lower(trim(destination)),'UTF8')),'hex')=p_payload->>'recipient_hash'
   UNION ALL
   SELECT id FROM appointment_system.enquiry_delivery_jobs WHERE provider_id=p_payload->>'email_id'
    AND mail_event_account_id=p_account AND mail_format='resend-legacy-untagged-job-v1'
    AND first_attempt_at IS NOT NULL AND kind IN('acknowledgement','practice_notice','teacher_notice')
    AND encode(sha256(convert_to(lower(trim(destination)),'UTF8')),'hex')=p_payload->>'recipient_hash'
  ) owned WHERE p_payload->>'mail_format'='resend-legacy-untagged-job-v1'
   AND p_payload->>'binding_version'='2') END;
$function$;

-- Live body (latest copy 001:732, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.claim_recovery_turn(p_run uuid, p_lane text, p_generation uuid, p_release text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE choices text[];cursor integer;selected text;position integer;token uuid:=gen_random_uuid();
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 PERFORM 1 FROM appointment_system.control_product_state WHERE singleton AND restore_generation=p_generation FOR SHARE;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','generation_mismatch'); END IF;
 PERFORM 1 FROM appointment_system.worker_release WHERE singleton AND release_digest=p_release
  AND active_run=p_run AND active_until>clock_timestamp() FOR SHARE;
 IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM appointment_system.worker_runs WHERE id=p_run
  AND generation=p_generation AND release_digest=p_release AND expires_at>clock_timestamp())
 THEN RETURN jsonb_build_object('code','run_expired'); END IF;
 choices:=CASE p_lane WHEN 'verification_email' THEN ARRAY['booking_code','enquiry_code']
  WHEN 'payment_events' THEN ARRAY['resource','inbox'] WHEN 'payment' THEN ARRAY['order']
  WHEN 'booking_records' THEN ARRAY['calendar','client_sheet','agency_sheet']
  WHEN 'email_events' THEN ARRAY['booking','enquiry','verification']
  WHEN 'notification_email' THEN ARRAY['booking','enquiry']
  WHEN 'enquiry_records' THEN ARRAY['client_sheet','agency_sheet']
  WHEN 'maintenance' THEN ARRAY['temporary'] WHEN 'control_publication' THEN ARRAY['display']
  WHEN 'verification_sms' THEN ARRAY['code'] WHEN 'messages' THEN ARRAY['message'] END;
 IF choices IS NULL THEN RETURN jsonb_build_object('code','lane_invalid'); END IF;
 SELECT next_resource INTO cursor FROM appointment_system.worker_lane_turns WHERE lane=p_lane FOR UPDATE;
 IF EXISTS(SELECT 1 FROM appointment_system.worker_lane_evaluations WHERE run_id=p_run AND lane=p_lane)
 THEN RETURN jsonb_build_object('code','turn_repeated'); END IF;
 SELECT u.resource,u.n::integer INTO selected,position FROM unnest(choices) WITH ORDINALITY u(resource,n)
 WHERE EXISTS(SELECT 1 FROM appointment_system.recovery_due_work w WHERE w.lane=p_lane AND w.resource=u.resource AND w.due<=clock_timestamp())
 ORDER BY (u.n-1-cursor+cardinality(choices))%cardinality(choices) LIMIT 1;
 IF selected IS NULL THEN selected:=choices[cursor%cardinality(choices)+1];position:=cursor%cardinality(choices)+1; END IF;
 UPDATE appointment_system.worker_lane_turns SET next_resource=position%cardinality(choices) WHERE lane=p_lane;
 INSERT INTO appointment_system.worker_lane_evaluations(run_id,lane,lease_token,resource) VALUES(p_run,p_lane,token,selected);
 RETURN jsonb_build_object('code','ok','lease_token',token,'resource',selected);
END $function$;

-- Live body (latest copy 001:380, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.begin_recovery_run(p_run uuid, p_release text, p_scheduled bigint)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE runtime appointment_system.worker_release%ROWTYPE;product appointment_system.control_product_state%ROWTYPE;
 previous appointment_system.worker_runs%ROWTYPE;instant timestamptz:=clock_timestamp();result jsonb;items jsonb;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 IF p_run IS NULL OR p_run='00000000-0000-0000-0000-000000000000' OR p_scheduled IS NULL
  OR p_scheduled < floor(extract(epoch FROM instant-interval '24 hours')*1000)::bigint
  OR p_scheduled > floor(extract(epoch FROM instant+interval '60 seconds')*1000)::bigint
 THEN RETURN jsonb_build_object('code','run_invalid'); END IF;
 SELECT * INTO product FROM appointment_system.control_product_state WHERE singleton FOR SHARE;
 SELECT * INTO runtime FROM appointment_system.worker_release WHERE singleton FOR UPDATE;
 IF NOT FOUND OR runtime.release_digest IS DISTINCT FROM p_release THEN RETURN jsonb_build_object('code','release_mismatch'); END IF;
 SELECT * INTO previous FROM appointment_system.worker_runs WHERE id=p_run;
 IF FOUND THEN
  IF previous.release_digest<>p_release OR previous.generation<>product.restore_generation
   OR previous.scheduled_at<>to_timestamp(p_scheduled::numeric/1000) OR previous.expires_at<=instant
  THEN RETURN jsonb_build_object('code','run_conflict'); END IF;
  RETURN previous.plan;
 END IF;
 IF runtime.active_until>instant THEN RETURN jsonb_build_object('code','run_busy'); END IF;
 WITH work AS MATERIALIZED (SELECT * FROM appointment_system.recovery_due_work WHERE due IS NOT NULL)
 SELECT jsonb_object_agg(lane,jsonb_build_object('remaining_due',remaining_due,'next_due_at',next_due_at)) INTO items
 FROM (SELECT t.lane,least(10000,count(w.due) FILTER(WHERE w.due<=instant))::integer remaining_due,
  floor(extract(epoch FROM min(w.due))*1000)::bigint next_due_at
 FROM appointment_system.worker_lane_turns t LEFT JOIN work w USING(lane) GROUP BY t.lane) lane_work;
 result:=jsonb_build_object('contract',1,'application',product.project,'environment',product.environment,
  'installation_id',(SELECT installation_id FROM appointment_system.installation WHERE singleton),
  'generation',product.restore_generation,'release_digest',p_release,'run_id',p_run,
  'evaluated_at',floor(extract(epoch FROM instant)*1000)::bigint,'cursor',runtime.next_cursor,
  'lanes',items,'attention',appointment_system.recovery_attention());
 INSERT INTO appointment_system.worker_runs VALUES(p_run,product.restore_generation,p_release,
  to_timestamp(p_scheduled::numeric/1000),instant,instant+interval '90 seconds',result);
 UPDATE appointment_system.worker_release SET active_run=p_run,active_until=instant+interval '90 seconds',
  next_cursor=(next_cursor+1)%11 WHERE singleton;
 IF NOT EXISTS(SELECT 1 FROM jsonb_each(items) a WHERE (a.value->>'remaining_due')::integer>0) THEN
  UPDATE appointment_system.worker_release SET active_run=NULL,active_until=NULL WHERE singleton AND active_run=p_run;
 END IF;
 RETURN result;
END $function$;

-- Live body (latest copy 001:2270, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.entry_begin_email_send(p_job uuid, p_lease uuid, p_message jsonb, p_hash text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE j appointment_system.delivery_jobs%ROWTYPE; b appointment_system.bookings%ROWTYPE; owner_id uuid;
 policy appointment_system.email_policy%ROWTYPE; instant timestamptz:=clock_timestamp(); blocked text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT booking_id INTO owner_id FROM appointment_system.delivery_jobs WHERE id=p_job;
 SELECT * INTO b FROM appointment_system.bookings WHERE id=owner_id FOR SHARE;
 SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=p_job FOR UPDATE;
 IF NOT FOUND OR NOT appointment_system.is_email_job(j.kind,j.recipient_role) OR p_lease IS NULL
   OR j.lease_token IS DISTINCT FROM p_lease OR j.state<>'processing' OR j.lease_expires_at<=clock_timestamp() OR NOT appointment_system.transport_claim_current(to_jsonb(j)) THEN RETURN NULL; END IF;
 IF j.provider_id IS NOT NULL THEN
   UPDATE appointment_system.delivery_jobs SET state='completed',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
   RETURN NULL;
 END IF;
 IF j.kind<>'payment_review' AND (b.revision<>j.booking_revision OR
   (j.kind='booking_cancelled' AND b.state<>'cancelled') OR(j.kind<>'booking_cancelled' AND b.state<>'confirmed')) THEN
   blocked:='email_obsolete_revision';
 ELSIF j.send_deadline_at IS NULL OR j.send_deadline_at<=instant THEN blocked:='email_deadline_passed';
 ELSIF j.first_attempt_at IS NOT NULL AND instant>=j.first_attempt_at+interval '23 hours' THEN blocked:='email_retry_window_closed';
 ELSIF appointment_system.email_recipient_suppressed(j.destination) THEN blocked:='email_recipient_suppressed';
 END IF;
 IF blocked IS NOT NULL THEN
   UPDATE appointment_system.delivery_jobs SET state='needs_review',last_error_code=blocked,lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
   RETURN NULL;
 END IF;
 IF p_message IS NULL OR jsonb_typeof(p_message)<>'object' OR p_hash IS NULL OR p_hash !~ '^[a-f0-9]{64}$'
  OR p_message->'to' IS DISTINCT FROM jsonb_build_array(j.destination)
  OR (j.message_snapshot IS NOT NULL AND (j.message_snapshot IS DISTINCT FROM p_message OR j.message_hash IS DISTINCT FROM p_hash))
  OR (j.mail_format='resend-v1' AND (p_message->>'from' IS DISTINCT FROM appointment_system.installation_value('sender.formatted')
   OR (CASE WHEN j.payload->>'format'='3' AND b.service_snapshot->'settings_version'='3'::jsonb
     THEN p_message->>'reply_to' IS DISTINCT FROM j.payload->>'reply_to' OR (j.payload->>'reply_to' IS NULL AND p_message ? 'reply_to')
     ELSE p_message->>'reply_to' IS DISTINCT FROM appointment_system.installation_value('sender.reply_to') END)
   OR p_message->'tags' IS DISTINCT FROM appointment_system.mail_tags(j.id,j.template_version)))
  OR (j.mail_format<>'resend-v1' AND j.message_snapshot IS NULL) THEN RETURN NULL; END IF;
 blocked:=appointment_system.reserve_mail_budget(j.id,NULL,false);
 IF blocked IS NOT NULL THEN
  UPDATE appointment_system.delivery_jobs SET state='pending',last_error_code=blocked,next_attempt_at=instant+interval '15 minutes',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
  RETURN NULL;
 END IF;
 UPDATE appointment_system.delivery_jobs SET message_snapshot=p_message,message_hash=p_hash,
   first_attempt_at=coalesce(first_attempt_at,instant),prior_send_uncertain=send_uncertain,send_uncertain=true,ever_uncertain=true WHERE id=j.id RETURNING * INTO j;
 RETURN to_jsonb(j);
END $function$;

-- Live body (latest copy 036:821, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.entry_request_receipt_copy(p_request uuid, p_receipt text, p_operation uuid, p_revision integer, p_input jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE b appointment_system.bookings%ROWTYPE;admission appointment_system.checkout_admissions%ROWTYPE;
 j appointment_system.delivery_jobs%ROWTYPE; target text; digest text; copy_state jsonb; instant timestamptz:=clock_timestamp();
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.control_admission(NULL);
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000' OR p_revision IS NULL OR p_revision NOT BETWEEN 1 AND 2147483647
  OR NOT appointment_system.exact_keys(p_input,ARRAY['email','sending_ready']) OR jsonb_typeof(p_input->'sending_ready') IS DISTINCT FROM 'boolean'
  OR (p_input->>'email' IS NOT NULL AND (jsonb_typeof(p_input->'email') IS DISTINCT FROM 'string' OR length(p_input->>'email') NOT BETWEEN 3 AND 254
   OR p_input->>'email' !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$')) THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 SELECT * INTO b FROM appointment_system.bookings WHERE request_id=p_request FOR UPDATE;
 IF NOT FOUND OR b.receipt_revoked_at IS NOT NULL OR b.receipt_expires_at<=instant THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 SELECT * INTO admission FROM appointment_system.checkout_admissions WHERE request_id=b.request_id;
 IF admission.receipt_digest IS DISTINCT FROM p_receipt THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF b.service_snapshot->'settings_version'='3'::jsonb THEN RETURN jsonb_build_object('code','copy_unavailable'); END IF;
 digest:=appointment_system.settings_digest(jsonb_build_object('version',1,'request_id',p_request,'operation_id',p_operation,'expected_revision',p_revision,'email',p_input->'email'));
 SELECT * INTO j FROM appointment_system.delivery_jobs WHERE booking_id=b.id AND event_key='receipt:'||p_operation::text AND kind='booking_receipt' FOR UPDATE;
 IF FOUND THEN
  IF j.receipt_copy_request->>'input_fingerprint' IS DISTINCT FROM digest THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN jsonb_build_object('code','receipt_copy_accepted','replayed',true,'request_id',b.request_id,'operation_id',p_operation,
   'booking_revision',j.booking_revision,'email_copy',appointment_system.receipt_copy_state(b.id,p_operation));
 END IF;
 IF b.state<>'confirmed' THEN RETURN jsonb_build_object('code','booking_not_confirmed'); END IF;
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed'); END IF;
 IF b.email IS NOT NULL AND p_input->>'email' IS NOT NULL AND p_input->>'email' IS DISTINCT FROM b.email THEN RETURN jsonb_build_object('code','email_destination_conflict'); END IF;
 target:=coalesce(b.email,p_input->>'email');
 IF target IS NULL THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 IF p_input->'sending_ready' IS DISTINCT FROM 'true'::jsonb OR NOT EXISTS(SELECT 1 FROM appointment_system.email_policy WHERE id)
  OR NOT EXISTS(SELECT 1 FROM appointment_system.mail_connection WHERE singleton AND active_key_id=ANY(retained_keys))
  OR coalesce(appointment_system.installation_value('sender.formatted'),'')='' THEN RETURN jsonb_build_object('code','copy_unavailable'); END IF;
 IF appointment_system.email_recipient_suppressed(target) THEN RETURN jsonb_build_object('code','email_destination_unavailable'); END IF;
 UPDATE appointment_system.delivery_jobs SET state='suppressed',last_error_code=CASE WHEN booking_revision<>b.revision THEN 'email_copy_superseded' ELSE 'email_deadline_passed' END,lease_token=NULL,lease_expires_at=NULL
  WHERE booking_id=b.id AND kind='booking_receipt' AND first_attempt_at IS NULL AND provider_id IS NULL
   AND state IN ('pending','retry_wait','delivery_unknown') AND (booking_revision<>b.revision OR send_deadline_at<=instant);
 copy_state:=appointment_system.receipt_copy_state(b.id);
 IF copy_state->>'blocked_reason' IN ('delivery_pending','delivery_unknown') THEN RETURN jsonb_build_object('code','copy_pending','email_copy',copy_state); END IF;
 IF (copy_state->>'remaining_requests')::integer=0 THEN RETURN jsonb_build_object('code','copy_limit','email_copy',copy_state,'retry_after',greatest(1,ceil(extract(epoch FROM (copy_state->>'next_request_at')::timestamptz-instant))::integer)); END IF;
 IF (copy_state->>'next_request_at')::timestamptz>instant THEN RETURN jsonb_build_object('code','copy_cooldown','email_copy',copy_state,'retry_after',greatest(1,ceil(extract(epoch FROM (copy_state->>'next_request_at')::timestamptz-instant))::integer)); END IF;
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,event_key,destination,send_deadline_at,receipt_copy_request)
 VALUES(gen_random_uuid(),b.id,'booking_receipt','customer',b.revision,'receipt:'||p_operation::text,target,
  least(instant+interval '23 hours',b.receipt_expires_at),jsonb_build_object('version',1,'operation_id',p_operation,'expected_revision',p_revision,
   'input_fingerprint',digest,'accepted_at',to_char(instant AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"')));
 RETURN jsonb_build_object('code','receipt_copy_accepted','replayed',false,'request_id',b.request_id,'operation_id',p_operation,
  'booking_revision',b.revision,'email_copy',appointment_system.receipt_copy_state(b.id,p_operation));
END $function$;

-- Live body (latest copy 051:126, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.entry_claim_email_delivery()
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE j appointment_system.delivery_jobs%ROWTYPE; b appointment_system.bookings%ROWTYPE; candidate record; link text;
BEGIN
 FOR candidate IN SELECT id,booking_id FROM appointment_system.delivery_jobs
   WHERE appointment_system.is_email_job(kind,recipient_role) AND state IN ('pending','retry_wait','delivery_unknown','processing')
   AND next_attempt_at<=clock_timestamp() AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp())
   ORDER BY next_attempt_at,id LIMIT 20 LOOP
  SELECT * INTO b FROM appointment_system.bookings WHERE id=candidate.booking_id FOR SHARE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=candidate.id
    AND state IN ('pending','retry_wait','delivery_unknown','processing') AND next_attempt_at<=clock_timestamp()
    AND(lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  IF j.provider_id IS NOT NULL THEN
    UPDATE appointment_system.delivery_jobs SET state='completed',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
    CONTINUE;
  END IF;
  IF j.kind<>'payment_review' AND (j.booking_revision<>b.revision OR
    (j.kind='booking_cancelled' AND b.state<>'cancelled') OR (j.kind<>'booking_cancelled' AND b.state<>'confirmed')) THEN
    UPDATE appointment_system.delivery_jobs SET state=CASE WHEN first_attempt_at IS NULL THEN 'suppressed' ELSE 'needs_review' END,
      last_error_code='email_obsolete_revision',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
    CONTINUE;
  END IF;
  IF coalesce(j.send_deadline_at,CASE WHEN j.kind IN ('booking_ack','booking_details') THEN b.starts_at ELSE clock_timestamp()+interval '24 hours' END)<=clock_timestamp() THEN
    UPDATE appointment_system.delivery_jobs SET state=CASE WHEN first_attempt_at IS NULL THEN 'suppressed' ELSE 'needs_review' END,
     last_error_code='email_deadline_passed',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;CONTINUE;
  END IF;
  IF j.kind IN ('booking_details','booking_receipt') AND b.service_snapshot->>'meeting'='google_meet' THEN
    SELECT meet_url INTO link FROM appointment_system.meeting_events WHERE booking_id=b.id AND booking_revision=b.revision AND state='ready';
    IF link IS NULL THEN
      IF j.kind='booking_receipt' AND EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE booking_id=b.id
       AND booking_revision=b.revision AND kind='booking_calendar' AND state='needs_review') THEN
       UPDATE appointment_system.delivery_jobs SET state='needs_review',last_error_code='email_meeting_unavailable',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
      ELSE
       UPDATE appointment_system.delivery_jobs SET next_attempt_at=least(clock_timestamp()+interval '30 seconds',coalesce(send_deadline_at,b.starts_at)) WHERE id=j.id;
      END IF;
      CONTINUE;
    END IF;
  END IF;
  IF j.attempts>=20 THEN UPDATE appointment_system.delivery_jobs SET state='needs_review',last_error_code='job_attempt_limit',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;CONTINUE; END IF;
  UPDATE appointment_system.delivery_jobs SET state='processing',lease_token=gen_random_uuid(),
    lease_expires_at=clock_timestamp()+interval '90 seconds',attempts=attempts+1,
    send_deadline_at=coalesce(send_deadline_at,CASE WHEN kind IN ('booking_ack','booking_details') THEN b.starts_at
      ELSE clock_timestamp()+interval '24 hours' END),
    destination=coalesce(destination,CASE WHEN recipient_role='customer' THEN b.email WHEN recipient_role='resource' THEN appointment_system.installation_value('resource_notifications.'||b.resource_id) WHEN recipient_role='agency' THEN appointment_system.installation_value('owners.agency_email') ELSE appointment_system.installation_value('owners.client_email') END),
    payload=CASE WHEN message_snapshot IS NULL AND first_attempt_at IS NULL AND b.service_snapshot->'settings_version'='3'::jsonb
      AND kind IN ('booking_ack','booking_cancelled','payment_review') THEN appointment_system.message_email_payload(b.id,booking_revision,kind,recipient_role,payload,event_key)
      WHEN message_snapshot IS NULL AND first_attempt_at IS NULL THEN coalesce(payload,'{}'::jsonb)||jsonb_build_object('booking_id',b.id,'reference',b.request_id,'service',b.service_snapshot->>'name',
      'starts_at',b.starts_at,'ends_at',b.ends_at,'amount_paise',b.amount_paise,'currency',b.currency,'practice_timezone',b.practice_timezone,'meeting',b.service_snapshot->>'meeting',
      'meet_url',CASE WHEN kind IN ('booking_details','booking_receipt') THEN link ELSE NULL END)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('facts_version',2,'resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name','payment_method',b.payment_method,'amount_due_paise',CASE WHEN appointment_system.paid_outside(b.payment_method) AND b.state='confirmed' THEN b.amount_paise ELSE 0 END,'location',b.service_snapshot->'location','display_duration',b.service_snapshot->'display_duration')||CASE WHEN b.payment_method='direct' THEN jsonb_build_object('direct_note',b.service_snapshot->'direct_note') ELSE '{}'::jsonb END ELSE '{}'::jsonb END ELSE payload END
    WHERE id=j.id RETURNING * INTO j;
  RETURN to_jsonb(j);
 END LOOP;
 RETURN NULL;
END $function$;

-- Live body (latest copy 001:2434, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.entry_claim_enquiry_delivery(p_lane text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE candidate record;e appointment_system.enquiries%ROWTYPE;j appointment_system.enquiry_delivery_jobs%ROWTYPE;
BEGIN
 IF p_lane IS NULL OR p_lane NOT IN ('email','google','verification','notification','client_sheet','agency_sheet') THEN RETURN NULL; END IF;
 FOR candidate IN SELECT id,request_id FROM appointment_system.enquiry_delivery_jobs
  WHERE ((p_lane='google' AND kind IN ('client_sheet','agency_sheet')) OR (p_lane='email' AND kind NOT IN ('client_sheet','agency_sheet')) OR (p_lane='verification' AND kind='verification') OR (p_lane='notification' AND kind NOT IN ('client_sheet','agency_sheet','verification')) OR kind=p_lane)
   AND state IN ('pending','retry_wait','delivery_unknown','processing') AND next_attempt_at<=clock_timestamp()
   AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) ORDER BY (kind='verification') DESC,next_attempt_at,id LIMIT 20 LOOP
  SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=candidate.request_id FOR SHARE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  SELECT * INTO j FROM appointment_system.enquiry_delivery_jobs WHERE id=candidate.id
    AND state IN ('pending','retry_wait','delivery_unknown','processing') AND next_attempt_at<=clock_timestamp()
    AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  IF NOT appointment_system.contact_job_eligible(e,j) OR (j.deadline_at<=clock_timestamp() AND (j.kind NOT IN('acknowledgement','practice_notice','teacher_notice') OR j.send_uncertain OR coalesce(j.last_error_code,'') NOT IN('daily_quota_exceeded','monthly_quota_exceeded','provider_rate_limited'))) THEN
   UPDATE appointment_system.enquiry_delivery_jobs SET state=CASE WHEN kind='verification' THEN 'suppressed' ELSE 'needs_review' END,
    last_error_code='contact_deadline_or_state',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
   CONTINUE;
  END IF;
  IF j.provider_id IS NOT NULL THEN
   UPDATE appointment_system.enquiry_delivery_jobs SET state=CASE WHEN kind IN ('client_sheet','agency_sheet') THEN 'completed' ELSE 'completed' END,
    lease_token=NULL,lease_expires_at=NULL WHERE id=j.id; CONTINUE;
  END IF;
  IF j.attempts>=20 THEN UPDATE appointment_system.enquiry_delivery_jobs SET state='needs_review',last_error_code='job_attempt_limit',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;CONTINUE; END IF;
  UPDATE appointment_system.enquiry_delivery_jobs SET state='processing',lease_token=gen_random_uuid(),
   lease_expires_at=clock_timestamp()+interval '90 seconds',attempts=attempts+1,
   destination=coalesce(destination,CASE WHEN kind='practice_notice' THEN appointment_system.installation_value('owners.client_email')
    WHEN kind NOT IN ('client_sheet','agency_sheet') THEN e.payload->>'email' ELSE NULL END) WHERE id=j.id RETURNING * INTO j;
  RETURN to_jsonb(j)||jsonb_build_object('payload',CASE WHEN e.payload->>'format'='3' AND j.kind IN ('acknowledgement','teacher_notice')
    THEN appointment_system.message_interest_email_payload(e.request_id,j.kind) ELSE e.payload END,'verified_at',e.verified_at,
    'render_version',CASE WHEN j.first_attempt_at IS NULL AND j.message_ciphertext IS NULL THEN CASE WHEN coalesce((appointment_system.control_snapshot()->>'enabled')::boolean,false) THEN 2 ELSE 3 END ELSE j.template_version END,
    'observed_product_revision',(appointment_system.control_snapshot()->>'revision')::bigint,
    'observed_product_generation',appointment_system.control_snapshot()->>'generation',
    'code_format',e.code_format,'code_ciphertext',CASE WHEN j.kind='verification' THEN e.code_ciphertext END,'code_expires_at',e.code_expires_at);
 END LOOP;
 RETURN NULL;
END $function$;

-- Live body (latest copy 042:176, the live definition as 001-052 leave it, including the 030 barrier), changed only as stated above.
CREATE OR REPLACE FUNCTION appointment_system.public_read_body(p_spec jsonb, p_switch boolean, p_profiles jsonb, p_email boolean)
 RETURNS jsonb
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 WITH listed AS (
  SELECT item AS provider,n,p_profiles->(item->>'id') AS profile
  FROM jsonb_array_elements(p_spec->'providers') WITH ORDINALITY a(item,n)
  WHERE item->>'status'='active' AND item->'shown'='true'::jsonb),
 offered AS (
  SELECT item AS offer,n,(SELECT coalesce(jsonb_agg(teacher->'provider_id' ORDER BY m),'[]'::jsonb)
    FROM jsonb_array_elements(item->'teachers') WITH ORDINALITY b(teacher,m)
    WHERE appointment_system.public_read_teacher_listed(p_spec,item,teacher)) AS teachers
  FROM jsonb_array_elements(p_spec->'offers') WITH ORDINALITY a(item,n)
  WHERE p_spec#>'{site,offers}'='true'::jsonb AND item->'enabled'='true'::jsonb)
 SELECT jsonb_build_object('contract',1,
  'site',jsonb_build_object('booking',p_switch,'online_payment',p_spec#>'{site,online_payment}','offers',p_spec#>'{site,offers}',
   'enquiry',p_spec#>'{site,enquiry}','booking_for_someone_else',p_spec#>'{site,booking_for_someone_else}',
   'birth_details',p_spec#>'{site,birth_details}','languages',p_spec->'languages','provider_word',p_spec->'provider_word',
   'offer_word',p_spec->'offer_word','timezone',p_spec->'timezone','horizon_days',p_spec->'horizon_days',
   'notice_minutes',p_spec->'notice_minutes','meeting',p_spec->'meeting','location',p_spec->'location',
   'display_duration',p_spec->'display_duration',
   'phone_code',coalesce(p_spec#>'{booking_verification,sms}'='true'::jsonb,false),
   'channels',jsonb_build_object('booking_confirmation',appointment_system.public_read_channels(p_spec,'booking_confirmation',p_email),
    'booking_changed',appointment_system.public_read_channels(p_spec,'booking_changed',p_email),
    'enquiry_received',appointment_system.public_read_channels(p_spec,'enquiry_received',p_email))),
  'providers',coalesce((SELECT jsonb_agg(appointment_system.public_read_provider(p_spec,p_switch,listed.provider,listed.profile,
    (SELECT coalesce(jsonb_agg(offered.offer->'id' ORDER BY offered.n),'[]'::jsonb) FROM offered
     WHERE offered.teachers @> jsonb_build_array(listed.provider->'id'))) ORDER BY listed.n) FROM listed),'[]'::jsonb),
  'offers',coalesce((SELECT jsonb_agg(jsonb_build_object('id',offer->'id','names',offer->'names','teachers',teachers) ORDER BY n)
    FROM offered WHERE teachers<>'[]'::jsonb),'[]'::jsonb))
$function$;

-- =====================================================================================================
-- H. Grants. Every new function is the owner's only, except the worker's four (claim, finish, the current pack, a
-- recorded pack revision), the report (web and worker: the webhook runs in the web app), the worker's 8-argument
-- Meet finish and the web's 8-argument interest entry (045's 7-argument one keeps its grant). The
-- re-made functions keep theirs (CREATE OR REPLACE). The read login gains nothing; no table is granted beyond the
-- backup login's SELECT (A5).
-- =====================================================================================================
DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('protect_message_job','message_pack_now','message_pack_current','configure_message_pack','configure_message_connection',
  'message_state','message_template_keys','message_registered','message_her_phone','message_her_email','message_digest',
  'message_her_contact','message_booking_facts','message_previous','message_booking_snapshot','message_interest_snapshot',
  'message_day_count','queue_message_row','queue_team_notice','queue_format3_booking','queue_format3_interest',
  'queue_format3_messages','release_format3_messages','queue_phone_code_sms','format3_messages_booking',
  'format3_messages_payment_review','format3_messages_meeting','format3_messages_payment_account','hold_format3_confirmation',
  'message_email_payload','message_channel_ready','queue_meet_waiting_notices','entry_claim_message_job',
  'entry_finish_message_job','entry_note_message_delivery','api_claim_message_job','api_finish_message_job',
  'api_note_message_delivery','message_meeting_made','message_review','message_pack_at','message_interest_facts','message_interest_email_payload',
  'entry_start_interest_v3','api_start_interest') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
REVOKE ALL ON FUNCTION appointment_system.entry_finish_google_delivery(uuid,uuid,text,text,text,text,integer,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.finish_google_delivery(uuid,uuid,text,text,text,text,integer,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.api_claim_message_job(text) TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_finish_message_job(uuid,uuid,text,text,text,boolean) TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.message_pack_current() TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.message_pack_at(integer) TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_start_interest(uuid,text,text,jsonb,text,text,text) TO appointment_system_web_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_start_interest(uuid,text,text,jsonb,text,text,text,text) TO appointment_system_web_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_note_message_delivery(text,text,text,timestamptz) TO appointment_system_web_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_note_message_delivery(text,text,text,timestamptz) TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.finish_google_delivery(uuid,uuid,text,text,text,text,integer,text) TO appointment_system_worker_access;

-- The read now carries `site.phone_code` (G6, public_read_body) and may list WhatsApp and SMS: refreshed last (S16).
SELECT appointment_system.refresh_public_read();
RESET ROLE;
