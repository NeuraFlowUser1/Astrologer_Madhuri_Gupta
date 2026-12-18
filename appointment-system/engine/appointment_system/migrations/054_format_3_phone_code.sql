-- The visitor's phone code, and the direct route opened behind it (Project 005, priority 1 order 2, the
-- messages session; plan session 3.4 §4.13-§4.15; specification 04, S1, S4, S13, S16, S18; decisions E3, E5,
-- R17; calls C10-C13, C20, C25, C28, C31). In one migration, never one part without the other (the money
-- session's hand-on, docs/format-3-payments.md, points 1-7):
--   1. the code lane: phone_code_challenges, phone_code_grants, phone_code_actions and the web functions
--      api_phone_code_start, api_phone_code_resend, api_phone_code_check (and api_phone_code_key, the
--      digest key a check is computed with). Python makes the code, its digest (key purpose
--      phone-code-digest) and the code sealed for the SMS (message-values-encryption), and the grant, its
--      keyed digest and the grant sealed for a retry; the database never sees a code or a grant in clear.
--      Every request carries the visitor's own operation id, so a retry gets the first answer again. The code SMS is one message_jobs row on the verification_sms lane, queued
--      through queue_phone_code_sms (053); when it cannot be sent, nothing is stored (code_unavailable);
--   2. public_read_provider_ready re-made without the direct-route arm, and public_read_direct_ready
--      dropped: a direct astrologer is ready when her Meet can be made. The owner's switch, the SMS
--      connection, the code message's approval and the Turnstile keys are never inputs (C11);
--   3. public_read_promise re-made: a direct promise carries the owner's switch "Check the visitor's phone
--      with a code" (booking_verification.sms, R17) as `phone_code`, so a flip between the read and
--      checkout answers promise_changed (S18). Online promises are unchanged;
--   4. entry_reserve_checkout_v3 re-made: a direct booking needs, while the switch is on, a consumed code
--      grant bound to this context and exactly the booking's phone, consumed in the booking's own
--      transaction (phone_code_required); while it is off, Python's passing Turnstile check
--      (turnstile_required, turnstile_unavailable). Every format 3 booking also gets the facts of 052:
--      its booking number (new_booking_number), the page's language (booking_language) and the second
--      person (052's checkout_details_reason and checkout_preparation); seller and message language are
--      frozen by 052's booking_terms_v3;
--   5. validate_business_v3 re-made once: booking_verification.sms is the owner's switch (true or false)
--      and the messages object gains team_copy, daily_limit and code_daily_limit (plan §4.8);
--   6. entry_studio_support_change re-made: a correction that changes a direct booking's phone takes the
--      direct-phone lock on the new number and is refused with direct_limit_reached when that number
--      already has two open direct bookings (C31).
-- This file holds the latest copies of public_read_provider_ready and entry_reserve_checkout_v3 (from 050),
-- public_read_promise (from 042), validate_business_v3 (from 041) and entry_studio_support_change (from 051);
-- nobody edits them there any more. The pointers that 041's, 042's and 050's comments would need are here
-- instead: no earlier migration is edited (an edit changes a saved checksum). Functions of 001-053 change
-- only by CREATE OR REPLACE, each body copied from its latest migration with only the changes named above
-- it, keeping its signature, owner, grants and attributes. v1 and v2 answers are unchanged.
-- Lock order (S16): a code request takes the advisory 83124/4 shared, intake_settings FOR SHARE, the
-- context FOR UPDATE (as the email code and checkout), then the visitor's number (`phone-code:` + number,
-- taken only by code requests) and last the website's code counter (`phone-code-site`). Checkout keeps
-- 050's order and takes the grant row FOR UPDATE after the capacity window; the support change takes the
-- direct-phone lock after the context and the booking, where checkout takes it before the capacity window.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- 1. The code lane's tables (modelled on the email code, 001:6414-6500). Purpose `direct_booking` only.
-- A challenge is one number in one context: up to 3 sends (generation), up to 5 wrong tries (attempts,
-- never reset by a resend), each code valid 10 minutes from its send. `code_digest` is Python's keyed
-- digest of the latest code only. `grant_digest` is the digest of the grant its check issued.
CREATE TABLE appointment_system.phone_code_challenges(
 id uuid PRIMARY KEY,
 context_id uuid NOT NULL,
 phone text NOT NULL CHECK (phone ~ '^\+[1-9][0-9]{6,14}$'),
 phone_digest text NOT NULL CHECK (phone_digest ~ '^[a-f0-9]{64}$'),
 purpose text NOT NULL DEFAULT 'direct_booking' CHECK (purpose='direct_booking'),
 language text NOT NULL CHECK (language IN ('en','hi')),
 generation integer NOT NULL DEFAULT 1 CHECK (generation BETWEEN 1 AND 3),
 attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
 code_digest text NOT NULL CHECK (code_digest ~ '^[a-f0-9]{64}$'),
 digest_key_id text NOT NULL CHECK (digest_key_id ~ '^[a-z0-9][a-z0-9_-]{0,31}$'),
 expires_at timestamptz NOT NULL,
 last_code_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 verified_at timestamptz,
 grant_digest text CHECK (grant_digest ~ '^[a-f0-9]{64}$'),
 turnstile_at timestamptz NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT phone_code_challenges_verified CHECK ((verified_at IS NULL)=(grant_digest IS NULL)));
CREATE INDEX phone_code_challenges_context ON appointment_system.phone_code_challenges(context_id,created_at);

-- A grant is the proof a check gives back (64 hex, made by Python); only Python's keyed digest of it is
-- kept, and checkout receives the same digest, never the grant (review (b) M3). Bound to its context,
-- exactly one normalised number and the purpose; valid 30 minutes (never beyond its context); used once,
-- by the booking whose request id it records.
CREATE TABLE appointment_system.phone_code_grants(
 digest text PRIMARY KEY CHECK (digest ~ '^[a-f0-9]{64}$'),
 context_id uuid NOT NULL,
 challenge_id uuid NOT NULL,
 phone text NOT NULL CHECK (phone ~ '^\+[1-9][0-9]{6,14}$'),
 purpose text NOT NULL DEFAULT 'direct_booking' CHECK (purpose='direct_booking'),
 expires_at timestamptz NOT NULL,
 consumed_request uuid UNIQUE,
 consumed_at timestamptz,
 revoked_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT phone_code_grants_consumed CHECK ((consumed_request IS NULL)=(consumed_at IS NULL)));
CREATE INDEX phone_code_grants_context ON appointment_system.phone_code_grants(context_id) WHERE consumed_request IS NULL AND revoked_at IS NULL;

-- One row per code request that did something (E5's counters read it): a start or resend that queued a
-- code SMS (`sent`), a wrong try (`wrong`), a reused challenge, a check's outcome. A request refused before
-- anything happened (a limit, the switch off, no SMS connection, no Turnstile) stores nothing. `result` is
-- the answer a retry of the same operation gets: never a code, and a check's grant only sealed by Python.
CREATE TABLE appointment_system.phone_code_actions(
 operation_id uuid PRIMARY KEY,
 context_id uuid NOT NULL,
 challenge_id uuid NOT NULL,
 action text NOT NULL CHECK (action IN ('start','resend','check')),
 input_digest text NOT NULL CHECK (input_digest ~ '^[a-f0-9]{64}$'),
 phone_digest text NOT NULL CHECK (phone_digest ~ '^[a-f0-9]{64}$'),
 sent boolean NOT NULL DEFAULT false,
 wrong boolean NOT NULL DEFAULT false,
 result jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT phone_code_actions_kind CHECK (NOT (sent AND wrong)) );
CREATE INDEX phone_code_actions_sent ON appointment_system.phone_code_actions(phone_digest,created_at) WHERE sent;
CREATE INDEX phone_code_actions_site ON appointment_system.phone_code_actions(created_at) WHERE sent;
CREATE INDEX phone_code_actions_wrong ON appointment_system.phone_code_actions(context_id,phone_digest,created_at) WHERE wrong;

REVOKE ALL ON TABLE appointment_system.phone_code_challenges,appointment_system.phone_code_grants,
 appointment_system.phone_code_actions FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.phone_code_challenges,appointment_system.phone_code_grants,
 appointment_system.phone_code_actions TO appointment_system_backup_access;

-- The one digest rule for numbers and grants: sha256 of the text (E.164 and the 64-hex grant are ASCII).
CREATE FUNCTION appointment_system.phone_code_digest(p_value text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT encode(sha256(convert_to(p_value,'UTF8')),'hex')
$$;

-- The code request's context, as lock_booking_verification_context (001) takes it for the email code:
-- 83124/4 shared, the saved document FOR SHARE, the context FOR UPDATE, then the activation's admission.
CREATE FUNCTION appointment_system.lock_phone_code_context(p_context uuid) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE ctx appointment_system.checkout_contexts%ROWTYPE; settings appointment_system.intake_settings%ROWTYPE; spec jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO settings FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT * INTO ctx FROM appointment_system.checkout_contexts WHERE id=p_context FOR UPDATE;
 IF NOT FOUND OR ctx.expires_at<=clock_timestamp() THEN RETURN jsonb_build_object('code','context_expired'); END IF;
 PERFORM appointment_system.control_admission(ctx.activation_epoch);
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=settings.policy_version;
 RETURN jsonb_build_object('code','ok','spec',spec,'expires_at',ctx.expires_at);
END $$;

-- E5's limits for one number, under its `phone-code:` lock (taken by the caller): at most 5 wrong tries in
-- 10 minutes from one context for this number (review (b) M2: counted per context and number, so nobody
-- can lock another visitor out by guessing in a context of their own; each challenge also stops at 5);
-- at most 5 codes an hour and 10 a day for the number; and for the website at most
-- messages.code_daily_limit codes a day, counted under the website's own lock taken here. NULL when a
-- code may be sent.
CREATE FUNCTION appointment_system.phone_code_refusal(p_context uuid,p_phone_digest text,p_spec jsonb,p_instant timestamptz,p_sending boolean) RETURNS text
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE site_limit integer;
BEGIN
 IF (SELECT count(*) FROM appointment_system.phone_code_actions WHERE wrong AND context_id=p_context AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '10 minutes')>=5 THEN RETURN 'code_tries_used'; END IF;
 IF NOT p_sending THEN RETURN NULL; END IF;
 IF (SELECT count(*) FROM appointment_system.phone_code_actions WHERE sent AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '1 hour')>=5
  OR (SELECT count(*) FROM appointment_system.phone_code_actions WHERE sent AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '1 day')>=10 THEN RETURN 'code_limit_reached'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('phone-code-site',0));
 site_limit:=CASE WHEN appointment_system.bounded_integer(p_spec#>'{messages,code_daily_limit}',1,5000)
  THEN (p_spec#>>'{messages,code_daily_limit}')::integer ELSE 0 END;
 IF (SELECT count(*) FROM appointment_system.phone_code_actions WHERE sent AND created_at>p_instant-interval '1 day')>=site_limit
 THEN RETURN 'code_limit_reached'; END IF;
 RETURN NULL;
END $$;

-- The answer to a start or resend that leaves a code waiting (never the code, never the number).
CREATE FUNCTION appointment_system.phone_code_waiting(p_challenge appointment_system.phone_code_challenges,p_job uuid) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('code','code_sent','challenge',p_challenge.id,'expires_at',p_challenge.expires_at,
  'resend_at',p_challenge.last_code_at+interval '30 seconds','sends_left',3-p_challenge.generation,
  'tries_left',5-p_challenge.attempts)||CASE WHEN p_job IS NOT NULL THEN jsonb_build_object('job',p_job) ELSE '{}'::jsonb END
$$;

-- POST /api/phone-code/start (phone_code.py). `p_turnstile` is 'verified' only after Python's passing
-- Turnstile check (C13); a retry of an operation already answered gets that answer whatever it carries.
-- `p_operation` is the visitor's own request id (review (b) I1) and becomes the challenge's id, so Python
-- binds the sealed code to it. While the owner's switch is off (or under another settings format) no code
-- is sent. A live challenge of this context for the same number is answered again without a new SMS.
CREATE FUNCTION appointment_system.api_phone_code_start(p_operation uuid,p_context uuid,p_phone text,p_language text,p_turnstile text,
 p_code_digest text,p_digest_key_id text,p_values_ciphertext text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE locked jsonb; spec jsonb; c appointment_system.phone_code_challenges%ROWTYPE; a appointment_system.phone_code_actions%ROWTYPE;
 fingerprint text; instant timestamptz:=clock_timestamp(); number_digest text; job uuid; result jsonb; refusal text;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 locked:=appointment_system.lock_phone_code_context(p_context);
 IF locked->>'code'<>'ok' THEN RETURN locked; END IF;
 spec:=locked->'spec';
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000' OR p_phone IS NULL OR p_phone !~ '^\+[1-9][0-9]{6,14}$'
  OR p_language IS NULL OR p_language NOT IN ('en','hi')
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
 SELECT * INTO c FROM appointment_system.phone_code_challenges WHERE context_id=p_context ORDER BY created_at DESC LIMIT 1 FOR UPDATE;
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
  UPDATE appointment_system.phone_code_challenges SET expires_at=least(expires_at,instant) WHERE context_id=p_context AND verified_at IS NULL;
  UPDATE appointment_system.phone_code_grants SET revoked_at=instant WHERE context_id=p_context AND consumed_request IS NULL AND revoked_at IS NULL;
  INSERT INTO appointment_system.phone_code_challenges(id,context_id,phone,phone_digest,language,code_digest,digest_key_id,expires_at,last_code_at,turnstile_at)
  VALUES(p_operation,p_context,p_phone,number_digest,p_language,p_code_digest,p_digest_key_id,instant+interval '10 minutes',instant,instant)
  RETURNING * INTO c;
  job:=appointment_system.queue_phone_code_sms(c.id,p_values_ciphertext);
  -- SMS not connected, no pack, the code message not registered or no mode: nothing is kept (plan §4.13).
  IF job IS NULL THEN RAISE EXCEPTION USING ERRCODE='PPC01',MESSAGE='phone code unavailable'; END IF;
  result:=appointment_system.phone_code_waiting(c,job);
  INSERT INTO appointment_system.phone_code_actions(operation_id,context_id,challenge_id,action,input_digest,phone_digest,sent,result)
  VALUES(p_operation,p_context,c.id,'start',fingerprint,number_digest,true,result);
 EXCEPTION WHEN SQLSTATE 'PPC01' THEN RETURN jsonb_build_object('code','code_unavailable');
  -- An operation id already used as another challenge's id (a visitor's own ids are not trusted).
  WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
 END;
 RETURN result;
END $_$;

-- POST /api/phone-code/resend: a new code for the context's latest challenge, at least 30 seconds after
-- the last one, at most 3 sends, within the number's and the website's limits. Tries are not reset.
CREATE FUNCTION appointment_system.api_phone_code_resend(p_operation uuid,p_context uuid,p_challenge uuid,p_code_digest text,
 p_digest_key_id text,p_values_ciphertext text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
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
 SELECT * INTO c FROM appointment_system.phone_code_challenges WHERE id=p_challenge AND context_id=p_context FOR UPDATE;
 IF NOT FOUND OR c.verified_at IS NOT NULL OR EXISTS(SELECT 1 FROM appointment_system.phone_code_challenges n
   WHERE n.context_id=p_context AND n.created_at>c.created_at) THEN RETURN jsonb_build_object('code','code_expired'); END IF;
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
END $_$;

-- The digest key a check must use (the challenge's latest code was digested with it), for this context only.
CREATE FUNCTION appointment_system.api_phone_code_key(p_context uuid,p_challenge uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 RETURN (SELECT digest_key_id FROM appointment_system.phone_code_challenges WHERE id=p_challenge AND context_id=p_context);
END $$;

-- POST /api/phone-code/check: the visitor's code, as Python's keyed digest, and the grant Python made for a
-- right code: its keyed digest (kept on the grant row; checkout compares the same digest) and the grant
-- sealed by Python (kept in the action, so a retry of the same operation after a lost answer gets the same
-- grant back; review (b) I1). The right code ends the challenge and answers
-- {code:'verified', expires_at, grant_sealed}; Python opens the grant and answers it once per request.
CREATE FUNCTION appointment_system.api_phone_code_check(p_operation uuid,p_context uuid,p_challenge uuid,p_code_digest text,
 p_grant_digest text,p_grant_sealed text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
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
 SELECT * INTO c FROM appointment_system.phone_code_challenges WHERE id=p_challenge AND context_id=p_context FOR UPDATE;
 IF NOT FOUND OR c.verified_at IS NOT NULL OR EXISTS(SELECT 1 FROM appointment_system.phone_code_challenges n
   WHERE n.context_id=p_context AND n.created_at>c.created_at) THEN RETURN jsonb_build_object('code','code_expired'); END IF;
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
  INSERT INTO appointment_system.phone_code_grants(digest,context_id,challenge_id,phone,expires_at)
  VALUES(p_grant_digest,p_context,c.id,c.phone,expiry);
 EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
 END;
 UPDATE appointment_system.phone_code_challenges SET verified_at=instant,grant_digest=p_grant_digest WHERE id=c.id;
 result:=jsonb_build_object('code','verified','expires_at',expiry,'grant_sealed',p_grant_sealed);
 INSERT INTO appointment_system.phone_code_actions(operation_id,context_id,challenge_id,action,input_digest,phone_digest,result)
 VALUES(p_operation,p_context,c.id,'check',fingerprint,c.phone_digest,result);
 RETURN result;
END $_$;

-- 2. Her readiness (body of 050:45-58, the direct-route arm removed; the money session's hand-on point 1;
-- C11): her Meet can be made (P2's test, text unchanged) AND her route can be taken. Online: her own
-- account ready, as 050. Direct: nothing more; the code lane exists, so the route is ready, and safety
-- comes from checkout (a consumed code grant, or Turnstile with the owner's switch off). Nothing about
-- calendars, grants, accounts, codes or switches enters the read (S14). STABLE, as before.
CREATE OR REPLACE FUNCTION appointment_system.public_read_provider_ready(p_spec jsonb,p_provider text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT (p_spec->>'meeting' IS DISTINCT FROM 'google_meet' OR EXISTS(SELECT 1 FROM appointment_system.google_resources r
  JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
  WHERE r.resource='calendar_'||p_provider AND g.revoked_at IS NULL
   AND (g.last_error_code IS NULL OR g.last_error_code='google_request_failed')))
  AND coalesce((SELECT CASE appointment_system.public_read_payment(p_spec,entry.item)
    WHEN 'online' THEN EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts a
     WHERE a.provider_id=p_provider AND a.state='active' AND a.credential_version IS NOT NULL AND a.problem IS NULL
      AND (a.mode='test' OR appointment_system.installation_value('environment')='production'))
    WHEN 'direct' THEN true
    ELSE false END
   FROM jsonb_array_elements(p_spec->'providers') entry(item) WHERE entry.item->>'id'=p_provider),false)
$$;

-- No flag function stays behind (hand-on point 1); 050's revoke list named it, this file's list does not.
DROP FUNCTION appointment_system.public_read_direct_ready(jsonb);

-- 3. The promise (body of 042:78-87; S18): a direct promise also carries the owner's switch as
-- `phone_code` (true: a code is asked; false: Turnstile instead), so the read's promise hash, and
-- checkout's recomputed promise, change when the switch flips (C12). An online promise gains no key.
CREATE OR REPLACE FUNCTION appointment_system.public_read_promise(p_spec jsonb,p_switch boolean,p_provider jsonb,p_hours jsonb,p_service jsonb) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN appointment_system.public_read_bookable(p_spec,p_switch,p_provider,p_hours)
   AND p_service->'provider_id'=p_provider->'id' AND p_service->'enabled'='true'::jsonb THEN
  jsonb_build_object('provider_id',p_provider->'id','service_id',p_service->'id',
   'payment',appointment_system.public_read_payment(p_spec,p_provider),
   'amount_paise',p_service#>'{pricing,amount_paise}','maximum_questions',p_service#>'{pricing,maximum_questions}',
   'pricing_kind',p_service#>'{pricing,kind}','duration_minutes',p_service->'duration_minutes',
   'cancellation',appointment_system.public_read_cancellation(p_spec,p_provider))
  ||CASE WHEN appointment_system.public_read_payment(p_spec,p_provider)='direct'
   THEN jsonb_build_object('phone_code',p_spec#>'{booking_verification,sms}'='true'::jsonb) ELSE '{}'::jsonb END END
$$;

-- 4. Checkout under format 3 (body of 050:73-304; plan §4.15 point 2, §4.16; calls C12, C13, C28).
-- Changed from 050, and nothing else: (3) the request names the page's language, one of the document's
-- (052's booking_language; invalid_details otherwise); (6) a direct route reads from the recomputed
-- promise whether the owner's switch asks for a code (`phone_code`; anything but false asks for one);
-- (10) the preparation is 052's checkout_preparation (today's four keys, and the second person when the
-- service asks for one; 052's checkout_details_reason checks it); (11b) a direct booking needs, while
-- the switch is on, an unconsumed, unrevoked, unexpired code grant (`phone_grant`, its keyed digest) for this
-- context, purpose direct_booking and exactly the booking's phone (phone_code_required), and while it is
-- off Python's `turnstile` mark ('verified'; 'unavailable' answers turnstile_unavailable, anything else
-- turnstile_required); `phone_grant` arrives as Python's keyed digest of the grant (review (b) M3) and
-- `turnstile` stays out of the request's fingerprint (step 2; review (b) M1), so a retry whose Turnstile
-- verdict differs still finds its own admission; (12) the grant row is taken FOR UPDATE after the capacity window; (13) the
-- booking gets its number (052's new_booking_number, drawn right before the insert, after every other
-- lock) and its language, and the grant is consumed in the same transaction. Online promises and their
-- checkout are otherwise unchanged.
CREATE OR REPLACE FUNCTION appointment_system.entry_reserve_checkout_v3(p_context uuid,p_request uuid,p_receipt text,p_fingerprint text,p_input jsonb,p_expected jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE ctx appointment_system.checkout_contexts%ROWTYPE; admission appointment_system.checkout_admissions%ROWTYPE;
 settings appointment_system.intake_settings%ROWTYPE; spec jsonb; service jsonb; provider text; promised jsonb; terms jsonb;
 instant timestamptz:=clock_timestamp(); starts timestamptz; local_day date; offer record; identifier uuid; existing_id uuid;
 reason text; answer jsonb; quantity integer; whom text; preparation jsonb;
 grant_row appointment_system.booking_verification_grants%ROWTYPE;
 her_account appointment_system.provider_payment_accounts%ROWTYPE; her_route text; her_note jsonb; visitor_phone text; listed boolean;
 phone_check text; phone_row appointment_system.phone_code_grants%ROWTYPE; number text;
BEGIN
 -- 1. Locks and context. The wrapper already holds these; taking them again is harmless.
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO settings FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=settings.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 SELECT * INTO ctx FROM appointment_system.checkout_contexts WHERE id=p_context FOR UPDATE;
 IF NOT FOUND OR ctx.expires_at<=instant THEN RETURN jsonb_build_object('code','context_expired'); END IF;
 PERFORM appointment_system.control_admission(ctx.activation_epoch);
 -- 2. The admission row, as 038.
 SELECT * INTO admission FROM appointment_system.checkout_admissions WHERE request_id=p_request AND context_id=p_context;
 IF NOT FOUND OR admission.receipt_digest IS DISTINCT FROM p_receipt
  OR admission.request_fingerprint IS DISTINCT FROM p_fingerprint
  OR p_input->>'request_id' IS DISTINCT FROM p_request::text
  OR appointment_system.settings_digest(p_input-'turnstile') IS DISTINCT FROM p_fingerprint
 THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
 IF admission.outcome='committed' THEN
  SELECT id INTO existing_id FROM appointment_system.bookings WHERE request_id=p_request;
  RETURN jsonb_build_object('code','existing','booking_id',existing_id);
 END IF;
 IF admission.outcome<>'pending' THEN RETURN jsonb_build_object('code','request_rejected'); END IF;
 -- 3. The request's shape: a page from before the move to format 3 is told to refresh. The page's
 -- language (session 3.4) is one of the document's.
 IF p_input ? 'quote_version' OR p_input ? 'payment_method' THEN reason:='upgrade_required';
 ELSIF jsonb_typeof(p_input->'promise') IS DISTINCT FROM 'string' OR p_input->>'promise' !~ '^[a-f0-9]{64}$'
  OR jsonb_typeof(p_input->'booking_for') IS DISTINCT FROM 'string' OR p_input->>'booking_for' NOT IN ('self','other')
  OR NOT appointment_system.bounded_integer(p_input->'normalization_version',3,3)
  OR appointment_system.booking_language(spec,p_input) IS NULL
 THEN reason:='invalid_details';
 END IF;
 -- 4. The service, then her row, then her current account row (S16: intake_settings, then her row,
 -- as her profile save; S18: from P3 her account row FOR SHARE, so neither a mark nor a connection
 -- changes it before her booking is made). She has at most one waiting or active row (049).
 IF reason IS NULL THEN
  SELECT item INTO service FROM jsonb_array_elements(spec->'services') item WHERE item->>'id'=p_input->>'service_id';
  IF service IS NULL THEN reason:='service_unavailable';
  ELSE
   provider:=service->>'provider_id';
   PERFORM 1 FROM appointment_system.provider_profiles WHERE provider_id=provider FOR SHARE;
   SELECT * INTO her_account FROM appointment_system.provider_payment_accounts
   WHERE provider_id=provider AND state IN ('waiting','active') FOR SHARE;
  END IF;
 END IF;
 -- 5. The promise (S18). NULL covers every switch: hers, the site's payment, the service, her hours.
 -- A direct promise carries the owner's code switch (054), so a flip answers promise_changed here.
 IF reason IS NULL THEN
  promised:=appointment_system.booking_promise(provider,service->>'id');
  IF promised IS NULL THEN reason:='service_unavailable';
  ELSIF appointment_system.settings_digest(promised) IS DISTINCT FROM p_input->>'promise' THEN
   reason:='promise_changed';
   answer:=jsonb_build_object('code',reason,'promise',promised,'promise_digest',appointment_system.settings_digest(promised));
  END IF;
 END IF;
 -- 6. Her route (session 3.2), from the recomputed promise only: the visitor never chooses it (step 3).
 -- Online: her account must be ready (as public_read_provider_ready, 054) and listed in the host's
 -- ready list, matched on all four fields, so a key missing on the host never becomes an order on
 -- another account. The refusal names her, and names her account when it is active and unmarked but
 -- not listed (the web marks it host_keys_missing once the host confirms it has no usable record).
 -- Direct: no account and no ready list; the visitor's phone is required (E3 sends her code to it), and
 -- the promise says how it is checked: a code (switch on, and whenever the promise does not say false)
 -- or Turnstile (switch off).
 IF reason IS NULL THEN
  her_route:=promised->>'payment';
  IF her_route='online' THEN
   listed:=EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(p_expected)='array' THEN p_expected ELSE '[]'::jsonb END) ready(item)
    WHERE ready.item=jsonb_build_object('provider_id',provider,'merchant_id',her_account.merchant_id,'mode',her_account.mode,
     'credential_version',her_account.credential_version));
   IF her_account.state IS DISTINCT FROM 'active' OR her_account.credential_version IS NULL OR her_account.problem IS NOT NULL
    OR NOT coalesce(her_account.mode='test' OR appointment_system.installation_value('environment')='production',false) OR NOT listed THEN
    reason:='payment_not_configured';
    answer:=jsonb_build_object('code',reason,'provider_id',provider)||CASE WHEN her_account.state='active' AND her_account.problem IS NULL AND NOT listed
     THEN jsonb_build_object('account',jsonb_build_object('merchant_id',her_account.merchant_id,'mode',her_account.mode,
      'credential_version',her_account.credential_version)) ELSE '{}'::jsonb END;
   END IF;
  ELSIF her_route='direct' THEN
   visitor_phone:=nullif(p_input->>'phone','');
   IF visitor_phone IS NULL THEN reason:='invalid_details'; END IF;
   -- Her note (S5), copied unchanged into the booking's terms at step 13 (C23).
   her_note:=(SELECT entry.item#>'{payment,direct_note}' FROM jsonb_array_elements(spec->'providers') entry(item) WHERE entry.item->>'id'=provider);
   phone_check:=CASE WHEN promised->'phone_code'='false'::jsonb THEN 'turnstile' ELSE 'code' END;
  ELSE
   reason:='payment_not_configured';
   answer:=jsonb_build_object('code',reason,'provider_id',provider);
  END IF;
 END IF;
 -- 7. The site's options (S3, decision D4).
 IF reason IS NULL THEN
  whom:=p_input->>'booking_for';
  IF whom='other' AND spec#>'{site,booking_for_someone_else}' IS DISTINCT FROM 'true'::jsonb THEN reason:='option_unavailable';
  ELSIF (whom='other' AND p_input->'declaration' IS DISTINCT FROM 'true'::jsonb) OR (whom='self' AND p_input ? 'declaration') THEN
   reason:='invalid_details';
  ELSIF spec#>'{site,birth_details}' IS DISTINCT FROM 'true'::jsonb AND EXISTS(SELECT 1 FROM unnest(ARRAY['birth_date','birth_time','birth_place']) field
   WHERE coalesce(length(p_input->>field),0)>0) THEN reason:='option_unavailable';
  END IF;
 END IF;
 -- 8. The terms. The guard comes before any cast, so a bad value never raises past the admission.
 IF reason IS NULL THEN
  IF NOT appointment_system.bounded_integer(coalesce(p_input->'questions','1'::jsonb),1,10) THEN reason:='invalid_details';
  ELSE
   quantity:=coalesce((p_input->>'questions')::integer,1);
   terms:=appointment_system.booking_terms_v3(spec,service,quantity,promised);
   IF terms IS NULL THEN reason:='invalid_details'; END IF;
  END IF;
 END IF;
 -- 9. The time, from her own hours.
 IF reason IS NULL THEN
  IF coalesce(p_input->>'starts_at','') !~ '(Z|[+-][0-9]{2}:[0-9]{2})$' THEN reason:='invalid_time';
  ELSE
   BEGIN
    starts:=(p_input->>'starts_at')::timestamptz;
    local_day:=(starts AT TIME ZONE(spec->>'timezone'))::date;
   -- An unknown zone name (22023) is a bad time too, so it is refused, never raised past the admission.
   EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow OR invalid_time_zone_displacement_value
    OR invalid_parameter_value THEN reason:='invalid_time'; END;
  END IF;
 END IF;
 IF reason IS NULL THEN
  SELECT * INTO offer FROM appointment_system.resource_schedule_starts(spec,provider,(service->>'duration_minutes')::integer,local_day,instant)
  WHERE starts_at=starts;
  IF NOT FOUND OR NOT isfinite(starts) THEN reason:='time_unavailable'; END IF;
 END IF;
 -- 10. The visitor's details, against what this service requires now (052: the second person too).
 IF reason IS NULL THEN
  reason:=appointment_system.checkout_details_reason(spec,p_input,terms->'required_preparation',instant);
  preparation:=appointment_system.checkout_preparation(spec,terms->'required_preparation',p_input);
 END IF;
 -- 11. Email verification, as 038 (generic; off for Project 005).
 IF reason IS NULL AND spec#>'{booking_verification,email}'='true'::jsonb THEN
  SELECT * INTO grant_row FROM appointment_system.booking_verification_grants
  WHERE digest=p_input->>'verification_grant' AND context_id=p_context AND email=p_input->>'email'
   AND purpose='booking' AND policy_digest=appointment_system.verification_policy(spec)
   AND expires_at>instant AND consumed_request IS NULL AND revoked_at IS NULL;
  IF NOT FOUND THEN reason:='verification_required'; END IF;
 END IF;
 -- 11b. The visitor's phone for a direct booking (E3, C12, C13): the code grant bound to this context and
 -- this exact number, or with the owner's switch off Python's passing Turnstile check.
 IF reason IS NULL AND her_route='direct' THEN
  IF phone_check='code' THEN
   IF NOT EXISTS(SELECT 1 FROM appointment_system.phone_code_grants
    WHERE digest=p_input->>'phone_grant' AND context_id=p_context AND phone=visitor_phone
     AND purpose='direct_booking' AND expires_at>instant AND consumed_request IS NULL AND revoked_at IS NULL)
   THEN reason:='phone_code_required'; END IF;
  ELSIF p_input->'turnstile' IS DISTINCT FROM '"verified"'::jsonb THEN
   reason:=CASE WHEN p_input->'turnstile'='"unavailable"'::jsonb THEN 'turnstile_unavailable' ELSE 'turnstile_required' END;
  END IF;
 END IF;
 IF reason IS NOT NULL THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN coalesce(answer,jsonb_build_object('code',reason));
 END IF;
 -- 12. Capacity, as 038, on her own claims. A direct checkout first takes the lock on the visitor's
 -- number (E3, C24), taken by direct checkouts only and always just before the capacity window, so
 -- two requests for one number queue and the second counts the first's booking.
 IF her_route='direct' THEN PERFORM pg_advisory_xact_lock(hashtextextended('direct-phone:'||visitor_phone,0)); END IF;
 PERFORM appointment_system.lock_capacity_window(offer.occupied_start,offer.occupied_end);
 instant:=clock_timestamp();
 -- Her own notice (session 3.1, D-100): the same effective value the offer above was found with.
 IF offer.starts_at<instant+make_interval(mins=>(appointment_system.provider_timing(spec,provider)->>'notice_minutes')::integer) THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
 END IF;
 -- At most two open direct bookings per number (E3), with any providers: confirmed and not yet ended.
 -- A cancelled or ended booking no longer counts, and online bookings never do.
 IF her_route='direct' AND (SELECT count(*) FROM appointment_system.bookings WHERE phone=visitor_phone
  AND payment_method='direct' AND state='confirmed' AND ends_at>instant)>=2 THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','direct_limit_reached');
 END IF;
 IF spec#>'{booking_verification,email}'='true'::jsonb THEN
  SELECT * INTO grant_row FROM appointment_system.booking_verification_grants
   WHERE digest=p_input->>'verification_grant' AND context_id=p_context AND email=p_input->>'email'
    AND purpose='booking' AND policy_digest=appointment_system.verification_policy(spec)
    AND expires_at>instant AND consumed_request IS NULL AND revoked_at IS NULL FOR UPDATE;
  IF NOT FOUND THEN
   UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
   RETURN jsonb_build_object('code','verification_required');
  END IF;
 END IF;
 -- The code grant, locked (054): the code requests of this context wait on the context row checkout holds.
 IF her_route='direct' AND phone_check='code' THEN
  SELECT * INTO phone_row FROM appointment_system.phone_code_grants
   WHERE digest=p_input->>'phone_grant' AND context_id=p_context AND phone=visitor_phone
    AND purpose='direct_booking' AND expires_at>instant AND consumed_request IS NULL AND revoked_at IS NULL FOR UPDATE;
  IF NOT FOUND THEN
   UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
   RETURN jsonb_build_object('code','phone_code_required');
  END IF;
 END IF;
 PERFORM appointment_system.expire_relevant(offer.occupied_start,offer.occupied_end);
 IF ctx.active_checkout_id IS NOT NULL THEN
  -- Clear only this context's pointer after proving the old order is resolved.
  IF EXISTS(SELECT 1 FROM appointment_system.payment_orders WHERE booking_id=ctx.active_checkout_id AND resolved_at IS NOT NULL)
  THEN UPDATE appointment_system.checkout_contexts SET active_checkout_id=NULL WHERE id=p_context;
  ELSE
   UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
   RETURN jsonb_build_object('code','checkout_in_progress');
  END IF;
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE released_at IS NULL AND resource_id=provider
  AND tstzrange(starts_at,ends_at,'[)')&&tstzrange(offer.occupied_start,offer.occupied_end,'[)'))
 THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
 END IF;
 -- 13. The booking and its claim. Online: held for 10 minutes, its order on her own merchant, mode
 -- and version (the row locked at step 4). Direct (C20): confirmed at once, no hold, no order, the
 -- context's checkout pointer left null, her note frozen in its terms (an online booking's terms gain
 -- no key), and the jobs a paid booking gets when its payment is accepted (036:490-496) queued at
 -- once: both acknowledgements (the visitor's only with an email), her Meet, both Sheets rows.
 -- Every booking gets its 8-digit number (052, drawn last: it locks its candidate) and the page's language.
 identifier:=gen_random_uuid();
 number:=appointment_system.new_booking_number();
 BEGIN
  INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,
   amount_paise,currency,starts_at,ends_at,practice_timezone,full_name,email,phone,preparation,
   hold_expires_at,receipt_expires_at,created_at,original_starts_at,activation_epoch,receipt_format,receipt_key_id,
   resource_id,payment_method,booking_for,booking_number,language)
  VALUES(identifier,p_request,p_context,CASE WHEN her_route='direct' THEN 'confirmed' ELSE 'held' END,service->>'id',settings.policy_version,
   CASE WHEN her_route='direct' THEN terms||jsonb_build_object('direct_note',her_note) ELSE terms END,
   (terms->>'amount_paise')::bigint,'INR',offer.starts_at,offer.ends_at,spec->>'timezone',
   p_input->>'full_name',p_input->>'email',nullif(p_input->>'phone',''),preparation,
   CASE WHEN her_route='online' THEN least(offer.starts_at,instant+interval '10 minutes') END,offer.ends_at+interval '24 hours',instant,
   offer.starts_at,ctx.activation_epoch,'v1',p_input#>>'{_receipt,key_id}',provider,her_route,whom,number,
   appointment_system.booking_language(spec,p_input));
  -- The occupied range carries the website's gap before and her own gap after (session 3.1): a
  -- later change of her gap leaves this booking's claim as it was booked.
  INSERT INTO appointment_system.slot_claims(id,booking_id,starts_at,ends_at,resource_id)
  VALUES(gen_random_uuid(),identifier,offer.occupied_start,offer.occupied_end,provider);
  IF her_route='online' THEN
   INSERT INTO appointment_system.payment_orders(booking_id,merchant_id,mode,credential_version)
   VALUES(identifier,her_account.merchant_id,her_account.mode,her_account.credential_version);
  ELSE
   INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision)
   SELECT gen_random_uuid(),identifier,kind,role,1
   FROM (VALUES ('booking_ack','customer'),('booking_ack','client'),('booking_calendar','calendar'),
                ('sheet_booking','client_sheet'),('sheet_booking','agency_sheet')) jobs(kind,role)
   WHERE (kind<>'booking_calendar' OR terms->>'meeting'='google_meet')
    AND (role<>'customer' OR p_input->>'email' IS NOT NULL)
   ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
  END IF;
  IF grant_row.digest IS NOT NULL THEN
   UPDATE appointment_system.booking_verification_grants SET consumed_request=p_request
   WHERE digest=grant_row.digest AND consumed_request IS NULL AND expires_at>clock_timestamp() AND revoked_at IS NULL;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='40001',MESSAGE='verification changed'; END IF;
  END IF;
  -- The code grant is used once, by this booking, in its own transaction (as the email grant above).
  IF phone_row.digest IS NOT NULL THEN
   UPDATE appointment_system.phone_code_grants SET consumed_request=p_request,consumed_at=clock_timestamp()
   WHERE digest=phone_row.digest AND consumed_request IS NULL AND expires_at>clock_timestamp() AND revoked_at IS NULL;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='40001',MESSAGE='verification changed'; END IF;
  END IF;
  IF her_route='online' THEN UPDATE appointment_system.checkout_contexts SET active_checkout_id=identifier WHERE id=p_context; END IF;
  UPDATE appointment_system.checkout_admissions SET outcome='committed' WHERE request_id=p_request;
 EXCEPTION WHEN exclusion_violation THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
 END;
 RETURN jsonb_build_object('code','reserved','booking_id',identifier);
END $_$;

-- 5. The format 3 validator (body of 041:220-286; plan §4.8, §4.15 point 4; R17). Changed from 041, and
-- nothing else: booking_verification.sms is the owner's switch, true or false (041:243 required false
-- until this session); the messages object gains its three required keys: team_copy (boolean; whether the
-- technical team gets an email copy of her notices), daily_limit (1-5000: the daily WhatsApp-and-SMS
-- limit) and code_daily_limit (1-5000: the website's daily code limit). Must agree with
-- BusinessSettings.parse version 3 (settings.py, the same session).
CREATE OR REPLACE FUNCTION appointment_system.validate_business_v3(p_spec jsonb) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE item jsonb; languages text[]; providers text[]:=ARRAY[]::text[]; seen text[]:=ARRAY[]::text[];
BEGIN
 IF octet_length(p_spec::text)>131072 OR NOT appointment_system.bounded_integer(p_spec->'version',3,3)
  OR NOT appointment_system.exact_keys(p_spec-'appointment_changes',ARRAY['version','timezone','languages','provider_word','offer_word',
   'slot_step_minutes','notice_minutes','horizon_days','buffer_before_minutes','buffer_after_minutes','meeting','location',
   'display_duration','booking_verification','required_contacts','email_budget','site','messages','providers','services','offers'])
  OR NOT appointment_system.no_control_characters(p_spec)
  OR (p_spec ? 'appointment_changes' AND (jsonb_typeof(p_spec->'appointment_changes') IS DISTINCT FROM 'string'
      OR p_spec->>'appointment_changes' NOT IN ('legacy_notice','staff_discretion')))
  OR jsonb_typeof(p_spec->'timezone') IS DISTINCT FROM 'string'
  OR NOT appointment_system.bounded_integer(p_spec->'slot_step_minutes',5,120)
  OR (p_spec->>'slot_step_minutes')::integer%5<>0
  OR NOT appointment_system.bounded_integer(p_spec->'notice_minutes',0,10080)
  OR NOT appointment_system.bounded_integer(p_spec->'horizon_days',1,365)
  OR NOT appointment_system.bounded_integer(p_spec->'buffer_before_minutes',0,120)
  OR NOT appointment_system.bounded_integer(p_spec->'buffer_after_minutes',0,120)
  OR jsonb_typeof(p_spec->'display_duration') IS DISTINCT FROM 'boolean'
  OR jsonb_typeof(p_spec->'meeting') IS DISTINCT FROM 'string'
  OR p_spec->>'meeting' NOT IN ('internal','google_meet','in_person')
  OR NOT appointment_system.exact_keys(p_spec->'booking_verification',ARRAY['email','sms'])
  OR jsonb_typeof(p_spec#>'{booking_verification,email}') IS DISTINCT FROM 'boolean'
  OR jsonb_typeof(p_spec#>'{booking_verification,sms}') IS DISTINCT FROM 'boolean'
  OR p_spec->'required_contacts' NOT IN ('[]'::jsonb,'["phone"]'::jsonb,'["email"]'::jsonb,'["email","phone"]'::jsonb,'["phone","email"]'::jsonb)
  OR (p_spec->'required_contacts' @> '["email"]'::jsonb) IS DISTINCT FROM (p_spec#>'{booking_verification,email}'='true'::jsonb)
  OR NOT appointment_system.exact_keys(p_spec->'email_budget',ARRAY['daily','rolling','verification_daily','verification_rolling'])
  OR p_spec->'languages' NOT IN ('["hi"]'::jsonb,'["en"]'::jsonb,'["hi","en"]'::jsonb,'["en","hi"]'::jsonb)
  OR NOT appointment_system.switches_valid(p_spec->'site',ARRAY['online_payment','offers','enquiry','booking_for_someone_else','birth_details'])
  OR NOT appointment_system.exact_keys(p_spec->'messages',ARRAY['channels','grid','team_copy','daily_limit','code_daily_limit'])
  OR NOT appointment_system.switches_valid(p_spec#>'{messages,channels}',ARRAY['whatsapp','sms','email'])
  OR NOT appointment_system.exact_keys(p_spec#>'{messages,grid}',ARRAY['booking_confirmation','booking_new','booking_changed','enquiry_new','enquiry_received'])
  OR jsonb_typeof(p_spec#>'{messages,team_copy}') IS DISTINCT FROM 'boolean'
  OR NOT appointment_system.bounded_integer(p_spec#>'{messages,daily_limit}',1,5000)
  OR NOT appointment_system.bounded_integer(p_spec#>'{messages,code_daily_limit}',1,5000)
  OR jsonb_typeof(p_spec->'providers') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'providers') NOT BETWEEN 1 AND 50
  OR jsonb_typeof(p_spec->'services') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'services') NOT BETWEEN 1 AND 200
  OR jsonb_typeof(p_spec->'offers') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'offers')>50
 THEN RETURN false; END IF;
 IF p_spec->>'meeting'='in_person' THEN
  IF NOT appointment_system.exact_keys(p_spec->'location',ARRAY['name','address','maps_url'])
   OR NOT appointment_system.bounded_text(p_spec#>'{location,name}',1,150)
   OR NOT appointment_system.bounded_text(p_spec#>'{location,address}',1,500)
   OR NOT appointment_system.map_address_valid(p_spec#>'{location,maps_url}')
  THEN RETURN false; END IF;
 ELSIF p_spec->'location'<>'null'::jsonb THEN RETURN false; END IF;
 IF EXISTS(SELECT 1 FROM jsonb_each(p_spec->'email_budget') budget WHERE NOT appointment_system.bounded_integer(budget.value,0,100000))
  OR EXISTS(SELECT 1 FROM jsonb_each(p_spec#>'{messages,grid}') kind WHERE NOT appointment_system.switches_valid(kind.value,ARRAY['whatsapp','sms','email']))
 THEN RETURN false; END IF;
 IF (p_spec#>>'{email_budget,daily}')::integer>(p_spec#>>'{email_budget,rolling}')::integer
  OR (p_spec#>>'{email_budget,verification_daily}')::integer>(p_spec#>>'{email_budget,daily}')::integer
  OR (p_spec#>>'{email_budget,verification_rolling}')::integer>(p_spec#>>'{email_budget,rolling}')::integer
  OR (p_spec#>>'{email_budget,verification_daily}')::integer>(p_spec#>>'{email_budget,verification_rolling}')::integer
 THEN RETURN false; END IF;
 SELECT array_agg(value) INTO languages FROM jsonb_array_elements_text(p_spec->'languages');
 IF NOT appointment_system.language_words(p_spec->'provider_word',languages,40)
  OR NOT appointment_system.language_words(p_spec->'offer_word',languages,40) THEN RETURN false; END IF;
 IF NOT appointment_system.settings_providers_valid(p_spec) OR NOT appointment_system.has_shown_provider(p_spec) THEN RETURN false; END IF;
 SELECT array_agg(entry.value->>'id') INTO providers FROM jsonb_array_elements(p_spec->'providers') entry;
 FOR item IN SELECT value FROM jsonb_array_elements(p_spec->'services') LOOP
  IF NOT appointment_system.settings_service_valid(item,providers,languages) OR item->>'id'=ANY(seen) THEN RETURN false; END IF;
  seen:=array_append(seen,item->>'id');
 END LOOP;
 seen:=ARRAY[]::text[];
 FOR item IN SELECT value FROM jsonb_array_elements(p_spec->'offers') LOOP
  IF NOT appointment_system.settings_offer_valid(item,providers,languages) OR item->>'id'=ANY(seen) THEN RETURN false; END IF;
  seen:=array_append(seen,item->>'id');
 END LOOP;
 RETURN EXISTS(SELECT 1 FROM pg_timezone_names WHERE name=p_spec->>'timezone');
END $$;

-- 6. The staff contact correction (body of 051:194-251; the money session's hand-on point 7, decided yes,
-- C31). Changed from 051 by one check alone: a correction that changes a direct booking's phone takes the
-- `direct-phone:` lock on the new number (050's form, after the context and the booking, before any
-- write) and is refused with direct_limit_reached when that number already has two confirmed, not yet
-- ended direct bookings; staff can still cancel and book again. Nothing is written when it is refused.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_support_change(p_session text, p_client text, p_origin text, p_operation uuid, p_reference uuid, p_revision integer, p_action text, p_reason text, p_payment text, p_email text, p_phone text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $_$
DECLARE actor text;prior appointment_system.receipt_recoveries%ROWTYPE;b appointment_system.bookings%ROWTYPE;context uuid;instant timestamptz;old_snapshot jsonb;snapshot jsonb;new_revision integer; frozen_email_required boolean;
BEGIN
 actor:=appointment_system.studio_calendar_actor(p_session,p_client,p_origin);
 IF actor IS NULL OR actor LIKE 'agency:%' THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 IF p_operation IS NULL OR p_reference IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR p_action IS NULL OR p_action<>'contact_correction' OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]'
 OR (p_payment IS NOT NULL AND p_payment !~ '^pay_[A-Za-z0-9]{1,64}$')
 OR (p_action='contact_correction' AND((p_email IS NOT NULL AND (length(p_email) NOT BETWEEN 3 AND 254 OR p_email ~ '[[:cntrl:]]' OR p_email !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$')) OR p_phone IS NULL OR p_phone !~ '^\+[1-9][0-9]{6,14}$')) THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 SELECT context_id INTO context FROM appointment_system.bookings WHERE request_id=p_reference;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','booking_unavailable');END IF;
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 SELECT * INTO b FROM appointment_system.bookings WHERE request_id=p_reference FOR UPDATE;
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 SELECT * INTO prior FROM appointment_system.receipt_recoveries WHERE operation_id=p_operation;
 IF FOUND THEN
  IF prior.request_id<>p_reference OR prior.actor<>actor OR prior.action<>p_action OR prior.reason<>p_reason OR prior.previous_revision<>p_revision OR prior.verified_payment_id IS DISTINCT FROM p_payment
  OR prior.new_email IS DISTINCT FROM p_email OR prior.new_phone IS DISTINCT FROM p_phone THEN RETURN jsonb_build_object('code','request_conflict');END IF;
  RETURN jsonb_build_object('code','contact_corrected','revision',prior.revision,'operation_id',p_operation,'reference',prior.request_id);
 END IF;
 IF p_action='contact_correction' THEN
  SELECT (specification#>>'{booking_verification,email}')::boolean INTO frozen_email_required
   FROM appointment_system.booking_policies WHERE version=b.policy_version;
  IF frozen_email_required IS NULL OR (frozen_email_required AND p_email IS NULL) THEN RETURN jsonb_build_object('code','invalid_change'); END IF;
 END IF;
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed');END IF;
 instant:=clock_timestamp();
 IF b.state='held' OR (appointment_system.paid_outside(b.payment_method) AND p_payment IS NOT NULL) OR (b.payment_method='online' AND (p_payment IS NULL OR NOT EXISTS(SELECT 1 FROM appointment_system.payment_observations o JOIN appointment_system.payment_orders p ON p.booking_id=o.booking_id
 WHERE o.booking_id=b.id AND o.payment_id=p_payment AND o.merchant_id=p.merchant_id AND o.mode=p.mode AND o.provider_order_id=p.provider_order_id
 AND o.currency=b.currency AND o.amount_paise>0 AND(o.captured OR o.refunded_paise>0)))) THEN RETURN jsonb_build_object('code','support_verification_unavailable');END IF;
 IF (SELECT count(*) FROM appointment_system.receipt_recoveries WHERE request_id=b.request_id AND created_at>instant-interval '1 hour')>=3 THEN RETURN jsonb_build_object('code','support_wait');END IF;
 IF p_action='contact_correction' AND(b.state<>'confirmed' OR b.starts_at<=instant OR (b.email IS NOT DISTINCT FROM p_email AND b.phone IS NOT DISTINCT FROM p_phone)) THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 -- E3 (C31): the new number of a direct booking keeps at most two open direct bookings, as at checkout.
 IF p_action='contact_correction' AND b.payment_method='direct' AND b.phone IS DISTINCT FROM p_phone THEN
  PERFORM pg_advisory_xact_lock(hashtextextended('direct-phone:'||p_phone,0));
  IF (SELECT count(*) FROM appointment_system.bookings WHERE phone=p_phone AND payment_method='direct' AND state='confirmed'
   AND ends_at>clock_timestamp() AND id<>b.id)>=2 THEN RETURN jsonb_build_object('code','direct_limit_reached'); END IF;
 END IF;
 new_revision:=b.revision+CASE WHEN p_action='contact_correction' THEN 1 ELSE 0 END;
 UPDATE appointment_system.receipt_recoveries SET superseded_at=instant WHERE request_id=b.request_id AND superseded_at IS NULL;
 INSERT INTO appointment_system.receipt_recoveries(operation_id,request_id,action,actor,reason,verified_payment_id,previous_revision,revision,previous_email,previous_phone,new_email,new_phone,verification_method)
 VALUES(p_operation,b.request_id,p_action,actor,p_reason,p_payment,b.revision,new_revision,CASE WHEN p_action='contact_correction' THEN b.email END,CASE WHEN p_action='contact_correction' THEN b.phone END,p_email,p_phone,CASE WHEN b.payment_method='at_clinic' THEN 'staff_confirmed_clinic_booking' WHEN b.payment_method='direct' THEN 'staff_confirmed_direct_booking' ELSE 'existing_phone_callback' END) RETURNING * INTO prior;
 -- Contact correction revokes the old receipt; lookup reads the corrected phone.
 -- No replacement receipt secret or customer code is issued.
 UPDATE appointment_system.bookings SET receipt_revoked_at=instant WHERE id=b.id;
 IF p_action='contact_correction' THEN
  old_snapshot:=appointment_system.booking_snapshot(b.id);
  UPDATE appointment_system.bookings SET email=p_email,phone=p_phone,revision=new_revision WHERE id=b.id;
  snapshot:=appointment_system.booking_snapshot(b.id);
  IF b.service_snapshot->>'meeting'='google_meet' THEN
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  VALUES(gen_random_uuid(),b.id,'booking_cancelled','calendar',b.revision,old_snapshot) ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
  END IF;
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,kind,role,new_revision,snapshot FROM(VALUES('sheet_booking','client_sheet'),('sheet_booking','agency_sheet'),('booking_calendar','calendar'))jobs(kind,role) WHERE kind<>'booking_calendar' OR b.service_snapshot->>'meeting'='google_meet';
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,'booking_ack',role,new_revision,jsonb_build_object('booking_id',b.id,'reference',b.request_id,'service',b.service_snapshot->>'name','starts_at',b.starts_at,'ends_at',b.ends_at,'amount_paise',b.amount_paise,'currency',b.currency,'change_kind','contact_corrected') FROM(VALUES('customer'),('client'))roles(role) WHERE role<>'customer' OR p_email IS NOT NULL;
 END IF;
 RETURN jsonb_build_object('code','contact_corrected','revision',new_revision,'operation_id',p_operation,'reference',b.request_id);
EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
END $_$;

-- As 042's list: every function of the read, its readiness, checkout and the code lane is revoked from
-- PUBLIC (a re-made one keeps its grants through CREATE OR REPLACE; it is listed again so this file
-- states it too). Only the four code entries are granted, to the web login's group.
DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('public_read_provider_ready','public_read_promise','entry_reserve_checkout_v3','validate_business_v3','entry_studio_support_change',
  'phone_code_digest','lock_phone_code_context','phone_code_refusal','phone_code_waiting',
  'api_phone_code_start','api_phone_code_resend','api_phone_code_check','api_phone_code_key') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
GRANT EXECUTE ON FUNCTION appointment_system.api_phone_code_start(uuid,uuid,text,text,text,text,text,text),
 appointment_system.api_phone_code_resend(uuid,uuid,uuid,text,text,text),
 appointment_system.api_phone_code_check(uuid,uuid,uuid,text,text,text),
 appointment_system.api_phone_code_key(uuid,uuid) TO appointment_system_web_access;

-- S16: her readiness and the direct promise changed, so the read is recomputed last (a direct astrologer
-- whose Meet can be made now reads bookable). Without a saved format 3 document nothing is stored.
SELECT appointment_system.refresh_public_read();
RESET ROLE;
