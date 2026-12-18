-- The owner's sign-in in two steps (Project 005, priority 1 order 4, the sign-in session; plan session 3.5
-- §4.3 (the restore barrier), §4.5-§4.8, §4.11; calls C17-C21, C29, C32; the owner's answer Q2 (a): a 6-digit code
-- from a free authenticator app (RFC 6238) with 10 one-time recovery codes; frozen shapes: the session's
-- interfaces.md §3, §5.2, §5.4, §7, §10.2, §11, with lane A2's notes a2.md for what this file adds inside them).
-- In one migration, for every 2.0 installation (the company area is the team's, C18; versions 1 and 2 of the
-- settings document are untouched, only the company sign-in changes):
--   1. tables: company_credentials gains the set-up state and the password cap (its password may now be empty
--      until a set-up link is finished); control_company_sessions gains a handle, a device label, a source digest
--      and the reason it ended; company_login_attempts gains the purposes of the new steps; new
--      company_second_steps, company_recovery_codes, company_pending_second_steps, company_set_up_links and
--      company_account_events. No foreign key between removable tables (the daily removal pass deletes in any order);
--   2. step 1 (the password) no longer makes a session: entry_company_login_begin is re-made (the pauses count wrong
--      tries; an account in set-up, disabled or switched off by the cap returns no hash), company_login_finish and
--      entry_company_login_finish are dropped, company_login_password makes a pending second step instead; every
--      company session that exists when this file runs is revoked (each was made by a password alone);
--   3. step 2: company_second_step_begin / company_second_step_finish (a code, accepted once per 30-second step, or
--      one recovery code found by its keyed lookup digest);
--   4. re-confirmation and changes: company_credential_begin re-made (live = 001:829-845) and company_credential_finish
--      replaced (live = 001:847-892 + 030's barrier line), company_second_step_pending, company_second_step_confirm;
--   5. the forgotten password (authenticator code and recovery code), the set-up link's five steps, "Your account";
--   6. the team's owner-only steps (provision_company_identity, company_issue_set_up_link, company_reset_second_step,
--      company_record_team_recovery) for tools/setup.py and tools/company_recovery.py;
--   7. control_restore_barrier re-made once (live = 055:983-1092, read with pg_get_functiondef on a database migrated
--      001-058): no sign-in from before a restore can be used again (her lines from 058's tables, his from these).
-- Python makes every secret, token, code and hash (second_step.py, company_auth.py); the database sees keyed
-- digests, sha256 of CSRF values, Argon2id strings and the authenticator secret sealed with its own key. Nothing here
-- adds a timer, a schedule, a due row or a request-limit scope (the owner's database-cost rule, interfaces §0.1):
-- pending steps (5 min), set-up links (24 h), set-up sessions (30 min), recovery proofs (5 min) and pauses are
-- checked when they are used, and old rows leave with the existing daily removal pass (060's privacy re-make).
-- Lock order: 83124/5 shared (the maintenance barrier), the caller check, 83124/4 shared; then the login's digest
-- locks (82176, sorted); then one advisory lock per company identity (hashtextextended(subject,82177)), taken by
-- every function here that changes an identity's sign-in state, before control_authorize's row share locks (as
-- 001's company_credential_finish already did), so two changes of one identity never interleave; then its
-- company_credentials row first. The restore barrier holds 83124/5 and 83124/4 exclusively.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- =====================================================================================================
-- 1. Tables (interfaces §3.1).
-- =====================================================================================================

-- His password may be empty while a set-up link is open (C17: nobody but him ever knows it).
ALTER TABLE appointment_system.company_credentials ALTER COLUMN password_hash DROP NOT NULL;
ALTER TABLE appointment_system.company_credentials DROP CONSTRAINT company_credentials_password_hash_check;
ALTER TABLE appointment_system.company_credentials ADD CONSTRAINT company_credentials_password_hash_check
 CHECK(password_hash IS NULL OR length(password_hash) BETWEEN 90 AND 200);
ALTER TABLE appointment_system.company_credentials
 ADD COLUMN set_up_required boolean NOT NULL DEFAULT false,
 ADD COLUMN password_failures integer NOT NULL DEFAULT 0 CONSTRAINT company_credentials_password_failures_check CHECK(password_failures BETWEEN 0 AND 50),
 ADD COLUMN password_off_at timestamptz;
ALTER TABLE appointment_system.company_credentials ADD CONSTRAINT company_credentials_set_up_check
 CHECK(set_up_required OR password_hash IS NOT NULL);

ALTER TABLE appointment_system.control_company_sessions
 ADD COLUMN handle uuid NOT NULL DEFAULT gen_random_uuid(),
 ADD COLUMN device_label text CONSTRAINT control_company_sessions_device_check CHECK(length(device_label) BETWEEN 1 AND 40 AND device_label !~ '[[:cntrl:]]'),
 ADD COLUMN source_digest text CONSTRAINT control_company_sessions_source_check CHECK(source_digest ~ '^[a-f0-9]{64}$'),
 ADD COLUMN ended_reason text CONSTRAINT control_company_sessions_ended_reason_check CHECK(ended_reason IN ('signed_out','ended_by_owner',
  'others_ended','password_changed','second_step_changed','recovered','reset_by_team','restore'));
ALTER TABLE appointment_system.control_company_sessions ADD CONSTRAINT control_company_sessions_handle_key UNIQUE(handle);
CREATE INDEX company_sessions_subject ON appointment_system.control_company_sessions(subject,created_at);

-- The steps of a sign-in each leave one attempt row (the login audit records it; the pauses count the wrong ones):
-- `sign_in_step` (a second step after the password, bound to the pending step), `recover` (the forgotten password,
-- bound to the recovery code it named), and the two new changes of "Your account".
ALTER TABLE appointment_system.company_login_attempts DROP CONSTRAINT company_login_attempts_purpose_check;
ALTER TABLE appointment_system.company_login_attempts ADD CONSTRAINT company_login_attempts_purpose_check
 CHECK(purpose IN ('login','reauthenticate','password','second_step','recovery_codes','sign_in_step','recover'));

CREATE TABLE appointment_system.company_second_steps(
 subject text PRIMARY KEY CHECK(length(subject) BETWEEN 1 AND 255),
 kind text NOT NULL DEFAULT 'totp' CHECK(kind='totp'),
 secret_sealed text NOT NULL CHECK(length(secret_sealed) BETWEEN 100 AND 8192),
 secret_key_id text NOT NULL CHECK(secret_key_id ~ '^[a-z0-9][a-z0-9_-]{0,31}$'),
 revision bigint NOT NULL DEFAULT 1 CHECK(revision>=1),
 set_up_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 last_step bigint NOT NULL DEFAULT 0 CHECK(last_step>=0),
 failures integer NOT NULL DEFAULT 0 CHECK(failures BETWEEN 0 AND 20),
 off_at timestamptz,
 confirm_again boolean NOT NULL DEFAULT false,
 pending_sealed text CHECK(length(pending_sealed) BETWEEN 100 AND 8192),
 pending_key_id text CHECK(pending_key_id ~ '^[a-z0-9][a-z0-9_-]{0,31}$'),
 pending_until timestamptz,
 pending_session text CHECK(pending_session ~ '^[a-f0-9]{64}$'),
 pending_failures integer NOT NULL DEFAULT 0 CHECK(pending_failures BETWEEN 0 AND 5),
 CONSTRAINT company_second_steps_pending CHECK((pending_sealed IS NULL)=(pending_until IS NULL)
  AND (pending_sealed IS NULL)=(pending_session IS NULL) AND (pending_sealed IS NULL)=(pending_key_id IS NULL)));

CREATE TABLE appointment_system.company_recovery_codes(
 subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 255),
 set_revision integer NOT NULL CHECK(set_revision>=1),
 idx smallint NOT NULL CHECK(idx BETWEEN 1 AND 10),
 lookup_digest text NOT NULL UNIQUE CHECK(lookup_digest ~ '^[a-f0-9]{64}$'),
 lookup_key_id text NOT NULL CHECK(lookup_key_id ~ '^[a-z0-9][a-z0-9_-]{0,31}$'),
 code_hash text NOT NULL CHECK(code_hash ~ '^\$argon2id\$v=19\$m=19456,t=2,p=1\$[A-Za-z0-9+/]{22}\$[A-Za-z0-9+/]{43}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 activated_at timestamptz,
 used_at timestamptz,
 voided_at timestamptz,
 PRIMARY KEY(subject,set_revision,idx),
 CONSTRAINT company_recovery_codes_use CHECK((used_at IS NULL OR activated_at IS NOT NULL) AND (used_at IS NULL OR voided_at IS NULL)));

CREATE TABLE appointment_system.company_pending_second_steps(
 digest text PRIMARY KEY CHECK(digest ~ '^[a-f0-9]{64}$'),
 attempt_id uuid NOT NULL,
 subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 255),
 credential_revision bigint NOT NULL CHECK(credential_revision>=1),
 second_step_revision bigint NOT NULL CHECK(second_step_revision>=0),
 failures integer NOT NULL DEFAULT 0 CHECK(failures BETWEEN 0 AND 5),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 finished_at timestamptz,
 revoked_at timestamptz,
 device_label text CHECK(length(device_label) BETWEEN 1 AND 40 AND device_label !~ '[[:cntrl:]]'),
 source_digest text CHECK(source_digest ~ '^[a-f0-9]{64}$'),
 purpose text NOT NULL DEFAULT 'sign_in' CHECK(purpose IN ('sign_in','recover')),
 CONSTRAINT company_pending_second_steps_life CHECK(expires_at>created_at AND expires_at<=created_at+interval '5 minutes'));
CREATE INDEX company_pending_second_steps_attempt ON appointment_system.company_pending_second_steps(attempt_id);

CREATE TABLE appointment_system.company_set_up_links(
 digest text PRIMARY KEY CHECK(digest ~ '^[a-f0-9]{64}$'),
 subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 255),
 purpose text NOT NULL CHECK(purpose IN ('enrol','reset_second_step','recover')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 opened_at timestamptz,
 setup_digest text UNIQUE CHECK(setup_digest ~ '^[a-f0-9]{64}$'),
 setup_until timestamptz,
 step text NOT NULL DEFAULT 'link' CHECK(step IN ('link','password','second_step','codes','finished')),
 password_hash text CHECK(password_hash ~ '^\$argon2id\$v=19\$m=19456,t=2,p=1\$[A-Za-z0-9+/]{22}\$[A-Za-z0-9+/]{43}$'),
 second_step_sealed text CHECK(length(second_step_sealed) BETWEEN 100 AND 8192),
 confirmed_step bigint CHECK(confirmed_step>=0),
 confirm_failures integer NOT NULL DEFAULT 0 CHECK(confirm_failures BETWEEN 0 AND 5),
 used_at timestamptz,
 revoked_at timestamptz,
 CONSTRAINT company_set_up_links_life CHECK(expires_at>created_at AND expires_at<=created_at+interval '24 hours'),
 CONSTRAINT company_set_up_links_session CHECK((setup_digest IS NULL)=(setup_until IS NULL)));
-- One live link per company identity (a new link revokes the older one first).
CREATE UNIQUE INDEX company_set_up_links_live ON appointment_system.company_set_up_links(subject) WHERE used_at IS NULL AND revoked_at IS NULL;

CREATE TABLE appointment_system.company_account_events(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 subject text CHECK(length(subject) BETWEEN 1 AND 255),
 kind text NOT NULL CHECK(kind IN ('set_up_link_made','set_up_finished','signed_in','wrong_password','wrong_second_step',
  'second_step_failed_after_password','password_changed','password_recovered','password_way_off','password_way_on',
  'second_step_set_up','second_step_changed','second_step_way_off','second_step_reset_by_team','recovery_codes_made',
  'recovery_code_used','session_ended','sessions_ended_others','restore_confirm_again')),
 detail jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(detail)='object'),
 device_label text CHECK(length(device_label) BETWEEN 1 AND 40 AND device_label !~ '[[:cntrl:]]'),
 source_digest text CHECK(source_digest ~ '^[a-f0-9]{64}$'),
 happened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT company_account_events_subject CHECK((subject IS NULL)=(kind='restore_confirm_again')));
CREATE INDEX company_account_events_subject_time ON appointment_system.company_account_events(subject,happened_at);

DO $grants$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['company_second_steps','company_recovery_codes','company_pending_second_steps','company_set_up_links',
  'company_account_events'] LOOP
  EXECUTE format('REVOKE ALL ON appointment_system.%I FROM PUBLIC',t);
  EXECUTE format('GRANT SELECT ON appointment_system.%I TO appointment_system_backup_access',t);
 END LOOP;
END $grants$;

-- After this file no company session made by a password alone exists anywhere (C18).
UPDATE appointment_system.control_company_sessions SET revoked_at=clock_timestamp() WHERE revoked_at IS NULL;

-- =====================================================================================================
-- 2. Owner-only helpers (no grant).
-- =====================================================================================================

CREATE FUNCTION appointment_system.company_hex(p_value text) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(p_value ~ '^[a-f0-9]{64}$',false)
$$;

CREATE FUNCTION appointment_system.company_device_ok(p_device text) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(length(p_device) BETWEEN 1 AND 40 AND p_device !~ '[[:cntrl:]]',false)
$$;

CREATE FUNCTION appointment_system.company_argon2(p_value text) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
 SELECT coalesce(p_value ~ '^\$argon2id\$v=19\$m=19456,t=2,p=1\$[A-Za-z0-9+/]{22}\$[A-Za-z0-9+/]{43}$',false)
$_$;

-- A 30-second step Python matched must lie within two steps of the database's own clock, so a wrong value can
-- never move `last_step` far ahead (its own drift window is one step, second_step.py).
CREATE FUNCTION appointment_system.company_step_sane(p_step bigint) RETURNS boolean
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(abs(p_step-floor(extract(epoch FROM clock_timestamp())/30)::bigint)<=2,false)
$$;

-- The key id inside a sealed envelope ("e1." + JSON, protected_records.py), or NULL when the text is not one.
CREATE FUNCTION appointment_system.company_sealed_key(p_sealed text) RETURNS text
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_key text;
BEGIN
 IF coalesce(length(p_sealed) BETWEEN 100 AND 8192,false) IS NOT TRUE OR left(p_sealed,4)<>'e1.{' THEN RETURN NULL; END IF;
 v_key:=(substr(p_sealed,4)::jsonb)->>'key_id';
 RETURN CASE WHEN v_key ~ '^[a-z0-9][a-z0-9_-]{0,31}$' THEN v_key END;
EXCEPTION WHEN others THEN RETURN NULL;
END $$;

-- A typed recovery code's lookup digests, one per key of the ring (second_step.py `lookups`), or NULL.
CREATE FUNCTION appointment_system.company_lookups(p_lookup text) RETURNS text[]
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_lookup ~ '^[a-f0-9]{64}(,[a-f0-9]{64}){0,7}$' THEN string_to_array(p_lookup,',') END
$$;

CREATE FUNCTION appointment_system.company_account_event(p_subject text,p_kind text,p_detail jsonb,p_device text,p_source text) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 INSERT INTO appointment_system.company_account_events(subject,kind,detail,device_label,source_digest)
 VALUES(p_subject,p_kind,coalesce(p_detail,'{}'::jsonb),
  CASE WHEN appointment_system.company_device_ok(p_device) THEN p_device END,
  CASE WHEN appointment_system.company_hex(p_source) THEN p_source END)
$$;

-- A new company session (8 hours at most, fresh for 10 minutes), only ever after a second step.
CREATE FUNCTION appointment_system.company_new_session(p_subject text,p_token text,p_csrf text,p_revision bigint,p_expires timestamptz,
 p_device text,p_source text) RETURNS timestamptz
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_instant timestamptz:=clock_timestamp(); v_generation uuid;
BEGIN
 SELECT restore_generation INTO v_generation FROM appointment_system.control_product_state WHERE singleton;
 IF v_generation IS NULL OR NOT appointment_system.company_hex(p_token) OR NOT appointment_system.company_hex(p_csrf)
  OR p_expires IS NULL OR p_expires<=v_instant OR p_expires>v_instant+interval '8 hours'
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='company session invalid'; END IF;
 INSERT INTO appointment_system.control_company_sessions(token_hash,subject,csrf_hash,restore_generation,created_at,expires_at,fresh_until,
  credential_revision,last_used_at,device_label,source_digest)
 VALUES(p_token,p_subject,p_csrf,v_generation,v_instant,p_expires,least(p_expires,v_instant+interval '10 minutes'),p_revision,v_instant,
  CASE WHEN appointment_system.company_device_ok(p_device) THEN p_device END,
  CASE WHEN appointment_system.company_hex(p_source) THEN p_source END);
 RETURN p_expires;
END $$;

CREATE FUNCTION appointment_system.company_end_sessions(p_subject text,p_reason text,p_except text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_count integer;
BEGIN
 UPDATE appointment_system.control_company_sessions SET revoked_at=clock_timestamp(),ended_reason=p_reason
 WHERE subject=p_subject AND revoked_at IS NULL AND (p_except IS NULL OR token_hash<>p_except);
 GET DIAGNOSTICS v_count=ROW_COUNT;
 RETURN v_count;
END $$;

-- How long a username or source must wait (seconds), or NULL (interfaces §3.2): 20 attempts from one source in an
-- hour (as before: passwords, re-confirmations, changes and recoveries; a second step after a right password is not
-- a new admission, so a sign-in still counts once); 5 wrong tries for one username from one source in 15 minutes; 30
-- wrong tries for one username from anywhere in 15 minutes. A wrong try is an attempt that was used and did not succeed, except a
-- right password still waiting for its second step (it has a pending row); each wrong second step is its own row.
-- Counted by digest whether or not the username exists; the wait lasts until the oldest counted try leaves the window.
CREATE FUNCTION appointment_system.company_pause(p_username_digest text,p_risk text,p_instant timestamptz) RETURNS integer
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_oldest timestamptz; v_wait numeric:=0;
BEGIN
 SELECT min(r.created_at) INTO v_oldest FROM (SELECT a.created_at FROM appointment_system.company_login_attempts a
  WHERE a.risk_digest=p_risk AND a.created_at>p_instant-interval '1 hour' AND a.purpose<>'sign_in_step'
  ORDER BY a.created_at DESC LIMIT 20) r HAVING count(*)>=20;
 IF v_oldest IS NOT NULL THEN v_wait:=greatest(v_wait,extract(epoch FROM v_oldest+interval '1 hour'-p_instant)); END IF;
 v_oldest:=NULL;
 SELECT min(r.created_at) INTO v_oldest FROM (SELECT a.created_at FROM appointment_system.company_login_attempts a
  WHERE a.username_digest=p_username_digest AND a.risk_digest=p_risk AND a.created_at>p_instant-interval '15 minutes'
   AND a.consumed_at IS NOT NULL AND NOT a.success
   AND NOT EXISTS(SELECT 1 FROM appointment_system.company_pending_second_steps p WHERE p.attempt_id=a.id)
  ORDER BY a.created_at DESC LIMIT 5) r HAVING count(*)>=5;
 IF v_oldest IS NOT NULL THEN v_wait:=greatest(v_wait,extract(epoch FROM v_oldest+interval '15 minutes'-p_instant)); END IF;
 v_oldest:=NULL;
 SELECT min(r.created_at) INTO v_oldest FROM (SELECT a.created_at FROM appointment_system.company_login_attempts a
  WHERE a.username_digest=p_username_digest AND a.created_at>p_instant-interval '15 minutes'
   AND a.consumed_at IS NOT NULL AND NOT a.success
   AND NOT EXISTS(SELECT 1 FROM appointment_system.company_pending_second_steps p WHERE p.attempt_id=a.id)
  ORDER BY a.created_at DESC LIMIT 30) r HAVING count(*)>=30;
 IF v_oldest IS NOT NULL THEN v_wait:=greatest(v_wait,extract(epoch FROM v_oldest+interval '15 minutes'-p_instant)); END IF;
 RETURN CASE WHEN v_wait>0 THEN greatest(1,ceil(v_wait))::integer END;
END $$;

-- One counted try of a second step: its own used attempt row, with the username and source digests of the
-- password that came before (the login audit records it through 001's deferred trigger).
CREATE FUNCTION appointment_system.company_step_try(p_from uuid,p_subject text,p_revision bigint,p_bound text,p_success boolean) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_id uuid:=gen_random_uuid();
BEGIN
 INSERT INTO appointment_system.company_login_attempts(id,subject,credential_revision,risk_digest,username_digest,purpose,bound_token)
 SELECT v_id,p_subject,p_revision,a.risk_digest,a.username_digest,'sign_in_step',p_bound
 FROM appointment_system.company_login_attempts a WHERE a.id=p_from;
 UPDATE appointment_system.company_login_attempts SET consumed_at=clock_timestamp(),success=p_success WHERE id=v_id;
END $$;

-- A wrong code for an enrolled authenticator: one more in a row; the 20th switches it off (interfaces §11).
CREATE FUNCTION appointment_system.company_second_step_wrong(p_subject text,p_detail jsonb,p_device text,p_source text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_row appointment_system.company_second_steps%ROWTYPE; v_instant timestamptz:=clock_timestamp();
BEGIN
 UPDATE appointment_system.company_second_steps SET failures=least(failures+1,20),
  off_at=CASE WHEN off_at IS NULL AND failures+1>=20 THEN v_instant ELSE off_at END
 WHERE subject=p_subject RETURNING * INTO v_row;
 IF NOT FOUND THEN RETURN 0; END IF;
 PERFORM appointment_system.company_account_event(p_subject,'wrong_second_step',p_detail,p_device,p_source);
 IF v_row.off_at=v_instant THEN
  PERFORM appointment_system.company_account_event(p_subject,'second_step_way_off','{}'::jsonb,p_device,p_source);
 END IF;
 RETURN 20-v_row.failures;
END $$;

-- A wrong password for a usable password way: one more in a row; the 50th switches it off (interfaces §11).
CREATE FUNCTION appointment_system.company_password_wrong(p_subject text,p_device text,p_source text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_row appointment_system.company_credentials%ROWTYPE; v_instant timestamptz:=clock_timestamp();
BEGIN
 UPDATE appointment_system.company_credentials SET password_failures=least(password_failures+1,50),
  password_off_at=CASE WHEN password_failures+1>=50 THEN v_instant ELSE password_off_at END
 WHERE subject=p_subject AND enabled AND NOT set_up_required AND password_hash IS NOT NULL AND password_off_at IS NULL
 RETURNING * INTO v_row;
 PERFORM appointment_system.company_account_event(p_subject,'wrong_password','{}'::jsonb,p_device,p_source);
 IF FOUND AND v_row.password_off_at=v_instant THEN
  PERFORM appointment_system.company_account_event(p_subject,'password_way_off','{}'::jsonb,p_device,p_source);
 END IF;
END $$;

-- The usable state of a company identity for a sign-in step.
CREATE FUNCTION appointment_system.company_identity_open(p_subject text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT EXISTS(SELECT 1 FROM appointment_system.control_company_identities WHERE subject=p_subject AND enabled)
$$;

CREATE FUNCTION appointment_system.company_codes_left(p_subject text) RETURNS integer
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT count(*)::integer FROM appointment_system.company_recovery_codes
 WHERE subject=p_subject AND activated_at IS NOT NULL AND used_at IS NULL AND voided_at IS NULL
$$;

-- Ten new codes (pending until activated), checked as a set: positions 1-10, keyed lookups, Argon2id hashes.
CREATE FUNCTION appointment_system.company_store_codes(p_subject text,p_codes jsonb,p_active boolean) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_set integer; v_item jsonb; v_instant timestamptz:=clock_timestamp();
BEGIN
 IF jsonb_typeof(p_codes) IS DISTINCT FROM 'array' OR jsonb_array_length(p_codes)<>10
  OR (SELECT array_agg((i->>'idx') ORDER BY (i->>'idx')) FROM jsonb_array_elements(p_codes) i)
   IS DISTINCT FROM (SELECT array_agg(n::text ORDER BY n::text) FROM generate_series(1,10) n)
 THEN RETURN NULL; END IF;
 FOR v_item IN SELECT * FROM jsonb_array_elements(p_codes) LOOP
  IF jsonb_typeof(v_item) IS DISTINCT FROM 'object' OR (SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(v_item) k)
    IS DISTINCT FROM ARRAY['code_hash','idx','lookup_digest','lookup_key_id']
   OR NOT appointment_system.company_hex(v_item->>'lookup_digest') OR NOT appointment_system.company_argon2(v_item->>'code_hash')
   OR coalesce(v_item->>'lookup_key_id','') !~ '^[a-z0-9][a-z0-9_-]{0,31}$' OR jsonb_typeof(v_item->'idx') IS DISTINCT FROM 'number'
  THEN RETURN NULL; END IF;
 END LOOP;
 SELECT coalesce(max(set_revision),0)+1 INTO v_set FROM appointment_system.company_recovery_codes WHERE subject=p_subject;
 INSERT INTO appointment_system.company_recovery_codes(subject,set_revision,idx,lookup_digest,lookup_key_id,code_hash,created_at,activated_at)
 SELECT p_subject,v_set,(i->>'idx')::smallint,i->>'lookup_digest',i->>'lookup_key_id',i->>'code_hash',v_instant,
  CASE WHEN p_active THEN v_instant END
 FROM jsonb_array_elements(p_codes) i;
 RETURN v_set;
END $$;

-- =====================================================================================================
-- 3. Step 1: the password, then a pending second step (interfaces §3.2).
-- =====================================================================================================

-- Re-made from the live definition (001:2616-2639, live = text): the 20-an-hour source count is kept; the old
-- "5 attempts per username in 15 minutes" becomes the wrong-try pauses of company_pause; an account in set-up or
-- switched off by the cap returns no hash (a disabled one already returned none), so its answer is a wrong password's.
CREATE OR REPLACE FUNCTION appointment_system.entry_company_login_begin(p_username text, p_risk text, p_username_digest text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE credential appointment_system.company_credentials%ROWTYPE; attempt uuid; instant timestamptz:=clock_timestamp(); pause integer;
BEGIN
 IF coalesce(p_username,'') !~ '^[a-z0-9][a-z0-9_.-]{2,63}$'
  OR coalesce(p_risk,'') !~ '^[a-f0-9]{64}$' OR coalesce(p_username_digest,'') !~ '^[a-f0-9]{64}$'
 THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company login rejected'; END IF;
 -- Sorted digest locks serialize admission without locking customer work.
 PERFORM pg_advisory_xact_lock(hashtextextended(digest,82176))
 FROM unnest(ARRAY[p_risk,p_username_digest]) digest ORDER BY digest;
 -- 059: wrong tries pause a username from one source (5) and everywhere (30); a source still waits after 20 attempts.
 pause:=appointment_system.company_pause(p_username_digest,p_risk,instant);
 IF pause IS NOT NULL THEN RETURN jsonb_build_object('code','please_wait','retry_after',pause); END IF;
 SELECT * INTO credential FROM appointment_system.company_credentials WHERE username=p_username AND enabled;
 attempt:=gen_random_uuid();
 INSERT INTO appointment_system.company_login_attempts(id,subject,credential_revision,risk_digest,username_digest)
 VALUES(attempt,credential.subject,credential.credential_revision,p_risk,p_username_digest);
 RETURN jsonb_build_object('attempt_id',attempt,'subject',credential.subject,
  'credential_revision',credential.credential_revision,
  'password_hash',CASE WHEN credential.set_up_required OR credential.password_off_at IS NOT NULL THEN NULL ELSE credential.password_hash END);
END $function$;

-- No session from a password alone (C18): the session functions of step 1 are gone.
DROP FUNCTION appointment_system.company_login_finish(uuid,bigint,boolean,text,text);
DROP FUNCTION appointment_system.entry_company_login_finish(uuid,bigint,boolean,text,text);

-- POST /api/company/login (and its alias): a right password makes a pending second step bound to the attempt, the
-- credential revision and the authenticator's revision; a wrong one counts towards the cap of 50.
CREATE FUNCTION appointment_system.company_login_password(p_attempt uuid,p_revision bigint,p_verified boolean,p_pending text,
 p_device text,p_source text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_subject text; v_credential appointment_system.company_credentials%ROWTYPE; v_attempt appointment_system.company_login_attempts%ROWTYPE;
 v_instant timestamptz:=clock_timestamp(); v_usable boolean; v_step_revision bigint;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_attempt IS NULL OR NOT appointment_system.company_hex(p_pending) OR NOT appointment_system.company_hex(p_source)
  OR (p_device IS NOT NULL AND NOT appointment_system.company_device_ok(p_device))
 THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 SELECT subject INTO v_subject FROM appointment_system.company_login_attempts WHERE id=p_attempt;
 IF v_subject IS NOT NULL THEN
  PERFORM pg_advisory_xact_lock(hashtextextended(v_subject,82177));
  SELECT * INTO v_credential FROM appointment_system.company_credentials WHERE subject=v_subject FOR UPDATE;
 END IF;
 SELECT * INTO v_attempt FROM appointment_system.company_login_attempts WHERE id=p_attempt FOR UPDATE;
 IF NOT FOUND OR v_attempt.purpose<>'login' OR v_attempt.consumed_at IS NOT NULL OR v_attempt.expires_at<=v_instant
 THEN RETURN jsonb_build_object('code','company_login_failed'); END IF;
 UPDATE appointment_system.company_login_attempts SET consumed_at=v_instant WHERE id=p_attempt;
 v_usable:=v_credential.subject IS NOT NULL AND v_credential.enabled AND NOT v_credential.set_up_required
  AND v_credential.password_hash IS NOT NULL AND v_credential.password_off_at IS NULL
  AND appointment_system.company_identity_open(v_credential.subject);
 IF p_verified IS TRUE THEN
  IF v_usable AND p_revision IS NOT DISTINCT FROM v_attempt.credential_revision AND v_credential.credential_revision=p_revision THEN
   UPDATE appointment_system.company_credentials SET password_failures=0 WHERE subject=v_subject;
   SELECT revision INTO v_step_revision FROM appointment_system.company_second_steps WHERE subject=v_subject;
   INSERT INTO appointment_system.company_pending_second_steps(digest,attempt_id,subject,credential_revision,second_step_revision,
    created_at,expires_at,device_label,source_digest)
   VALUES(p_pending,p_attempt,v_subject,p_revision,coalesce(v_step_revision,0),v_instant,v_instant+interval '5 minutes',p_device,p_source);
   RETURN jsonb_build_object('code','second_step_needed','expires_at',v_instant+interval '5 minutes');
  END IF;
  RETURN jsonb_build_object('code','company_login_failed');
 END IF;
 IF v_subject IS NOT NULL THEN PERFORM appointment_system.company_password_wrong(v_subject,p_device,p_source); END IF;
 RETURN jsonb_build_object('code','company_login_failed');
END $$;

-- =====================================================================================================
-- 4. Step 2: a code from the authenticator, or one recovery code (interfaces §3.2, §3.4).
-- =====================================================================================================

-- Read for Python's check: the sealed secret and the last accepted step, or the one candidate recovery code.
CREATE FUNCTION appointment_system.company_second_step_begin(p_pending text,p_kind text,p_lookup text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_pending appointment_system.company_pending_second_steps%ROWTYPE; v_credential appointment_system.company_credentials%ROWTYPE;
 v_step appointment_system.company_second_steps%ROWTYPE; v_code appointment_system.company_recovery_codes%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_kind IS NULL OR p_kind NOT IN ('code','recovery') OR NOT appointment_system.company_hex(p_pending)
 THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 SELECT * INTO v_pending FROM appointment_system.company_pending_second_steps
 WHERE digest=p_pending AND purpose='sign_in' AND finished_at IS NULL AND revoked_at IS NULL AND expires_at>clock_timestamp() AND failures<5;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','sign_in_expired'); END IF;
 SELECT * INTO v_credential FROM appointment_system.company_credentials WHERE subject=v_pending.subject;
 IF NOT v_credential.enabled OR v_credential.set_up_required OR v_credential.credential_revision<>v_pending.credential_revision
  OR NOT appointment_system.company_identity_open(v_pending.subject) THEN RETURN jsonb_build_object('code','sign_in_expired'); END IF;
 SELECT * INTO v_step FROM appointment_system.company_second_steps WHERE subject=v_pending.subject;
 IF NOT FOUND OR v_step.off_at IS NOT NULL THEN RETURN jsonb_build_object('code','second_step_unavailable'); END IF;
 IF v_step.revision<>v_pending.second_step_revision THEN RETURN jsonb_build_object('code','sign_in_expired'); END IF;
 IF p_kind='code' THEN
  RETURN jsonb_build_object('subject',v_pending.subject,'secret_sealed',v_step.secret_sealed,'secret_key_id',v_step.secret_key_id,
   'revision',v_step.revision,'last_step',v_step.last_step);
 END IF;
 IF NOT v_step.confirm_again THEN
  SELECT * INTO v_code FROM appointment_system.company_recovery_codes WHERE subject=v_pending.subject
   AND lookup_digest=ANY(appointment_system.company_lookups(p_lookup)) AND activated_at IS NOT NULL AND used_at IS NULL AND voided_at IS NULL;
 END IF;
 RETURN jsonb_build_object('subject',v_pending.subject,'code_hash',v_code.code_hash,'set_revision',v_code.set_revision,'idx',v_code.idx);
END $$;

-- The check's outcome. A code's step must be newer than `last_step` in the same transaction that makes the session
-- (a code is accepted once, even under a double click); a recovery code is used once. Five wrong second steps end
-- the pending sign-in; twenty in a row (across sign-ins) switch the authenticator off.
CREATE FUNCTION appointment_system.company_second_step_finish(p_pending text,p_kind text,p_step bigint,p_lookup text,p_verified boolean,
 p_token text,p_csrf text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_subject text; v_pending appointment_system.company_pending_second_steps%ROWTYPE; v_credential appointment_system.company_credentials%ROWTYPE;
 v_step appointment_system.company_second_steps%ROWTYPE; v_code appointment_system.company_recovery_codes%ROWTYPE;
 v_instant timestamptz:=clock_timestamp(); v_ok boolean:=false; v_expires timestamptz; v_left integer;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_kind IS NULL OR p_kind NOT IN ('code','recovery') OR NOT appointment_system.company_hex(p_pending)
  OR NOT appointment_system.company_hex(p_token) OR NOT appointment_system.company_hex(p_csrf)
 THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 SELECT subject INTO v_subject FROM appointment_system.company_pending_second_steps WHERE digest=p_pending AND purpose='sign_in';
 IF v_subject IS NULL THEN RETURN jsonb_build_object('code','sign_in_expired'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(v_subject,82177));
 SELECT * INTO v_credential FROM appointment_system.company_credentials WHERE subject=v_subject FOR SHARE;
 SELECT * INTO v_step FROM appointment_system.company_second_steps WHERE subject=v_subject FOR UPDATE;
 SELECT * INTO v_pending FROM appointment_system.company_pending_second_steps WHERE digest=p_pending FOR UPDATE;
 IF v_pending.finished_at IS NOT NULL OR v_pending.revoked_at IS NOT NULL OR v_pending.expires_at<=v_instant OR v_pending.failures>=5
  OR NOT v_credential.enabled OR v_credential.set_up_required OR v_credential.credential_revision<>v_pending.credential_revision
  OR NOT appointment_system.company_identity_open(v_subject) THEN RETURN jsonb_build_object('code','sign_in_expired'); END IF;
 IF v_step.subject IS NULL OR v_step.off_at IS NOT NULL THEN RETURN jsonb_build_object('code','second_step_unavailable'); END IF;
 IF v_step.revision<>v_pending.second_step_revision THEN RETURN jsonb_build_object('code','sign_in_expired'); END IF;
 IF p_kind='code' THEN
  v_ok:=p_verified IS TRUE AND p_step IS NOT NULL AND p_step>v_step.last_step AND appointment_system.company_step_sane(p_step);
 ELSIF NOT v_step.confirm_again THEN
  -- After a restore a recovery code is refused: the next sign-in must use the authenticator (C29).
  SELECT * INTO v_code FROM appointment_system.company_recovery_codes WHERE subject=v_subject
   AND lookup_digest=ANY(appointment_system.company_lookups(p_lookup)) AND activated_at IS NOT NULL AND used_at IS NULL AND voided_at IS NULL
  FOR UPDATE;
  v_ok:=p_verified IS TRUE AND v_code.subject IS NOT NULL;
 END IF;
 PERFORM appointment_system.company_step_try(v_pending.attempt_id,v_subject,v_pending.credential_revision,p_pending,v_ok);
 IF v_ok THEN
  IF p_kind='code' THEN
   UPDATE appointment_system.company_second_steps SET last_step=p_step,failures=0,confirm_again=false WHERE subject=v_subject;
  ELSE
   UPDATE appointment_system.company_recovery_codes SET used_at=v_instant
   WHERE subject=v_code.subject AND set_revision=v_code.set_revision AND idx=v_code.idx;
   UPDATE appointment_system.company_second_steps SET failures=0 WHERE subject=v_subject;
  END IF;
  UPDATE appointment_system.company_pending_second_steps SET finished_at=v_instant WHERE digest=p_pending;
  UPDATE appointment_system.company_login_attempts SET success=true WHERE id=v_pending.attempt_id;
  v_expires:=appointment_system.company_new_session(v_subject,p_token,p_csrf,v_credential.credential_revision,v_instant+interval '8 hours',
   v_pending.device_label,v_pending.source_digest);
  PERFORM appointment_system.company_account_event(v_subject,'signed_in',jsonb_build_object('method',p_kind),v_pending.device_label,v_pending.source_digest);
  IF p_kind='recovery' THEN
   PERFORM appointment_system.company_account_event(v_subject,'recovery_code_used',
    jsonb_build_object('idx',v_code.idx,'left',appointment_system.company_codes_left(v_subject)),v_pending.device_label,v_pending.source_digest);
  END IF;
  RETURN jsonb_build_object('code','signed_in','expires_at',v_expires);
 END IF;
 UPDATE appointment_system.company_pending_second_steps SET failures=failures+1,
  revoked_at=CASE WHEN failures+1>=5 THEN v_instant ELSE revoked_at END
 WHERE digest=p_pending RETURNING * INTO v_pending;
 -- A wrong code is a guess of the authenticator (its cap of 20); a wrong recovery code counts only here and in the pauses.
 IF p_kind='code' THEN
  PERFORM appointment_system.company_second_step_wrong(v_subject,jsonb_build_object('method','code'),v_pending.device_label,v_pending.source_digest);
 ELSE
  PERFORM appointment_system.company_account_event(v_subject,'wrong_second_step',jsonb_build_object('method','recovery'),
   v_pending.device_label,v_pending.source_digest);
 END IF;
 IF v_pending.failures>=5 THEN
  PERFORM appointment_system.company_account_event(v_subject,'second_step_failed_after_password','{}'::jsonb,v_pending.device_label,v_pending.source_digest);
 END IF;
 v_left:=5-v_pending.failures;
 RETURN jsonb_build_object('code','second_step_failed','tries_left',v_left);
END $$;

-- =====================================================================================================
-- 5. Re-confirmation and changes (interfaces §3.3).
-- =====================================================================================================

-- Re-made from the live definition (001:829-845, live = text): four actions instead of two; the answer also names
-- the authenticator's sealed secret, its revision and last step, and the username (Python's password rule needs it);
-- `reauthenticate` is a code alone, so it carries no password hash. An identity without a usable authenticator
-- answers `second_step_unavailable` before any attempt is made.
CREATE OR REPLACE FUNCTION appointment_system.company_credential_begin(p_token text, p_csrf text, p_risk text, p_action text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE principal text; account text; attempt jsonb; second_step appointment_system.company_second_steps%ROWTYPE;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 IF p_action IS NULL OR p_action NOT IN ('reauthenticate','password','second_step','recovery_codes') THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid credential action'; END IF;
 principal:=appointment_system.control_authorize(p_token,'service_controller',p_csrf,false);
 SELECT * INTO second_step FROM appointment_system.company_second_steps WHERE subject=principal;
 IF NOT FOUND OR second_step.off_at IS NOT NULL THEN RETURN jsonb_build_object('code','second_step_unavailable'); END IF;
 SELECT username INTO account FROM appointment_system.company_credentials WHERE subject=principal AND enabled;
 attempt:=appointment_system.company_login_begin(account,p_risk,encode(sha256(convert_to(account,'UTF8')),'hex'));
 IF attempt ? 'attempt_id' THEN
  UPDATE appointment_system.company_login_attempts SET purpose=p_action,bound_token=p_token
   WHERE id=(attempt->>'attempt_id')::uuid;
  attempt:=attempt||jsonb_build_object('username',account,'secret_sealed',second_step.secret_sealed,'secret_key_id',second_step.secret_key_id,
   'revision',second_step.revision,'last_step',second_step.last_step);
  IF p_action='reauthenticate' THEN attempt:=attempt||jsonb_build_object('password_hash',NULL); END IF;
 END IF;
 RETURN attempt;
END $function$;

DROP FUNCTION appointment_system.company_credential_finish(text,text,uuid,bigint,boolean,text,text,text,text);

-- Replaces 001:847-892 (+ 030's barrier line, kept): `reauthenticate` (a code) → a fresh session replacing this one
-- (expiry unchanged); `password` (password + code, {hash}) → every session ended, a new session; `second_step`
-- (password + code, {pending_sealed, key_id}) → the new secret waits 10 minutes for its own code; `recovery_codes`
-- (password + code, {codes}) → the new set active, the old one void. A wrong password counts towards the password
-- cap, a wrong code towards the authenticator's; a code's step is accepted once.
CREATE FUNCTION appointment_system.company_credential_finish(p_token text,p_csrf text,p_attempt uuid,p_revision bigint,p_password_ok boolean,
 p_step bigint,p_action text,p_change jsonb,p_new_token text,p_new_csrf text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE principal text; v_attempt appointment_system.company_login_attempts%ROWTYPE; v_credential appointment_system.company_credentials%ROWTYPE;
 v_step appointment_system.company_second_steps%ROWTYPE; v_session appointment_system.control_company_sessions%ROWTYPE;
 v_instant timestamptz:=clock_timestamp(); v_password boolean; v_password_good boolean; v_code_good boolean; v_left integer;
 v_expires timestamptz; v_revision bigint; v_was_off boolean; v_set integer;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_action IS NULL OR p_action NOT IN ('reauthenticate','password','second_step','recovery_codes') THEN
  RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 SELECT subject INTO principal FROM appointment_system.control_company_sessions WHERE token_hash=p_token;
 IF principal IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company session rejected'; END IF;
 -- Serialize credential upgrades for one principal before taking shared authority locks.
 PERFORM pg_advisory_xact_lock(hashtextextended(principal,82177));
 principal:=appointment_system.control_authorize(p_token,'service_controller',p_csrf,false);
 SELECT * INTO v_session FROM appointment_system.control_company_sessions WHERE token_hash=p_token;
 SELECT * INTO v_credential FROM appointment_system.company_credentials WHERE subject=principal AND enabled FOR UPDATE;
 SELECT * INTO v_attempt FROM appointment_system.company_login_attempts WHERE id=p_attempt FOR UPDATE;
 IF NOT FOUND OR v_attempt.consumed_at IS NOT NULL OR v_attempt.expires_at<=v_instant
  OR v_attempt.subject IS DISTINCT FROM principal OR v_attempt.bound_token IS DISTINCT FROM p_token
  OR v_attempt.purpose IS DISTINCT FROM p_action THEN RETURN jsonb_build_object('code','company_login_failed'); END IF;
 UPDATE appointment_system.company_login_attempts SET consumed_at=v_instant WHERE id=p_attempt;
 IF v_credential.credential_revision IS DISTINCT FROM p_revision OR v_attempt.credential_revision IS DISTINCT FROM p_revision THEN
  RETURN jsonb_build_object('code','company_login_failed'); END IF;
 SELECT * INTO v_step FROM appointment_system.company_second_steps WHERE subject=principal FOR UPDATE;
 IF NOT FOUND OR v_step.off_at IS NOT NULL THEN RETURN jsonb_build_object('code','second_step_unavailable'); END IF;
 v_password:=p_action<>'reauthenticate';
 v_password_good:=NOT v_password OR (p_password_ok IS TRUE AND v_credential.password_hash IS NOT NULL
  AND v_credential.password_off_at IS NULL AND NOT v_credential.set_up_required);
 v_code_good:=p_step IS NOT NULL AND p_step>v_step.last_step AND appointment_system.company_step_sane(p_step);
 IF v_password AND NOT v_password_good THEN
  PERFORM appointment_system.company_password_wrong(principal,v_session.device_label,v_attempt.risk_digest);
 ELSIF v_password THEN
  UPDATE appointment_system.company_credentials SET password_failures=0 WHERE subject=principal;
 END IF;
 IF NOT v_code_good THEN
  v_left:=appointment_system.company_second_step_wrong(principal,jsonb_build_object('method','code','action',p_action),
   v_session.device_label,v_attempt.risk_digest);
 END IF;
 IF NOT v_password_good THEN RETURN jsonb_build_object('code','company_login_failed'); END IF;
 IF NOT v_code_good THEN RETURN jsonb_build_object('code','second_step_failed','tries_left',greatest(v_left,0)); END IF;
 -- Validate the change before anything is kept (a malformed change is Python's mistake, never a wrong try).
 IF p_action IN ('reauthenticate','password') AND (NOT appointment_system.company_hex(p_new_token) OR NOT appointment_system.company_hex(p_new_csrf))
  OR p_action='password' AND NOT appointment_system.company_argon2(p_change->>'hash')
  OR p_action='second_step' AND (appointment_system.company_sealed_key(p_change->>'pending_sealed') IS NULL
   OR appointment_system.company_sealed_key(p_change->>'pending_sealed') IS DISTINCT FROM p_change->>'key_id')
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid credential change'; END IF;
 UPDATE appointment_system.company_second_steps SET last_step=p_step,failures=0,confirm_again=false WHERE subject=principal;
 UPDATE appointment_system.company_login_attempts SET success=true WHERE id=p_attempt;
 IF p_action='reauthenticate' THEN
  UPDATE appointment_system.control_company_sessions SET revoked_at=v_instant WHERE token_hash=p_token;
  v_expires:=appointment_system.company_new_session(principal,p_new_token,p_new_csrf,v_credential.credential_revision,v_session.expires_at,
   v_session.device_label,v_session.source_digest);
  RETURN jsonb_build_object('code','confirmed','expires_at',v_expires);
 ELSIF p_action='password' THEN
  v_was_off:=v_credential.password_off_at IS NOT NULL;
  UPDATE appointment_system.company_credentials SET password_hash=p_change->>'hash',credential_revision=credential_revision+1,changed_at=v_instant,
   password_failures=0,password_off_at=NULL WHERE subject=principal RETURNING credential_revision INTO v_revision;
  PERFORM appointment_system.company_end_sessions(principal,'password_changed',NULL);
  v_expires:=appointment_system.company_new_session(principal,p_new_token,p_new_csrf,v_revision,v_instant+interval '8 hours',
   v_session.device_label,v_session.source_digest);
  PERFORM appointment_system.company_account_event(principal,'password_changed','{}'::jsonb,v_session.device_label,v_session.source_digest);
  RETURN jsonb_build_object('code','changed','expires_at',v_expires);
 ELSIF p_action='second_step' THEN
  UPDATE appointment_system.company_second_steps SET pending_sealed=p_change->>'pending_sealed',pending_key_id=p_change->>'key_id',
   pending_until=v_instant+interval '10 minutes',pending_session=p_token,pending_failures=0 WHERE subject=principal;
  UPDATE appointment_system.control_company_sessions SET fresh_until=greatest(fresh_until,least(expires_at,v_instant+interval '10 minutes'))
  WHERE token_hash=p_token;
  RETURN jsonb_build_object('code','confirmed','expires_at',v_instant+interval '10 minutes','revision',v_step.revision+1);
 END IF;
 -- recovery_codes: the old set is void, the new one active at once.
 UPDATE appointment_system.company_recovery_codes SET voided_at=v_instant WHERE subject=principal AND used_at IS NULL AND voided_at IS NULL;
 v_set:=appointment_system.company_store_codes(principal,p_change->'codes',true);
 IF v_set IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid credential change'; END IF;
 UPDATE appointment_system.control_company_sessions SET fresh_until=greatest(fresh_until,least(expires_at,v_instant+interval '10 minutes'))
 WHERE token_hash=p_token;
 PERFORM appointment_system.company_account_event(principal,'recovery_codes_made',jsonb_build_object('by','owner'),
  v_session.device_label,v_session.source_digest);
 RETURN jsonb_build_object('code','changed');
END $_$;

-- For /second-step/confirm: the new secret waiting for its own code (Python checks the code against it).
CREATE FUNCTION appointment_system.company_second_step_pending(p_token text,p_csrf text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE principal text; v_step appointment_system.company_second_steps%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 principal:=appointment_system.control_authorize(p_token,'service_controller',p_csrf,false);
 SELECT * INTO v_step FROM appointment_system.company_second_steps WHERE subject=principal;
 IF NOT FOUND OR v_step.pending_sealed IS NULL OR v_step.pending_until<=clock_timestamp() OR v_step.pending_session IS DISTINCT FROM p_token
  OR v_step.pending_failures>=5 OR v_step.off_at IS NOT NULL THEN RETURN jsonb_build_object('code','change_expired'); END IF;
 RETURN jsonb_build_object('subject',principal,'revision',v_step.revision+1,'pending_sealed',v_step.pending_sealed);
END $$;

-- The new secret becomes the second step once a code from it is right: every session ends, a new one is made.
CREATE FUNCTION appointment_system.company_second_step_confirm(p_token text,p_csrf text,p_step bigint,p_new_token text,p_new_csrf text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE principal text; v_step appointment_system.company_second_steps%ROWTYPE; v_session appointment_system.control_company_sessions%ROWTYPE;
 v_credential appointment_system.company_credentials%ROWTYPE; v_instant timestamptz:=clock_timestamp(); v_expires timestamptz;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.company_hex(p_new_token) OR NOT appointment_system.company_hex(p_new_csrf) THEN
  RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 SELECT subject INTO principal FROM appointment_system.control_company_sessions WHERE token_hash=p_token;
 IF principal IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company session rejected'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(principal,82177));
 principal:=appointment_system.control_authorize(p_token,'service_controller',p_csrf,false);
 SELECT * INTO v_session FROM appointment_system.control_company_sessions WHERE token_hash=p_token;
 SELECT * INTO v_credential FROM appointment_system.company_credentials WHERE subject=principal FOR SHARE;
 SELECT * INTO v_step FROM appointment_system.company_second_steps WHERE subject=principal FOR UPDATE;
 IF NOT FOUND OR v_step.pending_sealed IS NULL OR v_step.pending_until<=v_instant OR v_step.pending_session IS DISTINCT FROM p_token
  OR v_step.pending_failures>=5 OR v_step.off_at IS NOT NULL THEN RETURN jsonb_build_object('code','change_expired'); END IF;
 IF p_step IS NULL OR NOT appointment_system.company_step_sane(p_step) THEN
  UPDATE appointment_system.company_second_steps SET pending_failures=pending_failures+1 WHERE subject=principal RETURNING * INTO v_step;
  IF v_step.pending_failures>=5 THEN
   UPDATE appointment_system.company_second_steps SET pending_sealed=NULL,pending_key_id=NULL,pending_until=NULL,pending_session=NULL
   WHERE subject=principal;
  END IF;
  RETURN jsonb_build_object('code','second_step_failed','tries_left',5-v_step.pending_failures);
 END IF;
 UPDATE appointment_system.company_second_steps SET secret_sealed=pending_sealed,secret_key_id=pending_key_id,revision=revision+1,
  set_up_at=v_instant,last_step=p_step,failures=0,confirm_again=false,pending_sealed=NULL,pending_key_id=NULL,pending_until=NULL,
  pending_session=NULL,pending_failures=0 WHERE subject=principal;
 PERFORM appointment_system.company_end_sessions(principal,'second_step_changed',NULL);
 v_expires:=appointment_system.company_new_session(principal,p_new_token,p_new_csrf,v_credential.credential_revision,v_instant+interval '8 hours',
  v_session.device_label,v_session.source_digest);
 PERFORM appointment_system.company_account_event(principal,'second_step_changed','{}'::jsonb,v_session.device_label,v_session.source_digest);
 RETURN jsonb_build_object('code','changed','expires_at',v_expires);
END $$;

-- =====================================================================================================
-- 6. The forgotten password: an authenticator code AND one recovery code (interfaces §3.5; C20).
-- =====================================================================================================

-- The pauses of §3.2 apply (the same admission as the password). The attempt is bound to the recovery code it
-- named (its lookup digest, or a value that matches none), so the check can use exactly that one.
CREATE FUNCTION appointment_system.company_recover_begin(p_username text,p_username_digest text,p_source text,p_lookup text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_attempt jsonb; v_subject text; v_credential appointment_system.company_credentials%ROWTYPE; v_step appointment_system.company_second_steps%ROWTYPE;
 v_code appointment_system.company_recovery_codes%ROWTYPE; v_usable boolean:=false;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 v_attempt:=appointment_system.entry_company_login_begin(p_username,p_source,p_username_digest);
 IF NOT v_attempt ? 'attempt_id' THEN RETURN v_attempt; END IF;
 v_subject:=v_attempt->>'subject';
 IF v_subject IS NOT NULL THEN
  SELECT * INTO v_credential FROM appointment_system.company_credentials WHERE subject=v_subject;
  SELECT * INTO v_step FROM appointment_system.company_second_steps WHERE subject=v_subject;
  v_usable:=v_credential.enabled AND NOT v_credential.set_up_required AND appointment_system.company_identity_open(v_subject)
   AND v_step.subject IS NOT NULL AND v_step.off_at IS NULL AND NOT v_step.confirm_again;
  IF v_usable THEN
   SELECT * INTO v_code FROM appointment_system.company_recovery_codes WHERE subject=v_subject
    AND lookup_digest=ANY(appointment_system.company_lookups(p_lookup)) AND activated_at IS NOT NULL AND used_at IS NULL AND voided_at IS NULL;
  END IF;
 END IF;
 UPDATE appointment_system.company_login_attempts SET purpose='recover',
  bound_token=coalesce(v_code.lookup_digest,encode(sha256(convert_to('no-recovery-code:'||(v_attempt->>'attempt_id'),'UTF8')),'hex'))
 WHERE id=(v_attempt->>'attempt_id')::uuid;
 RETURN jsonb_build_object('attempt_id',v_attempt->'attempt_id','subject',CASE WHEN v_usable THEN v_subject END,
  'secret_sealed',CASE WHEN v_usable THEN v_step.secret_sealed END,'secret_key_id',CASE WHEN v_usable THEN v_step.secret_key_id END,
  'revision',CASE WHEN v_usable THEN v_step.revision END,'last_step',CASE WHEN v_usable THEN v_step.last_step END,
  'code_hash',v_code.code_hash,'set_revision',v_code.set_revision,'idx',v_code.idx);
END $$;

-- Both parts right → a recovery proof bound to the recover cookie (5 minutes, once); one answer for every wrong part.
CREATE FUNCTION appointment_system.company_recover_check(p_attempt uuid,p_step bigint,p_code_ok boolean,p_recovery_ok boolean,p_recover text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_subject text; v_attempt appointment_system.company_login_attempts%ROWTYPE; v_credential appointment_system.company_credentials%ROWTYPE;
 v_step appointment_system.company_second_steps%ROWTYPE; v_code appointment_system.company_recovery_codes%ROWTYPE;
 v_instant timestamptz:=clock_timestamp(); v_usable boolean:=false; v_code_good boolean; v_recovery_good boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_attempt IS NULL OR NOT appointment_system.company_hex(p_recover) THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 SELECT subject INTO v_subject FROM appointment_system.company_login_attempts WHERE id=p_attempt;
 IF v_subject IS NOT NULL THEN
  PERFORM pg_advisory_xact_lock(hashtextextended(v_subject,82177));
  SELECT * INTO v_credential FROM appointment_system.company_credentials WHERE subject=v_subject FOR UPDATE;
 END IF;
 SELECT * INTO v_attempt FROM appointment_system.company_login_attempts WHERE id=p_attempt FOR UPDATE;
 IF NOT FOUND OR v_attempt.purpose<>'recover' OR v_attempt.consumed_at IS NOT NULL OR v_attempt.expires_at<=v_instant
 THEN RETURN jsonb_build_object('code','recovery_failed'); END IF;
 UPDATE appointment_system.company_login_attempts SET consumed_at=v_instant WHERE id=p_attempt;
 IF v_subject IS NOT NULL THEN
  SELECT * INTO v_step FROM appointment_system.company_second_steps WHERE subject=v_subject FOR UPDATE;
  v_usable:=v_credential.enabled AND NOT v_credential.set_up_required AND v_credential.credential_revision=v_attempt.credential_revision
   AND appointment_system.company_identity_open(v_subject) AND v_step.subject IS NOT NULL AND v_step.off_at IS NULL AND NOT v_step.confirm_again;
 END IF;
 IF NOT v_usable THEN RETURN jsonb_build_object('code','recovery_failed'); END IF;
 SELECT * INTO v_code FROM appointment_system.company_recovery_codes WHERE subject=v_subject AND lookup_digest=v_attempt.bound_token
  AND activated_at IS NOT NULL AND used_at IS NULL AND voided_at IS NULL FOR UPDATE;
 v_code_good:=p_code_ok IS TRUE AND p_step IS NOT NULL AND p_step>v_step.last_step AND appointment_system.company_step_sane(p_step);
 v_recovery_good:=p_recovery_ok IS TRUE AND v_code.subject IS NOT NULL;
 -- A wrong code counts towards the authenticator's cap of 20 only beside a right recovery code: a stranger who knows
 -- the username alone must never be able to switch the authenticator off (and with it both ways in, C5). Without a
 -- right recovery code the answer is the same whether the code was right or wrong, so the code cannot be guessed here.
 IF NOT v_code_good AND v_recovery_good THEN
  PERFORM appointment_system.company_second_step_wrong(v_subject,jsonb_build_object('method','code','action','recover'),NULL,v_attempt.risk_digest);
 END IF;
 IF NOT (v_code_good AND v_recovery_good) THEN RETURN jsonb_build_object('code','recovery_failed'); END IF;
 UPDATE appointment_system.company_second_steps SET last_step=p_step,failures=0 WHERE subject=v_subject;
 UPDATE appointment_system.company_recovery_codes SET used_at=v_instant
 WHERE subject=v_code.subject AND set_revision=v_code.set_revision AND idx=v_code.idx;
 UPDATE appointment_system.company_login_attempts SET success=true WHERE id=p_attempt;
 INSERT INTO appointment_system.company_pending_second_steps(digest,attempt_id,subject,credential_revision,second_step_revision,created_at,
  expires_at,source_digest,purpose)
 VALUES(p_recover,p_attempt,v_subject,v_credential.credential_revision,v_step.revision,v_instant,v_instant+interval '5 minutes',
  v_attempt.risk_digest,'recover');
 PERFORM appointment_system.company_account_event(v_subject,'recovery_code_used',
  jsonb_build_object('idx',v_code.idx,'left',appointment_system.company_codes_left(v_subject),'by','recover'),NULL,v_attempt.risk_digest);
 RETURN jsonb_build_object('code','recovery_ok');
END $$;

-- For Python's password rule on /recover/password (his username), or `recovery_expired`.
CREATE FUNCTION appointment_system.company_recover_state(p_recover text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_pending appointment_system.company_pending_second_steps%ROWTYPE; v_username text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO v_pending FROM appointment_system.company_pending_second_steps WHERE digest=p_recover AND purpose='recover'
  AND finished_at IS NULL AND revoked_at IS NULL AND expires_at>clock_timestamp();
 IF NOT FOUND THEN RETURN jsonb_build_object('code','recovery_expired'); END IF;
 SELECT username INTO v_username FROM appointment_system.company_credentials WHERE subject=v_pending.subject AND enabled
  AND credential_revision=v_pending.credential_revision AND NOT set_up_required;
 IF v_username IS NULL THEN RETURN jsonb_build_object('code','recovery_expired'); END IF;
 RETURN jsonb_build_object('code','recovery_open','username',v_username);
END $$;

CREATE FUNCTION appointment_system.company_recover_password(p_recover text,p_hash text,p_token text,p_csrf text,p_device text DEFAULT NULL)
 RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_subject text; v_pending appointment_system.company_pending_second_steps%ROWTYPE; v_credential appointment_system.company_credentials%ROWTYPE;
 v_instant timestamptz:=clock_timestamp(); v_revision bigint; v_expires timestamptz;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.company_hex(p_recover) OR NOT appointment_system.company_argon2(p_hash)
  OR NOT appointment_system.company_hex(p_token) OR NOT appointment_system.company_hex(p_csrf)
 THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 SELECT subject INTO v_subject FROM appointment_system.company_pending_second_steps WHERE digest=p_recover AND purpose='recover';
 IF v_subject IS NULL THEN RETURN jsonb_build_object('code','recovery_expired'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(v_subject,82177));
 SELECT * INTO v_credential FROM appointment_system.company_credentials WHERE subject=v_subject FOR UPDATE;
 SELECT * INTO v_pending FROM appointment_system.company_pending_second_steps WHERE digest=p_recover FOR UPDATE;
 IF v_pending.finished_at IS NOT NULL OR v_pending.revoked_at IS NOT NULL OR v_pending.expires_at<=v_instant
  OR NOT v_credential.enabled OR v_credential.set_up_required OR v_credential.credential_revision<>v_pending.credential_revision
  OR NOT appointment_system.company_identity_open(v_subject) THEN RETURN jsonb_build_object('code','recovery_expired'); END IF;
 UPDATE appointment_system.company_credentials SET password_hash=p_hash,credential_revision=credential_revision+1,changed_at=v_instant,
  password_failures=0,password_off_at=NULL WHERE subject=v_subject RETURNING credential_revision INTO v_revision;
 PERFORM appointment_system.company_end_sessions(v_subject,'recovered',NULL);
 UPDATE appointment_system.company_pending_second_steps SET finished_at=v_instant WHERE digest=p_recover;
 v_expires:=appointment_system.company_new_session(v_subject,p_token,p_csrf,v_revision,v_instant+interval '8 hours',p_device,v_pending.source_digest);
 PERFORM appointment_system.company_account_event(v_subject,'password_recovered',jsonb_build_object('by','owner'),p_device,v_pending.source_digest);
 IF v_credential.password_off_at IS NOT NULL THEN
  PERFORM appointment_system.company_account_event(v_subject,'password_way_on',jsonb_build_object('by','recover'),p_device,v_pending.source_digest);
 END IF;
 RETURN jsonb_build_object('code','signed_in','expires_at',v_expires);
END $$;

-- =====================================================================================================
-- 7. The set-up link (interfaces §3.6; C17): password, authenticator, recovery codes, then the first session.
-- Nothing else is possible for that identity before it is finished; the link lives 24 hours, an opened set-up 30
-- minutes (never beyond the link's own end). Opening the link again starts the steps again.
-- =====================================================================================================

CREATE FUNCTION appointment_system.company_set_up_live(p_setup text) RETURNS appointment_system.company_set_up_links
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT l.* FROM appointment_system.company_set_up_links l JOIN appointment_system.company_credentials c ON c.subject=l.subject
 WHERE l.setup_digest=p_setup AND l.used_at IS NULL AND l.revoked_at IS NULL AND l.expires_at>clock_timestamp()
  AND l.setup_until>clock_timestamp() AND c.enabled AND c.set_up_required AND appointment_system.company_identity_open(l.subject)
$$;

CREATE FUNCTION appointment_system.company_set_up_open(p_digest text,p_setup text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_subject text; v_link appointment_system.company_set_up_links%ROWTYPE; v_credential appointment_system.company_credentials%ROWTYPE;
 v_instant timestamptz:=clock_timestamp();
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.company_hex(p_digest) OR NOT appointment_system.company_hex(p_setup) THEN
  RETURN jsonb_build_object('code','set_up_unavailable'); END IF;
 SELECT subject INTO v_subject FROM appointment_system.company_set_up_links WHERE digest=p_digest;
 IF v_subject IS NULL THEN RETURN jsonb_build_object('code','set_up_unavailable'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(v_subject,82177));
 SELECT * INTO v_credential FROM appointment_system.company_credentials WHERE subject=v_subject FOR SHARE;
 SELECT * INTO v_link FROM appointment_system.company_set_up_links WHERE digest=p_digest FOR UPDATE;
 IF v_link.used_at IS NOT NULL OR v_link.revoked_at IS NOT NULL OR v_link.expires_at<=v_instant
  OR NOT v_credential.enabled OR NOT v_credential.set_up_required OR NOT appointment_system.company_identity_open(v_subject)
 THEN RETURN jsonb_build_object('code','set_up_unavailable'); END IF;
 DELETE FROM appointment_system.company_recovery_codes WHERE subject=v_subject AND activated_at IS NULL AND used_at IS NULL AND voided_at IS NULL;
 UPDATE appointment_system.company_set_up_links SET opened_at=coalesce(opened_at,v_instant),setup_digest=p_setup,
  setup_until=least(expires_at,v_instant+interval '30 minutes'),step='password',password_hash=NULL,second_step_sealed=NULL,
  confirmed_step=NULL,confirm_failures=0
 WHERE digest=p_digest RETURNING * INTO v_link;
 RETURN jsonb_build_object('code','set_up_open','username',v_credential.username,'step',v_link.step,'expires_at',v_link.setup_until);
END $$;

-- For Python: who is being set up, the step, the authenticator revision the new secret takes, the secret waiting.
CREATE FUNCTION appointment_system.company_set_up_state(p_setup text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_link appointment_system.company_set_up_links%ROWTYPE; v_username text; v_revision bigint;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 v_link:=appointment_system.company_set_up_live(p_setup);
 IF v_link.digest IS NULL THEN RETURN jsonb_build_object('code','set_up_expired'); END IF;
 SELECT username INTO v_username FROM appointment_system.company_credentials WHERE subject=v_link.subject;
 SELECT coalesce(max(revision),0)+1 INTO v_revision FROM appointment_system.company_second_steps WHERE subject=v_link.subject;
 RETURN jsonb_build_object('code','set_up_open','subject',v_link.subject,'username',v_username,'step',v_link.step,'expires_at',v_link.setup_until,
  'revision',v_revision,'second_step_sealed',v_link.second_step_sealed);
END $$;

CREATE FUNCTION appointment_system.company_set_up_password(p_setup text,p_hash text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_link appointment_system.company_set_up_links%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.company_argon2(p_hash) THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 v_link:=appointment_system.company_set_up_live(p_setup);
 IF v_link.digest IS NULL THEN RETURN jsonb_build_object('code','set_up_expired'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(v_link.subject,82177));
 SELECT * INTO v_link FROM appointment_system.company_set_up_links WHERE digest=v_link.digest FOR UPDATE;
 IF v_link.used_at IS NOT NULL OR v_link.revoked_at IS NOT NULL THEN RETURN jsonb_build_object('code','set_up_expired'); END IF;
 -- A step out of order is the door's mistake, not the end of the set-up (its cookie stays).
 IF v_link.step NOT IN ('password','second_step') THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 UPDATE appointment_system.company_set_up_links SET password_hash=p_hash,step='second_step',second_step_sealed=NULL,confirmed_step=NULL,
  confirm_failures=0 WHERE digest=v_link.digest;
 RETURN jsonb_build_object('code','ok','step','second_step');
END $$;

CREATE FUNCTION appointment_system.company_set_up_second_step(p_setup text,p_sealed text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_link appointment_system.company_set_up_links%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.company_sealed_key(p_sealed) IS NULL THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 v_link:=appointment_system.company_set_up_live(p_setup);
 IF v_link.digest IS NULL THEN RETURN jsonb_build_object('code','set_up_expired'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(v_link.subject,82177));
 SELECT * INTO v_link FROM appointment_system.company_set_up_links WHERE digest=v_link.digest FOR UPDATE;
 IF v_link.used_at IS NOT NULL OR v_link.revoked_at IS NOT NULL THEN RETURN jsonb_build_object('code','set_up_expired'); END IF;
 IF v_link.step<>'second_step' OR v_link.password_hash IS NULL THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 UPDATE appointment_system.company_set_up_links SET second_step_sealed=p_sealed,confirm_failures=0 WHERE digest=v_link.digest;
 RETURN jsonb_build_object('code','ok','step','second_step');
END $$;

-- A code from the new set-up confirms it; the recovery codes are stored waiting for the finish.
CREATE FUNCTION appointment_system.company_set_up_confirm(p_setup text,p_step bigint,p_codes jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_link appointment_system.company_set_up_links%ROWTYPE; v_set integer;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 v_link:=appointment_system.company_set_up_live(p_setup);
 IF v_link.digest IS NULL THEN RETURN jsonb_build_object('code','set_up_expired'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(v_link.subject,82177));
 SELECT * INTO v_link FROM appointment_system.company_set_up_links WHERE digest=v_link.digest FOR UPDATE;
 IF v_link.used_at IS NOT NULL OR v_link.revoked_at IS NOT NULL THEN RETURN jsonb_build_object('code','set_up_expired'); END IF;
 -- No secret waiting (none made yet, or five wrong codes dropped it): the door asks for a new one.
 IF v_link.step<>'second_step' OR v_link.second_step_sealed IS NULL THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 IF p_step IS NULL OR NOT appointment_system.company_step_sane(p_step) THEN
  UPDATE appointment_system.company_set_up_links SET confirm_failures=confirm_failures+1,
   second_step_sealed=CASE WHEN confirm_failures+1>=5 THEN NULL ELSE second_step_sealed END
  WHERE digest=v_link.digest RETURNING * INTO v_link;
  RETURN jsonb_build_object('code','second_step_failed','tries_left',5-v_link.confirm_failures);
 END IF;
 DELETE FROM appointment_system.company_recovery_codes WHERE subject=v_link.subject AND activated_at IS NULL AND used_at IS NULL AND voided_at IS NULL;
 v_set:=appointment_system.company_store_codes(v_link.subject,p_codes,false);
 IF v_set IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid recovery codes'; END IF;
 UPDATE appointment_system.company_set_up_links SET step='codes',confirmed_step=p_step WHERE digest=v_link.digest;
 RETURN jsonb_build_object('code','ok','step','codes');
END $$;

-- Atomically: his password, his authenticator and his codes, the set-up finished, the link used, his first session.
CREATE FUNCTION appointment_system.company_set_up_finish(p_setup text,p_token text,p_csrf text,p_device text DEFAULT NULL,p_source text DEFAULT NULL)
 RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_link appointment_system.company_set_up_links%ROWTYPE; v_revision bigint; v_instant timestamptz:=clock_timestamp(); v_expires timestamptz;
 v_key text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.company_hex(p_token) OR NOT appointment_system.company_hex(p_csrf) THEN
  RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 v_link:=appointment_system.company_set_up_live(p_setup);
 IF v_link.digest IS NULL THEN RETURN jsonb_build_object('code','set_up_expired'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(v_link.subject,82177));
 PERFORM 1 FROM appointment_system.company_credentials WHERE subject=v_link.subject FOR UPDATE;
 SELECT * INTO v_link FROM appointment_system.company_set_up_links WHERE digest=v_link.digest FOR UPDATE;
 v_key:=appointment_system.company_sealed_key(v_link.second_step_sealed);
 IF v_link.used_at IS NOT NULL OR v_link.revoked_at IS NOT NULL THEN RETURN jsonb_build_object('code','set_up_expired'); END IF;
 IF v_link.step<>'codes' OR v_link.password_hash IS NULL OR v_key IS NULL OR v_link.confirmed_step IS NULL
  OR NOT EXISTS(SELECT 1 FROM appointment_system.company_recovery_codes WHERE subject=v_link.subject AND activated_at IS NULL
   AND used_at IS NULL AND voided_at IS NULL)
 THEN RETURN jsonb_build_object('code','invalid_company_request'); END IF;
 UPDATE appointment_system.company_credentials SET password_hash=v_link.password_hash,set_up_required=false,
  credential_revision=credential_revision+1,changed_at=v_instant,password_failures=0,password_off_at=NULL
 WHERE subject=v_link.subject RETURNING credential_revision INTO v_revision;
 INSERT INTO appointment_system.company_second_steps(subject,kind,secret_sealed,secret_key_id,revision,set_up_at,last_step)
 VALUES(v_link.subject,'totp',v_link.second_step_sealed,v_key,1,v_instant,v_link.confirmed_step)
 ON CONFLICT(subject) DO UPDATE SET secret_sealed=excluded.secret_sealed,secret_key_id=excluded.secret_key_id,
  revision=appointment_system.company_second_steps.revision+1,set_up_at=v_instant,last_step=excluded.last_step,failures=0,off_at=NULL,
  confirm_again=false,pending_sealed=NULL,pending_key_id=NULL,pending_until=NULL,pending_session=NULL,pending_failures=0;
 UPDATE appointment_system.company_recovery_codes SET voided_at=v_instant
 WHERE subject=v_link.subject AND activated_at IS NOT NULL AND used_at IS NULL AND voided_at IS NULL;
 UPDATE appointment_system.company_recovery_codes SET activated_at=v_instant
 WHERE subject=v_link.subject AND activated_at IS NULL AND used_at IS NULL AND voided_at IS NULL;
 UPDATE appointment_system.company_set_up_links SET used_at=v_instant,step='finished',password_hash=NULL,second_step_sealed=NULL
 WHERE digest=v_link.digest;
 PERFORM appointment_system.company_end_sessions(v_link.subject,'reset_by_team',NULL);
 v_expires:=appointment_system.company_new_session(v_link.subject,p_token,p_csrf,v_revision,v_instant+interval '8 hours',p_device,p_source);
 PERFORM appointment_system.company_account_event(v_link.subject,'set_up_finished',jsonb_build_object('purpose',v_link.purpose),p_device,p_source);
 PERFORM appointment_system.company_account_event(v_link.subject,'second_step_set_up','{}'::jsonb,p_device,p_source);
 PERFORM appointment_system.company_account_event(v_link.subject,'recovery_codes_made',jsonb_build_object('by','set_up'),p_device,p_source);
 RETURN jsonb_build_object('code','signed_in','expires_at',v_expires);
END $$;

-- =====================================================================================================
-- 8. "Your account" (interfaces §5.4): his sessions, his last sign-ins, what is set up.
-- =====================================================================================================

CREATE FUNCTION appointment_system.company_account_summary(p_token text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE principal text; v_credential appointment_system.company_credentials%ROWTYPE; v_step appointment_system.company_second_steps%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 principal:=appointment_system.control_authorize(p_token,'service_controller');
 SELECT * INTO v_credential FROM appointment_system.company_credentials WHERE subject=principal;
 SELECT * INTO v_step FROM appointment_system.company_second_steps WHERE subject=principal;
 RETURN jsonb_build_object('username',v_credential.username,'password_changed_at',v_credential.changed_at,
  'second_step',CASE WHEN v_step.subject IS NOT NULL THEN jsonb_build_object('kind','authenticator','set_up_at',v_step.set_up_at) END,
  'recovery_codes_left',appointment_system.company_codes_left(principal),'recovery_codes_total',10,
  'confirm_again',coalesce(v_step.confirm_again,false));
END $$;

-- His live sessions, newest first (never a token digest: each is named by its handle).
CREATE FUNCTION appointment_system.company_account_sessions(p_token text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE principal text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 principal:=appointment_system.control_authorize(p_token,'service_controller');
 RETURN jsonb_build_object('sessions',coalesce((SELECT jsonb_agg(jsonb_build_object('handle',s.handle,'device',s.device_label,
   'started_at',s.created_at,'last_used_at',s.last_used_at,'ends_at',s.expires_at,'this',s.token_hash=p_token) ORDER BY s.created_at DESC)
  FROM appointment_system.control_company_sessions s JOIN appointment_system.company_credentials c ON c.subject=s.subject
  JOIN appointment_system.control_product_state p ON p.singleton AND p.restore_generation=s.restore_generation
  WHERE s.subject=principal AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp() AND s.last_used_at>clock_timestamp()-interval '30 minutes'
   AND c.credential_revision=s.credential_revision),'[]'::jsonb));
END $$;

CREATE FUNCTION appointment_system.company_account_end_session(p_token text,p_csrf text,p_handle uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE principal text; v_session appointment_system.control_company_sessions%ROWTYPE; v_this appointment_system.control_company_sessions%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT subject INTO principal FROM appointment_system.control_company_sessions WHERE token_hash=p_token;
 IF principal IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company session rejected'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(principal,82177));
 principal:=appointment_system.control_authorize(p_token,'service_controller',p_csrf,false);
 SELECT * INTO v_this FROM appointment_system.control_company_sessions WHERE token_hash=p_token;
 UPDATE appointment_system.control_company_sessions SET revoked_at=clock_timestamp(),ended_reason='ended_by_owner'
 WHERE handle=p_handle AND subject=principal AND revoked_at IS NULL RETURNING * INTO v_session;
 IF NOT FOUND THEN RETURN jsonb_build_object('ended',false,'this',false); END IF;
 PERFORM appointment_system.company_account_event(principal,'session_ended',jsonb_build_object('by','owner','this',v_session.token_hash=p_token),
  v_this.device_label,v_this.source_digest);
 RETURN jsonb_build_object('ended',true,'this',v_session.token_hash=p_token);
END $$;

CREATE FUNCTION appointment_system.company_account_end_others(p_token text,p_csrf text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE principal text; v_count integer; v_this appointment_system.control_company_sessions%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT subject INTO principal FROM appointment_system.control_company_sessions WHERE token_hash=p_token;
 IF principal IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company session rejected'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(principal,82177));
 principal:=appointment_system.control_authorize(p_token,'service_controller',p_csrf,false);
 SELECT * INTO v_this FROM appointment_system.control_company_sessions WHERE token_hash=p_token;
 v_count:=appointment_system.company_end_sessions(principal,'others_ended',p_token);
 IF v_count>0 THEN
  PERFORM appointment_system.company_account_event(principal,'sessions_ended_others',jsonb_build_object('count',v_count),
   v_this.device_label,v_this.source_digest);
 END IF;
 RETURN jsonb_build_object('ended',v_count);
END $$;

-- His last ten sign-in events: what happened, when, on which device.
CREATE FUNCTION appointment_system.company_account_sign_ins(p_token text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE principal text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 principal:=appointment_system.control_authorize(p_token,'service_controller');
 RETURN jsonb_build_object('sign_ins',coalesce((SELECT jsonb_agg(jsonb_build_object('at',e.happened_at,'what',e.kind,
   'device',e.device_label) ORDER BY e.happened_at DESC, e.id)
  FROM (SELECT * FROM appointment_system.company_account_events WHERE subject=principal
   AND kind IN ('signed_in','wrong_password','wrong_second_step','recovery_code_used','password_recovered')
   ORDER BY happened_at DESC, id LIMIT 10) e),'[]'::jsonb));
END $$;

-- =====================================================================================================
-- 9. The team's steps (owner-only; tools/setup.py and tools/company_recovery.py run them as the migration owner
-- from a private terminal, interfaces §3.6).
-- =====================================================================================================

-- `enroll-company --set-up-link`: the company identity with no password; once only; never a provider's username.
CREATE FUNCTION appointment_system.provision_company_identity(p_username text) RETURNS text
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE identifier text; audience text;
BEGIN
 IF coalesce(p_username,'') !~ '^[a-z0-9][a-z0-9_.-]{2,63}$' THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid company credential'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 PERFORM pg_advisory_xact_lock(hashtextextended('account-username:'||p_username,0));
 IF EXISTS(SELECT 1 FROM appointment_system.company_credentials) THEN
  RAISE EXCEPTION USING ERRCODE='23505',MESSAGE='company already enrolled'; END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.provider_accounts WHERE username=p_username) THEN
  RAISE EXCEPTION USING ERRCODE='23505',MESSAGE='username taken'; END IF;
 identifier:='local:'||gen_random_uuid()::text;
 audience:='installation:'||(SELECT installation_id::text FROM appointment_system.installation WHERE singleton);
 IF audience IS NULL THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='installation is not configured'; END IF;
 INSERT INTO appointment_system.control_company_identities(subject,email,audience,capabilities)
 VALUES(identifier,appointment_system.installation_value('owners.agency_email'),audience,ARRAY['service_controller','obligation_handler']);
 INSERT INTO appointment_system.company_credentials(subject,username,password_hash,set_up_required)
 VALUES(identifier,p_username,NULL,true);
 RETURN identifier;
END $$;

-- A one-time set-up link (24 hours); an older live link of the same identity is revoked first.
CREATE FUNCTION appointment_system.company_issue_set_up_link(p_subject text,p_purpose text,p_digest text) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_instant timestamptz:=clock_timestamp();
BEGIN
 IF NOT appointment_system.company_hex(p_digest) OR p_purpose IS NULL OR p_purpose NOT IN ('enrol','reset_second_step','recover')
  OR NOT EXISTS(SELECT 1 FROM appointment_system.company_credentials WHERE subject=p_subject AND set_up_required AND enabled)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid set-up link'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(p_subject,82177));
 UPDATE appointment_system.company_set_up_links SET revoked_at=v_instant WHERE subject=p_subject AND used_at IS NULL AND revoked_at IS NULL;
 INSERT INTO appointment_system.company_set_up_links(digest,subject,purpose,created_at,expires_at)
 VALUES(p_digest,p_subject,p_purpose,v_instant,v_instant+interval '24 hours');
 PERFORM appointment_system.company_account_event(p_subject,'set_up_link_made',jsonb_build_object('purpose',p_purpose),NULL,NULL);
 RETURN jsonb_build_object('expires_at',v_instant+interval '24 hours');
END $$;

-- `reset-second-step` and `recover --set-up-link`: the identity returns to "set-up needed" (authenticator deleted,
-- password cleared, every session and pending step ended, every recovery code void); the caller then issues a link
-- and writes the immutable company_password_recoveries row (029: the revision grows by exactly one).
CREATE FUNCTION appointment_system.company_reset_second_step(p_subject text,p_purpose text) RETURNS bigint
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_revision bigint; v_instant timestamptz:=clock_timestamp();
BEGIN
 IF p_purpose IS NULL OR p_purpose NOT IN ('reset_second_step','recover') THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid reset'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(p_subject,82177));
 UPDATE appointment_system.company_credentials SET password_hash=NULL,set_up_required=true,credential_revision=credential_revision+1,
  changed_at=v_instant,password_failures=0,password_off_at=NULL
 WHERE subject=p_subject AND enabled RETURNING credential_revision INTO v_revision;
 IF v_revision IS NULL THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid reset'; END IF;
 DELETE FROM appointment_system.company_second_steps WHERE subject=p_subject;
 UPDATE appointment_system.company_recovery_codes SET voided_at=v_instant WHERE subject=p_subject AND used_at IS NULL AND voided_at IS NULL;
 UPDATE appointment_system.company_pending_second_steps SET revoked_at=v_instant
 WHERE subject=p_subject AND finished_at IS NULL AND revoked_at IS NULL;
 UPDATE appointment_system.company_set_up_links SET revoked_at=v_instant WHERE subject=p_subject AND used_at IS NULL AND revoked_at IS NULL;
 PERFORM appointment_system.company_end_sessions(p_subject,'reset_by_team',NULL);
 PERFORM appointment_system.company_account_event(p_subject,'second_step_reset_by_team',jsonb_build_object('purpose',p_purpose),NULL,NULL);
 RETURN v_revision;
END $$;

-- The typed-password `recover` (the owner keeps his authenticator): the password way comes back on, one event.
CREATE FUNCTION appointment_system.company_record_team_recovery(p_subject text) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_was_off boolean;
BEGIN
 SELECT password_off_at IS NOT NULL INTO v_was_off FROM appointment_system.company_credentials WHERE subject=p_subject FOR UPDATE;
 UPDATE appointment_system.company_credentials SET password_failures=0,password_off_at=NULL WHERE subject=p_subject;
 UPDATE appointment_system.company_pending_second_steps SET revoked_at=clock_timestamp()
 WHERE subject=p_subject AND finished_at IS NULL AND revoked_at IS NULL;
 PERFORM appointment_system.company_account_event(p_subject,'password_recovered',jsonb_build_object('by','team'),NULL,NULL);
 IF v_was_off THEN PERFORM appointment_system.company_account_event(p_subject,'password_way_on',jsonb_build_object('by','team'),NULL,NULL); END IF;
END $$;

-- =====================================================================================================
-- 10. The restore barrier, re-made once (plan §4.3, C29; interfaces §3.7). Live definition (= 055:983-1092) kept
-- word for word; the lines after its phone-code part are 059's.
-- =====================================================================================================
CREATE OR REPLACE FUNCTION appointment_system.control_restore_barrier(p_operation uuid, p_external jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE previous appointment_system.control_restore_operations%ROWTYPE;current appointment_system.control_product_state%ROWTYPE;
 external_sequence bigint;result jsonb;archived jsonb;instant timestamptz:=clock_timestamp();fy text;copy_as_of timestamptz;
BEGIN
 PERFORM pg_advisory_xact_lock(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'
  OR p_external IS NULL OR jsonb_typeof(p_external) IS DISTINCT FROM 'object'
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid recovery state'; END IF;
 IF (SELECT array_agg(n ORDER BY n) FROM jsonb_object_keys(p_external) n) IS DISTINCT FROM
   ARRAY['activation_epoch','enabled','environment','generation_sequence','installation_id','origin','project','restore_generation','revision','version']::text[]
  OR p_external->>'installation_id' IS DISTINCT FROM (SELECT installation_id::text FROM appointment_system.installation WHERE singleton)
  OR p_external->>'project' IS DISTINCT FROM appointment_system.installation_value('project_id')
  OR p_external->>'environment' IS DISTINCT FROM appointment_system.installation_value('environment')
  OR p_external->>'origin' IS DISTINCT FROM appointment_system.installation_value('origin')
  OR p_external->'version' IS DISTINCT FROM '1'::jsonb OR jsonb_typeof(p_external->'enabled') IS DISTINCT FROM 'boolean'
  OR jsonb_typeof(p_external->'generation_sequence') IS DISTINCT FROM 'string'
  OR jsonb_typeof(p_external->'revision') IS DISTINCT FROM 'string'
  OR coalesce(p_external->>'generation_sequence','')!~'^[1-9][0-9]{0,18}$'
  OR coalesce(p_external->>'revision','')!~'^[1-9][0-9]{0,18}$'
  OR coalesce(p_external->>'restore_generation','')!~'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
  OR coalesce(p_external->>'activation_epoch','')!~'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid recovery state'; END IF;
 IF (p_external->>'generation_sequence')::numeric>=9223372036854775807
  OR (p_external->>'revision')::numeric>9223372036854775807
  OR (p_external->>'restore_generation')::uuid='00000000-0000-0000-0000-000000000000'
  OR (p_external->>'activation_epoch')::uuid='00000000-0000-0000-0000-000000000000'
 THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='recovery sequence invalid'; END IF;
 PERFORM pg_advisory_xact_lock(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO previous FROM appointment_system.control_restore_operations WHERE id=p_operation;
 IF FOUND THEN
  IF previous.external_snapshot IS DISTINCT FROM p_external OR previous.result_snapshot IS DISTINCT FROM appointment_system.control_snapshot()
  THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='recovery operation changed'; END IF;
  RETURN jsonb_build_object('operation_id',p_operation,'snapshot',previous.result_snapshot,'replayed',true);
 END IF;
 SELECT * INTO current FROM appointment_system.control_product_state WHERE singleton FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='recovery state unavailable'; END IF;
 external_sequence:=(p_external->>'generation_sequence')::bigint;
 IF external_sequence<current.generation_sequence OR
  (external_sequence=current.generation_sequence AND p_external->>'restore_generation' IS DISTINCT FROM current.restore_generation::text)
 THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='external recovery generation is inconsistent'; END IF;
 archived:=appointment_system.control_snapshot();
 UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false,winning_operation=p_operation,
  restore_generation=gen_random_uuid(),generation_sequence=external_sequence+1,revision=1,activation_epoch=gen_random_uuid(),
  updated_at=instant,provenance='restore_reconciliation' WHERE singleton;
 result:=appointment_system.control_snapshot();
 UPDATE appointment_system.control_company_sessions SET revoked_at=instant WHERE revoked_at IS NULL;
 DELETE FROM appointment_system.control_login_challenges;
 UPDATE appointment_system.company_login_attempts SET consumed_at=instant WHERE consumed_at IS NULL;
 UPDATE appointment_system.studio_sessions SET revoked_at=instant WHERE revoked_at IS NULL;
 UPDATE appointment_system.google_attempts SET consumed_at=coalesce(consumed_at,instant),finished_at=instant WHERE finished_at IS NULL;
 UPDATE appointment_system.google_resource_attempts SET consumed_at=coalesce(consumed_at,instant),finished_at=instant,
  encrypted_grant=NULL,result='changed' WHERE finished_at IS NULL;
 UPDATE appointment_system.google_resource_owner_links SET expires_at=least(expires_at,instant);
 UPDATE appointment_system.google_resource_grants SET refresh_lease=NULL,refresh_lease_until=NULL,refresh_revision=NULL;
 UPDATE appointment_system.checkout_contexts SET expires_at=least(expires_at,instant),verification_id=NULL;
 UPDATE appointment_system.booking_verification_grants SET revoked_at=instant WHERE revoked_at IS NULL;
 UPDATE appointment_system.booking_verification_challenges SET expires_at=least(expires_at,instant),code_ciphertext=NULL,grant_digest=NULL;
 UPDATE appointment_system.booking_verification_mail SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,
  code_ciphertext=NULL,last_error_code='restore_invalidated' WHERE state IN ('pending','processing','retry_wait','delivery_unknown');
 -- 055: no receipt number is issued twice after a restore.
 fy:=appointment_system.receipt_financial_year(instant);
 INSERT INTO appointment_system.receipt_counters(provider_id,financial_year,last_number)
  SELECT provider_id,fy,0 FROM appointment_system.provider_profiles ON CONFLICT DO NOTHING;
 WITH before AS (SELECT provider_id,last_number FROM appointment_system.receipt_counters WHERE financial_year=fy AND last_number<999999 FOR UPDATE),
 raised AS (UPDATE appointment_system.receipt_counters r SET last_number=least(b.last_number+100,999999) FROM before b
  WHERE r.provider_id=b.provider_id AND r.financial_year=fy RETURNING r.provider_id,b.last_number AS old_number,r.last_number AS new_number)
 INSERT INTO appointment_system.receipt_number_gaps(restore_operation,provider_id,financial_year,from_number,to_number,recorded_at)
  SELECT p_operation,provider_id,fy,old_number+1,new_number,instant FROM raised;
 -- 055: the visitor's phone code is never revived by a restore (E5), and no message is sent twice.
 UPDATE appointment_system.phone_code_grants SET revoked_at=instant WHERE revoked_at IS NULL;
 UPDATE appointment_system.phone_code_challenges SET expires_at=least(expires_at,instant);
 UPDATE appointment_system.message_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,values_ciphertext=NULL
  WHERE lane='verification_sms' AND state IN ('pending','held','processing');
 UPDATE appointment_system.message_jobs SET state='delivery_unknown',lease_token=NULL,lease_expires_at=NULL
  WHERE lane<>'verification_sms' AND state='processing';
 -- 059: no sign-in from before a restore can be used again (plan §4.3, C29).
 UPDATE appointment_system.provider_sessions SET revoked_at=instant,revoked_reason='restore' WHERE revoked_at IS NULL;
 UPDATE appointment_system.provider_code_challenges SET expires_at=least(expires_at,instant);
 UPDATE appointment_system.provider_password_attempts SET consumed_at=coalesce(consumed_at,instant);
 UPDATE appointment_system.provider_invitations SET revoked_at=instant,revoked_reason='restore' WHERE used_at IS NULL AND revoked_at IS NULL;
 UPDATE appointment_system.provider_accounts SET password_off_at=instant,password_off_reason='restore',
   credential_revision=credential_revision+1 WHERE password_hash IS NOT NULL AND password_off_at IS NULL;
 UPDATE appointment_system.message_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,values_ciphertext=NULL,
   last_error_code='restore_invalidated' WHERE subject='account' AND state IN ('pending','held');
 UPDATE appointment_system.company_pending_second_steps SET revoked_at=instant WHERE revoked_at IS NULL AND finished_at IS NULL;
 UPDATE appointment_system.company_set_up_links SET revoked_at=instant WHERE revoked_at IS NULL AND used_at IS NULL;
 UPDATE appointment_system.company_recovery_codes SET voided_at=instant WHERE used_at IS NULL AND voided_at IS NULL;
 UPDATE appointment_system.company_second_steps SET confirm_again=true,pending_sealed=NULL,pending_key_id=NULL,pending_until=NULL,
   pending_session=NULL,pending_failures=0;
 -- One event each side, naming the restore and the copy's newest sign-in record (interfaces §16 D9); her security
 -- events count too (review RA-5: a disable, a number change or a removal is then dated by the copy as well).
 SELECT max(t) INTO copy_as_of FROM (SELECT max(happened_at) AS t FROM appointment_system.company_account_events
  UNION ALL SELECT max(happened_at) FROM appointment_system.company_security_events
  UNION ALL SELECT max(happened_at) FROM appointment_system.provider_sign_in_events
  UNION ALL SELECT max(happened_at) FROM appointment_system.provider_security_events) newest;
 PERFORM appointment_system.company_account_event(NULL,'restore_confirm_again',
  jsonb_build_object('restore_operation',p_operation,'copy_as_of',copy_as_of),NULL,NULL);
 PERFORM appointment_system.provider_record_security_event(NULL,'restore_confirm_again','restore',
  jsonb_build_object('restore_operation',p_operation,'copy_as_of',copy_as_of));
 UPDATE appointment_system.enquiries SET code_expires_at=least(code_expires_at,instant),code_digest=NULL,code_ciphertext=NULL;
 UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,message_ciphertext=NULL
  WHERE kind='verification' AND state IN ('pending','processing','delivery_unknown','retry_wait');
 UPDATE appointment_system.enquiry_delivery_jobs SET state='delivery_unknown',lease_token=NULL,lease_expires_at=NULL
  WHERE kind<>'verification' AND state='processing';
 UPDATE appointment_system.delivery_jobs SET state='delivery_unknown',lease_token=NULL,lease_expires_at=NULL WHERE state='processing';
 UPDATE appointment_system.payment_orders SET state=CASE WHEN state='creating' THEN 'creation_unknown' ELSE state END,
  lease_token=NULL,lease_expires_at=NULL WHERE lease_token IS NOT NULL OR state='creating';
 UPDATE appointment_system.payment_cases SET financial_lease_token=NULL,financial_lease_until=NULL;
 UPDATE appointment_system.provider_inbox SET lease_token=NULL,lease_expires_at=NULL;
 UPDATE appointment_system.control_publications SET state='superseded',lease_token=NULL,lease_until=NULL
  WHERE state IN ('pending','attention');
 UPDATE appointment_system.control_command_progress SET state='superseded',updated_at=instant
  WHERE state IN ('accepted','publishing','published');
 UPDATE appointment_system.recovery_lanes SET latest_run=NULL,last_attempt_at=NULL,last_completed_at=NULL,
  active_until=NULL,outcome='unchecked',processed=0;
 UPDATE appointment_system.worker_release SET active_run=NULL,active_until=NULL WHERE singleton;
 INSERT INTO appointment_system.control_restore_operations(id,external_snapshot,archived_snapshot,result_snapshot)
  VALUES(p_operation,p_external,archived,result);
 INSERT INTO appointment_system.control_operations(id,actor_subject,body_hash,expected_generation,expected_revision,target_enabled,reason,result_snapshot)
  VALUES(p_operation,'recovery-maintenance',encode(sha256(convert_to(p_external::text,'UTF8')),'hex'),
   current.restore_generation,current.revision,false,'Restore reconciliation; fresh company sign-in required',result);
 INSERT INTO appointment_system.control_command_progress(operation_id,state) VALUES(p_operation,'accepted');
 INSERT INTO appointment_system.control_publications(operation_id,snapshot) VALUES(p_operation,result);
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('operation_id',p_operation,'snapshot',result,'replayed',false);
END $function$;

-- =====================================================================================================
-- 11. Grants: every function of this file revoked from PUBLIC; the sign-in steps, "Your account" and the set-up to
-- the company login; every helper and the team's steps owner-only. The re-made functions keep their grants
-- (entry_company_login_begin owner-only, company_credential_begin the company login, the barrier maintenance).
-- =====================================================================================================
DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('company_hex','company_device_ok','company_argon2','company_step_sane','company_sealed_key','company_lookups','company_account_event',
  'company_new_session','company_end_sessions','company_pause','company_step_try','company_second_step_wrong','company_password_wrong',
  'company_identity_open','company_codes_left','company_store_codes','entry_company_login_begin','company_login_password',
  'company_second_step_begin','company_second_step_finish','company_credential_begin','company_credential_finish',
  'company_second_step_pending','company_second_step_confirm','company_recover_begin','company_recover_check','company_recover_state',
  'company_recover_password','company_set_up_live','company_set_up_open','company_set_up_state','company_set_up_password',
  'company_set_up_second_step','company_set_up_confirm','company_set_up_finish','company_account_summary','company_account_sessions',
  'company_account_end_session','company_account_end_others','company_account_sign_ins','provision_company_identity',
  'company_issue_set_up_link','company_reset_second_step','company_record_team_recovery','control_restore_barrier') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
GRANT EXECUTE ON FUNCTION appointment_system.company_login_password(uuid,bigint,boolean,text,text,text),
 appointment_system.company_second_step_begin(text,text,text),
 appointment_system.company_second_step_finish(text,text,bigint,text,boolean,text,text),
 appointment_system.company_credential_finish(text,text,uuid,bigint,boolean,bigint,text,jsonb,text,text),
 appointment_system.company_second_step_pending(text,text),
 appointment_system.company_second_step_confirm(text,text,bigint,text,text),
 appointment_system.company_recover_begin(text,text,text,text),
 appointment_system.company_recover_check(uuid,bigint,boolean,boolean,text),
 appointment_system.company_recover_state(text),
 appointment_system.company_recover_password(text,text,text,text,text),
 appointment_system.company_set_up_open(text,text),
 appointment_system.company_set_up_state(text),
 appointment_system.company_set_up_password(text,text),
 appointment_system.company_set_up_second_step(text,text),
 appointment_system.company_set_up_confirm(text,bigint,jsonb),
 appointment_system.company_set_up_finish(text,text,text,text,text),
 appointment_system.company_account_summary(text),
 appointment_system.company_account_sessions(text),
 appointment_system.company_account_end_session(text,text,uuid),
 appointment_system.company_account_end_others(text,text),
 appointment_system.company_account_sign_ins(text) TO appointment_system_company_access;
RESET ROLE;
