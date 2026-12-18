-- Chunk 04, lane K (plan chunk-04 section 7 B3 and section 8 B4's removal part; build map 11 section 6, section 8 row 079; RD-92): "My booking" by a
-- one-time code and by a private link, and the booker's details in the consultation record's removal.
--
--   1. The lookup by one-time code: POST /api/booking/lookup/start, /resend, /check and /list (booking_lookup.py). The
--      challenges, grants and actions are the phone code's own rows (054) with the purpose `booking_lookup` (076), so
--      they keep its rules (30 seconds between sends, three sends, five tries, ten minutes per code; per number five
--      codes an hour and ten a day; a daily limit for the website), its lock order and its removal (the message
--      traces, 366 days). The lookup's counts are its own (booking_lookup_refusal: its own per-number sends, wrong tries
--      and daily budget, the same number as `messages.code_daily_limit` counted over lookups only), so a lookup never
--      uses up a booking's code, nor the reverse (security review 04 M1). The code goes by SMS when SMS can send the
--      `lookupCode` message (sms_code_ready, 076), else by email when the mail connection exists and the pack has the
--      email words, to the address on the number's most recent confirmed booking (never a hold, a lapsed hold or one
--      awaiting review); never both; neither: `lookup_unavailable`. The channel is decided from configuration alone,
--      before the number is looked at. By email the address is pinned on the challenge at the start and at each resend
--      (`destination_digest`, item 8) and the code is sent only while it is still the number's address; an email
--      grant's list shows only the bookings that carry both the number and that address, an SMS grant's (the number
--      proven) all of the number's (security review 04 H1). The start answer is the same whether or not the number has
--      bookings, every start or resend counts as a send for the limits either way, and every one queues its message,
--      which the claim closes unsent for a number with no bookings (or, by email, no address), so no answer, limit or
--      work done in the request tells them apart (security review 04 L1). A grant lives 30 minutes, never past its
--      context, and is not used up by the list. The list never shows the note, the preparation, the age, the booker or
--      the phone (the receipt facts only).
--   2. The private link: POST /api/booking/link (booking_link.py). The token is an HMAC over the booking's id and its
--      `link_epoch` (076; raised by a contact correction, 078); Python checks it before using anything this answers.
--      An erased booking answers `link_unavailable`, as does an unknown one.
--   3. booking_details (/api/booking/details) refuses the name-and-phone lookup while the settings say `lookup: code`.
--   4. The direct-booking phone code keeps to its own purpose: its start, resend and check read and end only
--      `direct_booking` challenges and grants, so a lookup in the same context never ends a booking's code, nor the
--      reverse; its start accepts Hinglish (`hi-Latn`, RD-95).
--   5. queue_phone_code_sms queues the lookup code (`lookupCode`, by SMS or email) beside the booking code, in Hinglish
--      too; entry_claim_message_job gives a lookup code by email its address while it is still the pinned one, and
--      sends a lookup code for a number with no bookings nowhere (request K-1, build map section 13; security review 04 H1, L1);
--      a reminder claimed at or after the start is closed, never sent (request M-1).
--   6. B4's removal: 366 days after the consultation (consultation-record-v1) the booker's name, the relation and the
--      age are blanked with the booking's other personal details; `guardian_at` stays as the agreement's proof.
--   7. phone_code_refusal counts the booking code's own sends and wrong tries only (security review 04 M1).
--   8. Two columns: `phone_code_challenges.destination_digest`, the pinned address of an email lookup code, NULL on every
--      SMS challenge (security review 04 H1); `phone_code_actions.purpose`, which counts a request joins (M1). The rest of
--      the schema is 076's.
--
-- Every re-made function comes from its running definition (pg_get_functiondef on abs-plug-p3-pg16 migrated 001-075 and
-- 082 with lanes S's 076 and R's 077 applied; P's 078 re-makes none of them), with only the change named above it. The
-- five removal policies keep their ids and ages. Grants (RD-65): the six new web functions to the web login's group
-- only; every other new or re-made function is closed to PUBLIC and granted to nobody (CREATE OR REPLACE keeps the
-- grants a re-made function had).
SET LOCAL ROLE appointment_system_owner;

-- 0. The email route's pinned address (item 8): the digest (booking_lookup_pin) of the address a lookup code was queued
-- to, written by the start and by each resend; the claim sends only while the number's address is still that one, and
-- the grant's list shows only the bookings carrying the number and that address. And each code request's purpose
-- (security review 04 M1): the booking code and the lookup count their sends and wrong tries apart; every earlier row
-- and every booking code's row is `direct_booking` (054's functions name none). Both are metadata only (no rewrite).
ALTER TABLE appointment_system.phone_code_challenges
 ADD COLUMN destination_digest text CONSTRAINT phone_code_challenges_destination_digest_check CHECK (destination_digest ~ '^[a-f0-9]{64}$'),
 ADD CONSTRAINT phone_code_challenges_destination CHECK (destination_digest IS NULL OR channel='email');
ALTER TABLE appointment_system.phone_code_actions
 ADD COLUMN purpose text NOT NULL DEFAULT 'direct_booking'
  CONSTRAINT phone_code_actions_purpose_check CHECK (purpose IN ('direct_booking','booking_lookup'));

-- 1. New helpers (owner-only; called only inside the functions below).

-- The address on the number's most recent confirmed booking that has one (the lookup code's email route proves it).
-- Security review 04 H1: never a hold, a lapsed hold or a booking awaiting review, which anyone can leave with any number;
-- a cancelled booking counts, because every cancellation starts from `confirmed`.
CREATE FUNCTION appointment_system.booking_lookup_email(p_phone text)
 RETURNS text
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT b.email FROM appointment_system.bookings b
 WHERE p_phone ~ '^\+[1-9][0-9]{6,14}$' AND b.phone=p_phone AND b.email IS NOT NULL AND b.personal_erased_at IS NULL
  AND b.state IN ('confirmed','cancelled')
 ORDER BY b.created_at DESC,b.id DESC LIMIT 1
$function$;

-- The lookup code's channel for this document and language, from configuration alone: `sms` when SMS can send the
-- `lookupCode` message in every language; else `email` when the mail connection exists and the pack has the kind's email
-- words for this language; else NULL (`lookup_unavailable`). Never reads a number or a booking.
CREATE FUNCTION appointment_system.booking_lookup_channel(p_spec jsonb, p_language text)
 RETURNS text
 LANGUAGE plpgsql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE pack appointment_system.message_packs%ROWTYPE; kind_entry jsonb;
BEGIN
 IF appointment_system.sms_code_ready(p_spec,'lookupCode') THEN RETURN 'sms'; END IF;
 IF p_language IS NULL OR NOT EXISTS(SELECT 1 FROM appointment_system.mail_connection) THEN RETURN NULL; END IF;
 SELECT * INTO pack FROM appointment_system.message_pack_now();
 IF pack.revision IS NULL THEN RETURN NULL; END IF;
 SELECT k INTO kind_entry FROM jsonb_array_elements(CASE WHEN jsonb_typeof(pack.pack->'kinds')='array' THEN pack.pack->'kinds'
  ELSE '[]'::jsonb END) k WHERE k->>'id'='lookupCode';
 IF kind_entry IS NULL OR jsonb_typeof(kind_entry->'channels') IS DISTINCT FROM 'array' OR NOT kind_entry->'channels' ? 'email'
  OR appointment_system.message_template_keys(pack.pack,'lookupCode','email',p_language,
   appointment_system.message_state(kind_entry->'states','{}'::jsonb)) IS NULL THEN RETURN NULL; END IF;
 RETURN 'email';
END $function$;

-- The digest that pins an address (security review 04 H1): the challenge's and each booking's, compared without case or
-- surrounding spaces. NULL for no address.
CREATE FUNCTION appointment_system.booking_lookup_pin(p_address text)
 RETURNS text
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT appointment_system.message_digest(lower(btrim(p_address)))
$function$;

-- The lookup's own limits (security review 04 M1): E5's rules counted over `booking_lookup` rows only, under the
-- number's `phone-code:` lock (taken by the caller): at most 5 wrong tries in 10 minutes from one context for this number;
-- at most 5 codes an hour and 10 a day for the number; and for the website at most messages.code_daily_limit lookup codes
-- a day, a budget of its own beside the booking code's, counted under its own lock taken here. Every number counts the
-- same (a start or resend for a number with no bookings is a send here too). NULL when a code may be sent.
CREATE FUNCTION appointment_system.booking_lookup_refusal(p_context uuid, p_phone_digest text, p_spec jsonb, p_instant timestamp with time zone, p_sending boolean)
 RETURNS text
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE site_limit integer;
BEGIN
 IF (SELECT count(*) FROM appointment_system.phone_code_actions WHERE wrong AND purpose='booking_lookup' AND context_id=p_context
     AND phone_digest=p_phone_digest AND created_at>p_instant-interval '10 minutes')>=5 THEN RETURN 'code_tries_used'; END IF;
 IF NOT p_sending THEN RETURN NULL; END IF;
 IF (SELECT count(*) FROM appointment_system.phone_code_actions WHERE sent AND purpose='booking_lookup' AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '1 hour')>=5
  OR (SELECT count(*) FROM appointment_system.phone_code_actions WHERE sent AND purpose='booking_lookup' AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '1 day')>=10
 THEN RETURN 'code_limit_reached'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('booking-lookup-site',0));
 site_limit:=CASE WHEN appointment_system.bounded_integer(p_spec#>'{messages,code_daily_limit}',1,5000)
  THEN (p_spec#>>'{messages,code_daily_limit}')::integer ELSE 0 END;
 IF (SELECT count(*) FROM appointment_system.phone_code_actions WHERE sent AND purpose='booking_lookup'
     AND created_at>p_instant-interval '1 day')>=site_limit
 THEN RETURN 'code_limit_reached'; END IF;
 RETURN NULL;
END $function$;

-- 2. queue_phone_code_sms, last made in 053: the lookup code. A `booking_lookup` challenge queues the kind `lookupCode` on
-- its own channel (SMS, or email to the address on the number's most recent booking, booking_lookup_email); a
-- `direct_booking` challenge queues `code` by SMS as before. Hinglish (`hi-Latn`) joins the languages. The SMS tests, the
-- pack, the row's shape and the replay of a queued generation are unchanged; an email needs the mail connection and the
-- kind's email words (emails are not registered), and its destination digest is the address's; an email lookup code is
-- queued even when the number has no address (security review 04 L1: the same work for every number; its digest is then
-- NULL and the claim sends it nowhere).
CREATE OR REPLACE FUNCTION appointment_system.queue_phone_code_sms(p_challenge uuid, p_values_ciphertext text)
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE challenge record; pack appointment_system.message_packs%ROWTYPE; kind_entry jsonb; keys text[]; job uuid; label text;
 code_kind text; destination text;
BEGIN
 IF p_challenge IS NULL OR p_values_ciphertext IS NULL OR length(p_values_ciphertext) NOT BETWEEN 100 AND 8192 THEN RETURN NULL; END IF;
 SELECT c.id,c.phone,c.language,c.expires_at,c.verified_at,c.generation,c.purpose,c.channel INTO challenge
 FROM appointment_system.phone_code_challenges c WHERE c.id=p_challenge;
 IF NOT FOUND OR challenge.verified_at IS NOT NULL OR challenge.expires_at<=clock_timestamp()
  OR coalesce(challenge.phone,'') !~ '^\+[1-9][0-9]{6,14}$' OR challenge.language NOT IN ('en','hi','hi-Latn')
  OR challenge.generation IS NULL OR challenge.generation NOT BETWEEN 1 AND 3 THEN RETURN NULL; END IF;
 code_kind:=CASE WHEN challenge.purpose='booking_lookup' THEN 'lookupCode' ELSE 'code' END;
 IF challenge.channel='email' THEN
  destination:=appointment_system.booking_lookup_email(challenge.phone);
  IF NOT EXISTS(SELECT 1 FROM appointment_system.mail_connection) THEN RETURN NULL; END IF;
 ELSE
  destination:=challenge.phone;
  IF NOT EXISTS(SELECT 1 FROM appointment_system.message_connections WHERE channel='sms' AND state='ready') THEN RETURN NULL; END IF;
 END IF;
 SELECT * INTO pack FROM appointment_system.message_pack_now();
 IF pack.revision IS NULL THEN RETURN NULL; END IF;
 SELECT k INTO kind_entry FROM jsonb_array_elements(pack.pack->'kinds') k WHERE k->>'id'=code_kind;
 IF kind_entry IS NULL OR NOT kind_entry->'channels' ? challenge.channel THEN RETURN NULL; END IF;
 keys:=appointment_system.message_template_keys(pack.pack,code_kind,challenge.channel,challenge.language,
  appointment_system.message_state(kind_entry->'states','{}'::jsonb));
 IF keys IS NULL OR (challenge.channel='sms' AND NOT appointment_system.message_registered(pack.pack,keys,'sms')) THEN RETURN NULL; END IF;
 label:='challenge:'||p_challenge||':'||challenge.generation;
 INSERT INTO appointment_system.message_jobs(subject,revision,event_key,kind,recipient,channel,lane,language,message_state,template_keys,
  pack_revision,snapshot,values_ciphertext,destination_digest,state,next_attempt_at)
 VALUES('code',1,label,code_kind,'visitor',challenge.channel,'verification_sms',challenge.language,
  appointment_system.message_state(kind_entry->'states','{}'::jsonb),keys,pack.revision,
  jsonb_build_object('format',3,'challenge_id',p_challenge,'language',challenge.language),p_values_ciphertext,
  appointment_system.message_digest(destination),'pending',clock_timestamp())
 ON CONFLICT ON CONSTRAINT message_jobs_one DO NOTHING
 RETURNING id INTO job;
 IF job IS NULL THEN
  SELECT id INTO job FROM appointment_system.message_jobs WHERE subject='code' AND event_key=label AND kind=code_kind AND channel=challenge.channel;
 END IF;
 RETURN job;
END $function$;

-- 3. The direct-booking phone code keeps to its own purpose (054): its start accepts `hi-Latn`, and start, resend and check
-- read and end only `direct_booking` challenges and grants (the live challenge answered again, the earlier ones ended,
-- the unused grants revoked, "a newer challenge" and the challenge checked). Nothing else changes.

-- phone_code_refusal, last made in 054 (security review 04 M1): the booking code's wrong tries, per-number sends and the
-- website's daily code limit count `direct_booking` rows only, so lookups (booking_lookup_refusal) never refuse a
-- booking's code. Nothing else changes.
CREATE OR REPLACE FUNCTION appointment_system.phone_code_refusal(p_context uuid, p_phone_digest text, p_spec jsonb, p_instant timestamp with time zone, p_sending boolean)
 RETURNS text
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE site_limit integer;
BEGIN
 IF (SELECT count(*) FROM appointment_system.phone_code_actions WHERE wrong AND purpose='direct_booking' AND context_id=p_context AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '10 minutes')>=5 THEN RETURN 'code_tries_used'; END IF;
 IF NOT p_sending THEN RETURN NULL; END IF;
 IF (SELECT count(*) FROM appointment_system.phone_code_actions WHERE sent AND purpose='direct_booking' AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '1 hour')>=5
  OR (SELECT count(*) FROM appointment_system.phone_code_actions WHERE sent AND purpose='direct_booking' AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '1 day')>=10 THEN RETURN 'code_limit_reached'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code-site',0));
 site_limit:=CASE WHEN appointment_system.bounded_integer(p_spec#>'{messages,code_daily_limit}',1,5000)
  THEN (p_spec#>>'{messages,code_daily_limit}')::integer ELSE 0 END;
 IF (SELECT count(*) FROM appointment_system.phone_code_actions WHERE sent AND purpose='direct_booking' AND created_at>p_instant-interval '1 day')>=site_limit
 THEN RETURN 'code_limit_reached'; END IF;
 RETURN NULL;
END $function$;

-- api_phone_code_start, last made in 054.
CREATE OR REPLACE FUNCTION appointment_system.api_phone_code_start(p_operation uuid, p_context uuid, p_phone text, p_language text, p_turnstile text, p_code_digest text, p_digest_key_id text, p_values_ciphertext text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE locked jsonb; spec jsonb; c appointment_system.phone_code_challenges%ROWTYPE; a appointment_system.phone_code_actions%ROWTYPE;
 fingerprint text; instant timestamptz:=clock_timestamp(); number_digest text; job uuid; result jsonb; refusal text;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 locked:=appointment_system.lock_phone_code_context(p_context);
 IF locked->>'code'<>'ok' THEN RETURN locked; END IF;
 spec:=locked->'spec';
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000' OR p_phone IS NULL OR p_phone !~ '^\+[1-9][0-9]{6,14}$'
  OR p_language IS NULL OR p_language NOT IN ('en','hi','hi-Latn')
  OR p_code_digest IS NULL OR p_code_digest !~ '^[a-f0-9]{64}$' OR p_digest_key_id IS NULL OR p_digest_key_id !~ '^[a-z0-9][a-z0-9_-]{0,31}$'
  OR p_values_ciphertext IS NULL OR length(p_values_ciphertext) NOT BETWEEN 100 AND 8192
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb OR spec#>'{booking_verification,sms}' IS DISTINCT FROM 'true'::jsonb THEN
  RETURN jsonb_build_object('code','code_unavailable'); END IF;
 IF NOT coalesce(spec->'languages' ? p_language,false) THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','start','context',p_context,'phone',p_phone,'language',p_language));
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code-operation:'||p_operation::text,0));
 SELECT * INTO a FROM appointment_system.phone_code_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF a.context_id<>p_context OR a.action<>'start' OR a.input_digest<>fingerprint THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN a.result;
 END IF;
 IF p_turnstile IS DISTINCT FROM 'verified' THEN RETURN jsonb_build_object('code','turnstile_required'); END IF;
 number_digest:=appointment_system.phone_code_digest(p_phone);
 SELECT * INTO c FROM appointment_system.phone_code_challenges WHERE context_id=p_context AND purpose='direct_booking' ORDER BY created_at DESC LIMIT 1 FOR UPDATE;
 IF FOUND AND c.phone=p_phone AND c.verified_at IS NULL AND c.expires_at>instant AND c.attempts<5 THEN
  result:=appointment_system.phone_code_waiting(c,NULL);
  INSERT INTO appointment_system.phone_code_actions(operation_id,context_id,challenge_id,action,input_digest,phone_digest,result)
  VALUES(p_operation,p_context,c.id,'start',fingerprint,number_digest,result);
  RETURN result;
 END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code:'||p_phone,0));
 refusal:=appointment_system.phone_code_refusal(p_context,number_digest,spec,instant,true);
 IF refusal IS NOT NULL THEN RETURN jsonb_build_object('code',refusal); END IF;
 BEGIN
  -- One live proof per context: earlier challenges end and unused grants are revoked.
  UPDATE appointment_system.phone_code_challenges SET expires_at=least(expires_at,instant) WHERE context_id=p_context AND verified_at IS NULL
   AND purpose='direct_booking';
  UPDATE appointment_system.phone_code_grants SET revoked_at=instant WHERE context_id=p_context AND consumed_request IS NULL AND revoked_at IS NULL
   AND purpose='direct_booking';
  INSERT INTO appointment_system.phone_code_challenges(id,context_id,phone,phone_digest,purpose,language,code_digest,digest_key_id,expires_at,last_code_at,turnstile_at)
  VALUES(p_operation,p_context,p_phone,number_digest,'direct_booking',p_language,p_code_digest,p_digest_key_id,instant+interval '10 minutes',instant,instant)
  RETURNING * INTO c;
  job:=appointment_system.queue_phone_code_sms(c.id,p_values_ciphertext);
  -- SMS not connected, no pack, the code message not registered or no mode: nothing is kept (plan section 4.13).
  IF job IS NULL THEN RAISE EXCEPTION USING ERRCODE='PPC01',MESSAGE='phone code unavailable'; END IF;
  result:=appointment_system.phone_code_waiting(c,job);
  INSERT INTO appointment_system.phone_code_actions(operation_id,context_id,challenge_id,action,input_digest,phone_digest,sent,result)
  VALUES(p_operation,p_context,c.id,'start',fingerprint,number_digest,true,result);
 EXCEPTION WHEN SQLSTATE 'PPC01' THEN RETURN jsonb_build_object('code','code_unavailable');
  -- An operation id already used as another challenge's id (a visitor's own ids are not trusted).
  WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
 END;
 RETURN result;
END $function$;

-- api_phone_code_resend, last made in 054.
CREATE OR REPLACE FUNCTION appointment_system.api_phone_code_resend(p_operation uuid, p_context uuid, p_challenge uuid, p_code_digest text, p_digest_key_id text, p_values_ciphertext text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE locked jsonb; spec jsonb; c appointment_system.phone_code_challenges%ROWTYPE; a appointment_system.phone_code_actions%ROWTYPE;
 fingerprint text; instant timestamptz:=clock_timestamp(); job uuid; result jsonb; refusal text;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 locked:=appointment_system.lock_phone_code_context(p_context);
 IF locked->>'code'<>'ok' THEN RETURN locked; END IF;
 spec:=locked->'spec';
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000' OR p_challenge IS NULL
  OR p_code_digest IS NULL OR p_code_digest !~ '^[a-f0-9]{64}$' OR p_digest_key_id IS NULL OR p_digest_key_id !~ '^[a-z0-9][a-z0-9_-]{0,31}$'
  OR p_values_ciphertext IS NULL OR length(p_values_ciphertext) NOT BETWEEN 100 AND 8192
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb OR spec#>'{booking_verification,sms}' IS DISTINCT FROM 'true'::jsonb THEN
  RETURN jsonb_build_object('code','code_unavailable'); END IF;
 fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','resend','context',p_context,'challenge',p_challenge));
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code-operation:'||p_operation::text,0));
 SELECT * INTO a FROM appointment_system.phone_code_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF a.context_id<>p_context OR a.action<>'resend' OR a.input_digest<>fingerprint THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN a.result;
 END IF;
 SELECT * INTO c FROM appointment_system.phone_code_challenges WHERE id=p_challenge AND context_id=p_context AND purpose='direct_booking' FOR UPDATE;
 IF NOT FOUND OR c.verified_at IS NOT NULL OR EXISTS(SELECT 1 FROM appointment_system.phone_code_challenges n
   WHERE n.context_id=p_context AND n.purpose='direct_booking' AND n.created_at>c.created_at) THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 IF c.attempts>=5 THEN RETURN jsonb_build_object('code','code_tries_used'); END IF;
 IF c.generation>=3 THEN RETURN jsonb_build_object('code','code_sends_used'); END IF;
 IF c.last_code_at>instant-interval '30 seconds' THEN
  RETURN jsonb_build_object('code','code_wait','retry_after',greatest(1,ceil(extract(epoch FROM c.last_code_at+interval '30 seconds'-instant))::integer));
 END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code:'||c.phone,0));
 refusal:=appointment_system.phone_code_refusal(p_context,c.phone_digest,spec,instant,true);
 IF refusal IS NOT NULL THEN RETURN jsonb_build_object('code',refusal); END IF;
 BEGIN
  UPDATE appointment_system.phone_code_challenges SET generation=generation+1,code_digest=p_code_digest,digest_key_id=p_digest_key_id,
   expires_at=instant+interval '10 minutes',last_code_at=instant WHERE id=c.id RETURNING * INTO c;
  job:=appointment_system.queue_phone_code_sms(c.id,p_values_ciphertext);
  IF job IS NULL THEN RAISE EXCEPTION USING ERRCODE='PPC01',MESSAGE='phone code unavailable'; END IF;
  result:=appointment_system.phone_code_waiting(c,job);
  INSERT INTO appointment_system.phone_code_actions(operation_id,context_id,challenge_id,action,input_digest,phone_digest,sent,result)
  VALUES(p_operation,p_context,c.id,'resend',fingerprint,c.phone_digest,true,result);
 EXCEPTION WHEN SQLSTATE 'PPC01' THEN RETURN jsonb_build_object('code','code_unavailable');
 END;
 RETURN result;
END $function$;

-- api_phone_code_check, last made in 054.
CREATE OR REPLACE FUNCTION appointment_system.api_phone_code_check(p_operation uuid, p_context uuid, p_challenge uuid, p_code_digest text, p_grant_digest text, p_grant_sealed text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE locked jsonb; spec jsonb; c appointment_system.phone_code_challenges%ROWTYPE; a appointment_system.phone_code_actions%ROWTYPE;
 fingerprint text; instant timestamptz:=clock_timestamp(); refusal text; expiry timestamptz; result jsonb;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 locked:=appointment_system.lock_phone_code_context(p_context);
 IF locked->>'code'<>'ok' THEN RETURN locked; END IF;
 spec:=locked->'spec';
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000' OR p_challenge IS NULL
  OR p_code_digest IS NULL OR p_code_digest !~ '^[a-f0-9]{64}$' OR p_grant_digest IS NULL OR p_grant_digest !~ '^[a-f0-9]{64}$'
  OR p_grant_sealed IS NULL OR length(p_grant_sealed) NOT BETWEEN 100 AND 8192 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 -- The grant is new on every request, so it stays out of the fingerprint: a retry differs only by it.
 fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','check','context',p_context,'challenge',p_challenge,'code_digest',p_code_digest));
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code-operation:'||p_operation::text,0));
 SELECT * INTO a FROM appointment_system.phone_code_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF a.context_id<>p_context OR a.action<>'check' OR a.input_digest<>fingerprint THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN a.result;
 END IF;
 SELECT * INTO c FROM appointment_system.phone_code_challenges WHERE id=p_challenge AND context_id=p_context AND purpose='direct_booking' FOR UPDATE;
 IF NOT FOUND OR c.verified_at IS NOT NULL OR EXISTS(SELECT 1 FROM appointment_system.phone_code_challenges n
   WHERE n.context_id=p_context AND n.purpose='direct_booking' AND n.created_at>c.created_at) THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code:'||c.phone,0));
 IF c.attempts>=5 THEN RETURN jsonb_build_object('code','code_tries_used'); END IF;
 refusal:=appointment_system.phone_code_refusal(p_context,c.phone_digest,spec,instant,false);
 IF refusal IS NOT NULL THEN RETURN jsonb_build_object('code',refusal); END IF;
 IF c.expires_at<=instant THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 IF c.code_digest IS DISTINCT FROM p_code_digest THEN
  UPDATE appointment_system.phone_code_challenges SET attempts=attempts+1 WHERE id=c.id RETURNING * INTO c;
  result:=jsonb_build_object('code','code_wrong','tries_left',5-c.attempts);
  INSERT INTO appointment_system.phone_code_actions(operation_id,context_id,challenge_id,action,input_digest,phone_digest,wrong,result)
  VALUES(p_operation,p_context,c.id,'check',fingerprint,c.phone_digest,true,result);
  RETURN result;
 END IF;
 expiry:=least((locked->>'expires_at')::timestamptz,instant+interval '30 minutes');
 BEGIN
  INSERT INTO appointment_system.phone_code_grants(digest,context_id,challenge_id,phone,purpose,expires_at)
  VALUES(p_grant_digest,p_context,c.id,c.phone,'direct_booking',expiry);
 EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
 END;
 UPDATE appointment_system.phone_code_challenges SET verified_at=instant,grant_digest=p_grant_digest WHERE id=c.id;
 result:=jsonb_build_object('code','verified','expires_at',expiry,'grant_sealed',p_grant_sealed);
 INSERT INTO appointment_system.phone_code_actions(operation_id,context_id,challenge_id,action,input_digest,phone_digest,result)
 VALUES(p_operation,p_context,c.id,'check',fingerprint,c.phone_digest,result);
 RETURN result;
END $function$;

-- 4. The lookup by one-time code (new; booking_lookup.py). Each mirrors its api_phone_code_* twin's arguments, locks and
-- answers; the differences are the purpose `booking_lookup`, the channel, the answer's `channel`, `lookup_unavailable`
-- in place of `code_unavailable`, the lookup's own limits (booking_lookup_refusal; security review 04 M1) and, by email,
-- the address pinned on the challenge (security review 04 H1).

-- POST /api/booking/lookup/start. A retry of an answered operation gets that answer whatever it carries; a new one needs
-- Turnstile (action `booking_lookup`). A live lookup challenge of this context for the same number is answered again
-- without a new send.
CREATE FUNCTION appointment_system.api_booking_lookup_start(p_operation uuid, p_context uuid, p_phone text, p_language text, p_turnstile text, p_code_digest text, p_digest_key_id text, p_values_ciphertext text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE locked jsonb; spec jsonb; c appointment_system.phone_code_challenges%ROWTYPE; a appointment_system.phone_code_actions%ROWTYPE;
 fingerprint text; instant timestamptz:=clock_timestamp(); number_digest text; job uuid; result jsonb; refusal text; route text;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 locked:=appointment_system.lock_phone_code_context(p_context);
 IF locked->>'code'<>'ok' THEN RETURN locked; END IF;
 spec:=locked->'spec';
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000' OR p_phone IS NULL OR p_phone !~ '^\+[1-9][0-9]{6,14}$'
  OR p_language IS NULL OR p_language NOT IN ('en','hi','hi-Latn')
  OR p_code_digest IS NULL OR p_code_digest !~ '^[a-f0-9]{64}$' OR p_digest_key_id IS NULL OR p_digest_key_id !~ '^[a-z0-9][a-z0-9_-]{0,31}$'
  OR p_values_ciphertext IS NULL OR length(p_values_ciphertext) NOT BETWEEN 100 AND 8192
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','lookup_unavailable'); END IF;
 IF NOT coalesce(spec->'languages' ? p_language,false) THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 route:=appointment_system.booking_lookup_channel(spec,p_language);
 IF route IS NULL THEN RETURN jsonb_build_object('code','lookup_unavailable'); END IF;
 fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','lookup_start','context',p_context,'phone',p_phone,'language',p_language));
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code-operation:'||p_operation::text,0));
 SELECT * INTO a FROM appointment_system.phone_code_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF a.context_id<>p_context OR a.action<>'start' OR a.input_digest<>fingerprint THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN a.result;
 END IF;
 IF p_turnstile IS DISTINCT FROM 'verified' THEN RETURN jsonb_build_object('code','turnstile_required'); END IF;
 number_digest:=appointment_system.phone_code_digest(p_phone);
 SELECT * INTO c FROM appointment_system.phone_code_challenges WHERE context_id=p_context AND purpose='booking_lookup' ORDER BY created_at DESC LIMIT 1 FOR UPDATE;
 IF FOUND AND c.phone=p_phone AND c.verified_at IS NULL AND c.expires_at>instant AND c.attempts<5 THEN
  result:=appointment_system.phone_code_waiting(c,NULL)||jsonb_build_object('channel',c.channel);
  INSERT INTO appointment_system.phone_code_actions(purpose,operation_id,context_id,challenge_id,action,input_digest,phone_digest,result)
  VALUES('booking_lookup',p_operation,p_context,c.id,'start',fingerprint,number_digest,result);
  RETURN result;
 END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code:'||p_phone,0));
 refusal:=appointment_system.booking_lookup_refusal(p_context,number_digest,spec,instant,true);
 IF refusal IS NOT NULL THEN RETURN jsonb_build_object('code',refusal); END IF;
 BEGIN
  UPDATE appointment_system.phone_code_challenges SET expires_at=least(expires_at,instant) WHERE context_id=p_context AND verified_at IS NULL
   AND purpose='booking_lookup';
  UPDATE appointment_system.phone_code_grants SET revoked_at=instant WHERE context_id=p_context AND consumed_request IS NULL AND revoked_at IS NULL
   AND purpose='booking_lookup';
  -- By email, the address the code goes to is pinned now (security review 04 H1).
  INSERT INTO appointment_system.phone_code_challenges(id,context_id,phone,phone_digest,purpose,channel,language,code_digest,digest_key_id,expires_at,last_code_at,turnstile_at,destination_digest)
  VALUES(p_operation,p_context,p_phone,number_digest,'booking_lookup',route,p_language,p_code_digest,p_digest_key_id,instant+interval '10 minutes',instant,instant,
   CASE WHEN route='email' THEN appointment_system.booking_lookup_pin(appointment_system.booking_lookup_email(p_phone)) END)
  RETURNING * INTO c;
  -- Every start queues its message (security review 04 L1); the claim sends nothing for a number with no bookings (no
  -- paid message for a number with nothing to show), so the answer, the counted send and the work done here are the same
  -- either way.
  job:=appointment_system.queue_phone_code_sms(c.id,p_values_ciphertext);
  result:=appointment_system.phone_code_waiting(c,job)||jsonb_build_object('channel',route);
  INSERT INTO appointment_system.phone_code_actions(purpose,operation_id,context_id,challenge_id,action,input_digest,phone_digest,sent,result)
  VALUES('booking_lookup',p_operation,p_context,c.id,'start',fingerprint,number_digest,true,result);
 EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
 END;
 RETURN result;
END $function$;

-- POST /api/booking/lookup/resend: a new code for the context's latest lookup challenge, on its own channel while that
-- channel can still send (else `lookup_unavailable`, decided as at start), within the same waits and limits.
CREATE FUNCTION appointment_system.api_booking_lookup_resend(p_operation uuid, p_context uuid, p_challenge uuid, p_code_digest text, p_digest_key_id text, p_values_ciphertext text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE locked jsonb; spec jsonb; c appointment_system.phone_code_challenges%ROWTYPE; a appointment_system.phone_code_actions%ROWTYPE;
 fingerprint text; instant timestamptz:=clock_timestamp(); job uuid; result jsonb; refusal text;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 locked:=appointment_system.lock_phone_code_context(p_context);
 IF locked->>'code'<>'ok' THEN RETURN locked; END IF;
 spec:=locked->'spec';
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000' OR p_challenge IS NULL
  OR p_code_digest IS NULL OR p_code_digest !~ '^[a-f0-9]{64}$' OR p_digest_key_id IS NULL OR p_digest_key_id !~ '^[a-z0-9][a-z0-9_-]{0,31}$'
  OR p_values_ciphertext IS NULL OR length(p_values_ciphertext) NOT BETWEEN 100 AND 8192
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','lookup_unavailable'); END IF;
 fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','lookup_resend','context',p_context,'challenge',p_challenge));
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code-operation:'||p_operation::text,0));
 SELECT * INTO a FROM appointment_system.phone_code_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF a.context_id<>p_context OR a.action<>'resend' OR a.input_digest<>fingerprint THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN a.result;
 END IF;
 SELECT * INTO c FROM appointment_system.phone_code_challenges WHERE id=p_challenge AND context_id=p_context AND purpose='booking_lookup' FOR UPDATE;
 IF NOT FOUND OR c.verified_at IS NOT NULL OR EXISTS(SELECT 1 FROM appointment_system.phone_code_challenges n
   WHERE n.context_id=p_context AND n.purpose='booking_lookup' AND n.created_at>c.created_at) THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 IF appointment_system.booking_lookup_channel(spec,c.language) IS DISTINCT FROM c.channel THEN
  RETURN jsonb_build_object('code','lookup_unavailable'); END IF;
 IF c.attempts>=5 THEN RETURN jsonb_build_object('code','code_tries_used'); END IF;
 IF c.generation>=3 THEN RETURN jsonb_build_object('code','code_sends_used'); END IF;
 IF c.last_code_at>instant-interval '30 seconds' THEN
  RETURN jsonb_build_object('code','code_wait','retry_after',greatest(1,ceil(extract(epoch FROM c.last_code_at+interval '30 seconds'-instant))::integer));
 END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code:'||c.phone,0));
 refusal:=appointment_system.booking_lookup_refusal(p_context,c.phone_digest,spec,instant,true);
 IF refusal IS NOT NULL THEN RETURN jsonb_build_object('code',refusal); END IF;
 UPDATE appointment_system.phone_code_challenges SET generation=generation+1,code_digest=p_code_digest,digest_key_id=p_digest_key_id,
  expires_at=instant+interval '10 minutes',last_code_at=instant,
  destination_digest=CASE WHEN c.channel='email' THEN appointment_system.booking_lookup_pin(appointment_system.booking_lookup_email(c.phone)) END
 WHERE id=c.id RETURNING * INTO c;
 -- As at the start: the address pinned again for the new code, and the message always queued (security review 04 H1, L1).
 job:=appointment_system.queue_phone_code_sms(c.id,p_values_ciphertext);
 result:=appointment_system.phone_code_waiting(c,job)||jsonb_build_object('channel',c.channel);
 INSERT INTO appointment_system.phone_code_actions(purpose,operation_id,context_id,challenge_id,action,input_digest,phone_digest,sent,result)
 VALUES('booking_lookup',p_operation,p_context,c.id,'resend',fingerprint,c.phone_digest,true,result);
 RETURN result;
END $function$;

-- The digest key a lookup check must use, for this context's own lookup challenge only.
CREATE FUNCTION appointment_system.api_booking_lookup_key(p_context uuid, p_challenge uuid)
 RETURNS text
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 RETURN (SELECT digest_key_id FROM appointment_system.phone_code_challenges WHERE id=p_challenge AND context_id=p_context
  AND purpose='booking_lookup');
END $function$;

-- POST /api/booking/lookup/check: as api_phone_code_check, for a lookup challenge; the grant is a `booking_lookup` grant
-- (checkout accepts only `direct_booking` grants), bound to the context and the number, 30 minutes, never past the context.
CREATE FUNCTION appointment_system.api_booking_lookup_check(p_operation uuid, p_context uuid, p_challenge uuid, p_code_digest text, p_grant_digest text, p_grant_sealed text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE locked jsonb; spec jsonb; c appointment_system.phone_code_challenges%ROWTYPE; a appointment_system.phone_code_actions%ROWTYPE;
 fingerprint text; instant timestamptz:=clock_timestamp(); refusal text; expiry timestamptz; result jsonb;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 locked:=appointment_system.lock_phone_code_context(p_context);
 IF locked->>'code'<>'ok' THEN RETURN locked; END IF;
 spec:=locked->'spec';
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000' OR p_challenge IS NULL
  OR p_code_digest IS NULL OR p_code_digest !~ '^[a-f0-9]{64}$' OR p_grant_digest IS NULL OR p_grant_digest !~ '^[a-f0-9]{64}$'
  OR p_grant_sealed IS NULL OR length(p_grant_sealed) NOT BETWEEN 100 AND 8192 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','lookup_check','context',p_context,'challenge',p_challenge,'code_digest',p_code_digest));
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code-operation:'||p_operation::text,0));
 SELECT * INTO a FROM appointment_system.phone_code_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF a.context_id<>p_context OR a.action<>'check' OR a.input_digest<>fingerprint THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN a.result;
 END IF;
 SELECT * INTO c FROM appointment_system.phone_code_challenges WHERE id=p_challenge AND context_id=p_context AND purpose='booking_lookup' FOR UPDATE;
 IF NOT FOUND OR c.verified_at IS NOT NULL OR EXISTS(SELECT 1 FROM appointment_system.phone_code_challenges n
   WHERE n.context_id=p_context AND n.purpose='booking_lookup' AND n.created_at>c.created_at) THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code:'||c.phone,0));
 IF c.attempts>=5 THEN RETURN jsonb_build_object('code','code_tries_used'); END IF;
 refusal:=appointment_system.booking_lookup_refusal(p_context,c.phone_digest,spec,instant,false);
 IF refusal IS NOT NULL THEN RETURN jsonb_build_object('code',refusal); END IF;
 IF c.expires_at<=instant THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 IF c.code_digest IS DISTINCT FROM p_code_digest THEN
  UPDATE appointment_system.phone_code_challenges SET attempts=attempts+1 WHERE id=c.id RETURNING * INTO c;
  result:=jsonb_build_object('code','code_wrong','tries_left',5-c.attempts);
  INSERT INTO appointment_system.phone_code_actions(purpose,operation_id,context_id,challenge_id,action,input_digest,phone_digest,wrong,result)
  VALUES('booking_lookup',p_operation,p_context,c.id,'check',fingerprint,c.phone_digest,true,result);
  RETURN result;
 END IF;
 expiry:=least((locked->>'expires_at')::timestamptz,instant+interval '30 minutes');
 BEGIN
  INSERT INTO appointment_system.phone_code_grants(digest,context_id,challenge_id,phone,purpose,expires_at)
  VALUES(p_grant_digest,p_context,c.id,c.phone,'booking_lookup',expiry);
 EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
 END;
 UPDATE appointment_system.phone_code_challenges SET verified_at=instant,grant_digest=p_grant_digest WHERE id=c.id;
 result:=jsonb_build_object('code','verified','expires_at',expiry,'grant_sealed',p_grant_sealed);
 INSERT INTO appointment_system.phone_code_actions(purpose,operation_id,context_id,challenge_id,action,input_digest,phone_digest,result)
 VALUES('booking_lookup',p_operation,p_context,c.id,'check',fingerprint,c.phone_digest,result);
 RETURN result;
END $function$;

-- POST /api/booking/lookup/list: the grant's number's bookings, as booking_details lists them (the same summary members and
-- cursor), in two parts: upcoming bookings first (not cancelled, not ended, not a lapsed hold), earliest first; then the
-- earlier and the cancelled ones, latest first. With a request id: that booking's receipt facts, if it is the number's.
-- An SMS grant (the number proven) reaches every booking of the number; an email grant (an address proven, not the
-- number) only the bookings that carry both the number and the address pinned on its challenge (security review 04 H1).
-- `p_grant_digest` is Python's keyed digest of the grant; the grant is not used up.
CREATE FUNCTION appointment_system.api_booking_lookup_list(p_context uuid, p_grant_digest text, p_epoch uuid, p_request uuid, p_as_of timestamp with time zone, p_bucket integer, p_starts timestamp with time zone, p_id uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE instant timestamptz:=clock_timestamp(); ordering_at timestamptz:=coalesce(p_as_of,instant); number text; result jsonb;
 route text; address text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF p_epoch IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='lookup admission unavailable'; END IF;
 PERFORM appointment_system.control_admission(p_epoch);
 SELECT g.phone,c.channel,c.destination_digest INTO number,route,address FROM appointment_system.phone_code_grants g
 JOIN appointment_system.phone_code_challenges c ON c.id=g.challenge_id AND c.context_id=g.context_id AND c.purpose='booking_lookup'
 WHERE p_grant_digest ~ '^[a-f0-9]{64}$' AND g.digest=p_grant_digest AND g.context_id=p_context AND g.purpose='booking_lookup'
  AND g.expires_at>instant AND g.revoked_at IS NULL;
 IF number IS NULL THEN RETURN jsonb_build_object('code','lookup_expired'); END IF;
 IF (p_as_of IS NULL AND (p_bucket IS NOT NULL OR p_starts IS NOT NULL OR p_id IS NOT NULL))
  OR (p_as_of IS NOT NULL AND (p_bucket IS NULL OR p_starts IS NULL OR p_id IS NULL
    OR NOT isfinite(p_as_of) OR NOT isfinite(p_starts) OR p_as_of>instant OR p_as_of<instant-interval '24 hours'
    OR p_bucket NOT IN (0,1) OR p_id='00000000-0000-0000-0000-000000000000'::uuid OR (p_bucket=0 AND p_starts<p_as_of)))
  OR (p_request IS NOT NULL AND p_as_of IS NOT NULL) THEN
  RETURN jsonb_build_object('code','invalid_cursor'); END IF;
 IF p_request IS NOT NULL THEN
  WITH matched AS MATERIALIZED (
   SELECT b FROM appointment_system.bookings b WHERE b.phone=number AND b.request_id=p_request
    AND (route='sms' OR appointment_system.booking_lookup_pin(b.email)=address)
  ) SELECT appointment_system.booking_receipt_facts(m.b,instant) INTO result FROM matched m;
  RETURN jsonb_build_object('server_now',instant,'booking',result);
 END IF;
 WITH sorted AS MATERIALIZED (
  SELECT b.request_id,b.revision,b.service_snapshot->>'name' AS service_name,b.starts_at,b.ends_at,b.practice_timezone,
   b.state,b.hold_expires_at,b.resource_id,b.service_snapshot,b.booking_number,b.service_id,
   CASE WHEN b.starts_at>=ordering_at AND b.state NOT IN ('cancelled','expired')
     AND NOT (b.state='held' AND b.hold_expires_at<=ordering_at) THEN 0 ELSE 1 END AS bucket
  FROM appointment_system.bookings b WHERE b.phone=number AND (route='sms' OR appointment_system.booking_lookup_pin(b.email)=address)
 ), upcoming AS MATERIALIZED (
  SELECT * FROM sorted WHERE bucket=0 AND (p_bucket IS NULL OR (p_bucket=0 AND (starts_at,request_id)>(p_starts,p_id)))
  ORDER BY starts_at,request_id LIMIT 21
 ), earlier AS MATERIALIZED (
  SELECT * FROM sorted WHERE bucket=1 AND (p_bucket IS NULL OR p_bucket=0 OR (starts_at,request_id)<(p_starts,p_id))
  ORDER BY starts_at DESC,request_id DESC LIMIT 21
 ), page AS MATERIALIZED (
  SELECT * FROM (SELECT * FROM upcoming UNION ALL SELECT * FROM earlier) candidates
  ORDER BY bucket,CASE WHEN bucket=0 THEN starts_at END,CASE WHEN bucket=0 THEN request_id END,
   CASE WHEN bucket=1 THEN starts_at END DESC,CASE WHEN bucket=1 THEN request_id END DESC LIMIT 21
 ) SELECT coalesce(jsonb_agg(jsonb_build_object('request_id',request_id,'booking_revision',revision,
    'service_name',service_name,'starts_at',starts_at,'ends_at',ends_at,'timezone',practice_timezone,'bucket',bucket,
    'appointment_state',CASE WHEN state='held' AND hold_expires_at<=instant THEN 'expired' ELSE state END)||CASE WHEN service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('facts_version',2,'resource_id',resource_id,'resource_name',service_snapshot->>'resource_name','display_duration',service_snapshot->'display_duration') ELSE '{}'::jsonb END
    ||CASE WHEN service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_number',booking_number,'service_id',service_id) ELSE '{}'::jsonb END
   ORDER BY bucket,CASE WHEN bucket=0 THEN starts_at END,CASE WHEN bucket=0 THEN request_id END,
    CASE WHEN bucket=1 THEN starts_at END DESC,CASE WHEN bucket=1 THEN request_id END DESC),'[]'::jsonb)
  INTO result FROM page;
 RETURN jsonb_build_object('server_now',instant,'as_of',ordering_at,'items',result);
END $function$;

-- POST /api/booking/link: the booking a private link names, with its current `link_epoch`, for Python's MAC check; an
-- unknown or erased booking answers `link_unavailable` (Python answers the same for every other bad token).
CREATE FUNCTION appointment_system.api_booking_link(p_booking uuid, p_epoch uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE instant timestamptz:=clock_timestamp(); b appointment_system.bookings%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF p_epoch IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='lookup admission unavailable'; END IF;
 PERFORM appointment_system.control_admission(p_epoch);
 SELECT * INTO b FROM appointment_system.bookings WHERE id=p_booking;
 IF NOT FOUND OR b.personal_erased_at IS NOT NULL THEN RETURN jsonb_build_object('code','link_unavailable'); END IF;
 RETURN jsonb_build_object('code','ok','link_epoch',b.link_epoch,'server_now',instant,
  'booking',appointment_system.booking_receipt_facts(b,instant));
END $function$;

-- 5. booking_details, last made in 056 (from 037): while the settings say `lookup: code` (B3), the name-and-phone lookup
-- answers `lookup_by_code` (after the admission, before anything is read). Absent or `name_phone`: unchanged.
CREATE OR REPLACE FUNCTION appointment_system.booking_details(p_name text, p_phone text, p_epoch uuid, p_reference uuid, p_as_of timestamp with time zone, p_bucket integer, p_start timestamp with time zone, p_last uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE instant timestamptz:=clock_timestamp();ordering_at timestamptz:=coalesce(p_as_of,instant);
 normalized text;result jsonb;named boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF p_epoch IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='lookup admission unavailable'; END IF;
 PERFORM appointment_system.control_admission(p_epoch);
 IF appointment_system.current_business()->>'lookup'='code' THEN RETURN jsonb_build_object('code','lookup_by_code'); END IF;
 normalized:=appointment_system.booking_lookup_name(p_name);
 IF p_name IS NULL OR length(p_name) NOT BETWEEN 2 AND 100 OR normalized IS NULL OR length(normalized) NOT BETWEEN 2 AND 100
  OR p_phone IS NULL OR p_phone !~ '^\+[1-9][0-9]{6,14}$' THEN
  RETURN jsonb_build_object('code','invalid_name'); END IF;
 IF (p_as_of IS NULL AND (p_bucket IS NOT NULL OR p_start IS NOT NULL OR p_last IS NOT NULL))
  OR (p_as_of IS NOT NULL AND (p_bucket IS NULL OR p_start IS NULL OR p_last IS NULL
    OR NOT isfinite(p_as_of) OR NOT isfinite(p_start) OR p_as_of>instant OR p_as_of<instant-interval '24 hours'
    OR p_bucket NOT IN (0,1) OR p_last='00000000-0000-0000-0000-000000000000'::uuid
    OR (p_bucket=0 AND p_start<p_as_of) OR (p_bucket=1 AND p_start>=p_as_of)))
  OR (p_reference IS NOT NULL AND p_as_of IS NOT NULL) THEN
  RETURN jsonb_build_object('code','invalid_cursor'); END IF;
 named:=EXISTS(SELECT 1 FROM appointment_system.bookings o WHERE o.phone=p_phone AND o.service_snapshot->'settings_version'='3'::jsonb
  AND (appointment_system.booking_lookup_name(o.full_name)=normalized
   OR appointment_system.booking_lookup_name(o.preparation#>>'{person2,name}')=normalized));
 IF p_reference IS NOT NULL THEN
  -- The matched row and STABLE fact helper share one read snapshot. No global
  -- reference lookup, receipt secret, contact value or action is returned.
  WITH matched AS MATERIALIZED (
   SELECT b FROM appointment_system.bookings b WHERE b.phone=p_phone
    AND (appointment_system.booking_lookup_name(b.full_name)=normalized OR (named AND b.service_snapshot->'settings_version'='3'::jsonb)) AND b.request_id=p_reference
  ) SELECT appointment_system.booking_receipt_facts(m.b,instant) INTO result FROM matched m;
  RETURN jsonb_build_object('server_now',instant,'booking',result);
 END IF;
 -- Two bounded index ranges. At most 42 candidates reach the merge; at most
 -- 21 leave SQL. Freeze the time boundary, not the underlying booking records.
 WITH future AS MATERIALIZED (
  SELECT b.request_id,b.revision,b.service_snapshot->>'name' AS service_name,b.starts_at,b.ends_at,b.practice_timezone,
   b.state,b.hold_expires_at,b.resource_id,b.service_snapshot,b.booking_number,b.service_id,0 AS bucket FROM appointment_system.bookings b
  WHERE (p_bucket IS NULL OR p_bucket=0) AND b.phone=p_phone
   AND (appointment_system.booking_lookup_name(b.full_name)=normalized OR (named AND b.service_snapshot->'settings_version'='3'::jsonb)) AND b.starts_at>=ordering_at
   AND (p_bucket IS NULL OR (b.starts_at,b.request_id)>(p_start,p_last))
  ORDER BY b.starts_at,b.request_id LIMIT 21
 ), past AS MATERIALIZED (
  SELECT b.request_id,b.revision,b.service_snapshot->>'name' AS service_name,b.starts_at,b.ends_at,b.practice_timezone,
   b.state,b.hold_expires_at,b.resource_id,b.service_snapshot,b.booking_number,b.service_id,1 AS bucket FROM appointment_system.bookings b
  WHERE b.phone=p_phone AND (appointment_system.booking_lookup_name(b.full_name)=normalized OR (named AND b.service_snapshot->'settings_version'='3'::jsonb)) AND b.starts_at<ordering_at
   AND (p_bucket IS NULL OR p_bucket=0 OR (b.starts_at,b.request_id)<(p_start,p_last))
  ORDER BY b.starts_at DESC,b.request_id DESC LIMIT 21
 ), page AS MATERIALIZED (
  SELECT * FROM (SELECT * FROM future UNION ALL SELECT * FROM past) candidates
  ORDER BY bucket,CASE WHEN bucket=0 THEN starts_at END,CASE WHEN bucket=0 THEN request_id END,
   CASE WHEN bucket=1 THEN starts_at END DESC,CASE WHEN bucket=1 THEN request_id END DESC LIMIT 21
 ) SELECT coalesce(jsonb_agg(jsonb_build_object('request_id',request_id,'booking_revision',revision,
    'service_name',service_name,'starts_at',starts_at,'ends_at',ends_at,'timezone',practice_timezone,'bucket',bucket,
    'appointment_state',CASE WHEN state='held' AND hold_expires_at<=instant THEN 'expired' ELSE state END)||CASE WHEN service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('facts_version',2,'resource_id',resource_id,'resource_name',service_snapshot->>'resource_name','display_duration',service_snapshot->'display_duration') ELSE '{}'::jsonb END
    ||CASE WHEN service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_number',booking_number,'service_id',service_id) ELSE '{}'::jsonb END
   ORDER BY bucket,CASE WHEN bucket=0 THEN starts_at END,CASE WHEN bucket=0 THEN request_id END,
    CASE WHEN bucket=1 THEN starts_at END DESC,CASE WHEN bucket=1 THEN request_id END DESC),'[]'::jsonb)
  INTO result FROM page;
 RETURN jsonb_build_object('server_now',instant,'as_of',ordering_at,'items',result);
END $function$;

-- 6. B4's removal (consultation-record-v1, 366 days; the policy's id and age unchanged).

-- privacy_strip_booking, last made in 055: the booker's name, the relation and the age leave a saved payload with the
-- booking's other personal details.
CREATE OR REPLACE FUNCTION appointment_system.privacy_strip_booking(p jsonb)
 RETURNS jsonb
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT CASE WHEN p IS NULL OR jsonb_typeof(p)<>'object' THEN p
  WHEN jsonb_typeof(p->'booking')='object'
   THEN jsonb_set(p-ARRAY['full_name','email','phone','preparation','person2','booker_name','relation','age_years'],'{booking}',
    (p->'booking')-ARRAY['full_name','email','phone','preparation','person2','booker_name','relation','age_years'])
  ELSE p-ARRAY['full_name','email','phone','preparation','person2','booker_name','relation','age_years'] END
$function$;

-- privacy_erase_consultation, last made in 055: the booking's erasure also blanks booker_name, relation and
-- age_years (076's bookings_erased_booker requires it); guardian_at is kept as the agreement's proof.
CREATE OR REPLACE FUNCTION appointment_system.privacy_erase_consultation(p_booking uuid)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE b appointment_system.bookings%ROWTYPE;
BEGIN
 PERFORM set_config('appointment_system.privacy_target',p_booking::text,true);
 SELECT * INTO b FROM appointment_system.bookings WHERE id=p_booking FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 PERFORM 1 FROM appointment_system.delivery_jobs WHERE booking_id=p_booking ORDER BY id FOR UPDATE;
 PERFORM 1 FROM appointment_system.message_jobs WHERE booking_id=p_booking ORDER BY id FOR UPDATE;
 IF b.personal_erased_at IS NULL THEN
  UPDATE appointment_system.bookings SET full_name='',email=NULL,phone='',preparation='{}'::jsonb,booker_name=NULL,relation=NULL,
   age_years=NULL,personal_erased_at=clock_timestamp()
   WHERE id=p_booking;
 END IF;
 UPDATE appointment_system.delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,last_error_code='privacy_removed'
  WHERE booking_id=p_booking AND state IN ('pending','processing','retry_wait','delivery_unknown');
 UPDATE appointment_system.delivery_jobs SET message_snapshot=NULL,destination=CASE WHEN receipt_copy_request IS NOT NULL THEN '' END,
  payload=appointment_system.privacy_strip_booking(payload)
  WHERE booking_id=p_booking AND (message_snapshot IS NOT NULL OR destination IS DISTINCT FROM (CASE WHEN receipt_copy_request IS NOT NULL THEN '' END)
   OR payload IS DISTINCT FROM appointment_system.privacy_strip_booking(payload));
 UPDATE appointment_system.sheet_rows r SET values_json=appointment_system.privacy_blank_cells(r.values_json,CASE WHEN jsonb_array_length(r.values_json)>=18 THEN ARRAY[8,9,10,14,15,16,17] ELSE ARRAY[8,9,10] END),
  erased_from=coalesce(r.erased_from,appointment_system.privacy_values_digest(r.values_json))
  FROM appointment_system.delivery_jobs j
  WHERE j.id=r.job_id AND j.booking_id=p_booking
   AND appointment_system.privacy_blank_cells(r.values_json,CASE WHEN jsonb_array_length(r.values_json)>=18 THEN ARRAY[8,9,10,14,15,16,17] ELSE ARRAY[8,9,10] END) IS DISTINCT FROM r.values_json;
 -- Each history row is re-written at its own row by its own job, from the saved (now blank) values.
 UPDATE appointment_system.delivery_jobs j SET state='pending',next_attempt_at=clock_timestamp(),lease_token=NULL,lease_expires_at=NULL,
  last_error_code=NULL,attempts=0
  WHERE j.booking_id=p_booking AND j.kind='sheet_booking' AND EXISTS(SELECT 1 FROM appointment_system.sheet_rows r WHERE r.job_id=j.id);
 UPDATE appointment_system.sheet_current_records SET snapshot=NULL,approved_digest=NULL,sequence=sequence+1,due_at=clock_timestamp(),
  attention=false,failures=0,last_error_code=NULL
  WHERE booking_id=p_booking;
 UPDATE appointment_system.message_jobs SET state=CASE WHEN state IN ('pending','held','processing') THEN 'suppressed' ELSE state END,
  lease_token=NULL,lease_expires_at=NULL,snapshot=NULL,values_ciphertext=NULL,destination_digest=NULL
  WHERE booking_id=p_booking;
 UPDATE appointment_system.receipt_recoveries SET previous_email=NULL,previous_phone=NULL,new_email=NULL,new_phone=NULL
  WHERE request_id=b.request_id AND (previous_email IS NOT NULL OR previous_phone IS NOT NULL OR new_email IS NOT NULL OR new_phone IS NOT NULL);
 DELETE FROM appointment_system.phone_code_grants WHERE consumed_request=b.request_id
  OR (context_id=b.context_id AND consumed_request IS NULL AND expires_at<clock_timestamp());
 DELETE FROM appointment_system.phone_code_actions a USING appointment_system.phone_code_challenges c
  WHERE a.challenge_id=c.id AND c.context_id=b.context_id AND c.expires_at<clock_timestamp();
 DELETE FROM appointment_system.message_jobs m USING appointment_system.phone_code_challenges c
  WHERE m.subject='code' AND m.event_key LIKE 'challenge:'||c.id::text||':%' AND c.context_id=b.context_id AND c.expires_at<clock_timestamp()
   AND m.state NOT IN ('pending','processing');
 DELETE FROM appointment_system.phone_code_challenges WHERE context_id=b.context_id AND expires_at<clock_timestamp();
 -- The email code (booking_verification_*, off for this website) of the same context, when it has ended.
 DELETE FROM appointment_system.booking_verification_grants WHERE consumed_request=b.request_id
  OR (context_id=b.context_id AND consumed_request IS NULL AND expires_at<clock_timestamp());
 PERFORM appointment_system.privacy_remove_email_code(ARRAY(SELECT id FROM appointment_system.booking_verification_challenges
  WHERE context_id=b.context_id AND expires_at<clock_timestamp()));
 RETURN true;
END $function$;

-- 7. entry_claim_message_job, last made in 064 (from 058, 053), request K-1 (build map section 13, for the main agent): a lookup
-- code by email is sent to the address on the challenge number's most recent confirmed booking (booking_lookup_email),
-- read when the row is claimed, and only while it is still the address pinned on the challenge (security review 04 H1);
-- a lookup code for a number with no bookings is sent nowhere (L1: every lookup start queues one); and a WhatsApp or SMS
-- reminder (lane M's 080) claimed at or after the start is closed like a confirmation or a change, never sent after the
-- consultation began (request M-1, build map section 13). Every other row, and every closing rule of a code, unchanged.
CREATE OR REPLACE FUNCTION appointment_system.entry_claim_message_job(p_lane text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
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
   ELSIF j.kind IN ('booking','bookingTeacher','moved','movedTeacher','reminder') AND b.starts_at<=clock_timestamp() THEN closed:='message_deadline_passed';
   ELSIF j.recipient='visitor' THEN destination:=CASE WHEN b.phone ~ '^\+[1-9][0-9]{6,14}$' THEN b.phone END;
   ELSE destination:=appointment_system.message_her_phone(appointment_system.message_her_contact(b.resource_id)); END IF;
  ELSIF j.subject='interest' THEN
   SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=j.request_id;
   destination:=CASE WHEN j.recipient='visitor' THEN CASE WHEN e.payload->>'phone' ~ '^\+[1-9][0-9]{6,14}$' THEN e.payload->>'phone' END
    ELSE appointment_system.message_her_phone(appointment_system.message_her_contact(e.payload->>'teacher_id')) END;
  ELSIF j.subject='team' THEN
   destination:=lower(appointment_system.installation_value('owners.agency_email'));
   IF destination !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$' THEN destination:=NULL; END IF;
  ELSIF j.subject='code' AND j.event_key LIKE 'provider-challenge:%' THEN
   -- 064: her sign-in codes are gone with 058's challenges; one queued before it is never sent.
   closed:='message_code_expired';
  ELSIF j.subject='account' THEN
   -- 064: her invitations are gone with 058's accounts; one queued before it is never sent.
   closed:='message_invitation_ended';
  ELSE
   SELECT c.phone,c.expires_at,c.verified_at,c.generation,c.purpose,c.destination_digest INTO challenge FROM appointment_system.phone_code_challenges c
   WHERE c.id=substring(j.event_key FROM '^challenge:([0-9a-f-]{36}):')::uuid;
   IF NOT FOUND OR challenge.verified_at IS NOT NULL OR challenge.expires_at<=clock_timestamp() THEN closed:='message_code_expired';
   ELSIF substring(j.event_key FROM ':([0-9]+)$')::integer<challenge.generation THEN closed:='message_code_replaced';
   ELSIF j.channel='email' THEN
    destination:=appointment_system.booking_lookup_email(challenge.phone);
    IF appointment_system.booking_lookup_pin(destination) IS DISTINCT FROM challenge.destination_digest THEN destination:=NULL; END IF;
   ELSIF challenge.purpose='booking_lookup'
    AND NOT EXISTS(SELECT 1 FROM appointment_system.bookings x WHERE x.phone=challenge.phone) THEN destination:=NULL;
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
END $function$;

-- 8. Grants (RD-65). Every function this file creates or re-makes is closed to PUBLIC; only the six web entries are
-- granted, to the web login's group.
REVOKE ALL ON FUNCTION appointment_system.booking_lookup_email(text),
 appointment_system.booking_lookup_channel(jsonb,text),
 appointment_system.booking_lookup_pin(text),
 appointment_system.booking_lookup_refusal(uuid,text,jsonb,timestamp with time zone,boolean),
 appointment_system.phone_code_refusal(uuid,text,jsonb,timestamp with time zone,boolean),
 appointment_system.queue_phone_code_sms(uuid,text),
 appointment_system.api_phone_code_start(uuid,uuid,text,text,text,text,text,text),
 appointment_system.api_phone_code_resend(uuid,uuid,uuid,text,text,text),
 appointment_system.api_phone_code_check(uuid,uuid,uuid,text,text,text),
 appointment_system.api_booking_lookup_start(uuid,uuid,text,text,text,text,text,text),
 appointment_system.api_booking_lookup_resend(uuid,uuid,uuid,text,text,text),
 appointment_system.api_booking_lookup_key(uuid,uuid),
 appointment_system.api_booking_lookup_check(uuid,uuid,uuid,text,text,text),
 appointment_system.api_booking_lookup_list(uuid,text,uuid,uuid,timestamp with time zone,integer,timestamp with time zone,uuid),
 appointment_system.api_booking_link(uuid,uuid),
 appointment_system.booking_details(text,text,uuid,uuid,timestamp with time zone,integer,timestamp with time zone,uuid),
 appointment_system.privacy_strip_booking(jsonb),
 appointment_system.privacy_erase_consultation(uuid),
 appointment_system.entry_claim_message_job(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.api_booking_lookup_start(uuid,uuid,text,text,text,text,text,text),
 appointment_system.api_booking_lookup_resend(uuid,uuid,uuid,text,text,text),
 appointment_system.api_booking_lookup_key(uuid,uuid),
 appointment_system.api_booking_lookup_check(uuid,uuid,uuid,text,text,text),
 appointment_system.api_booking_lookup_list(uuid,text,uuid,uuid,timestamp with time zone,integer,timestamp with time zone,uuid),
 appointment_system.api_booking_link(uuid,uuid) TO appointment_system_web_access;
RESET ROLE;
