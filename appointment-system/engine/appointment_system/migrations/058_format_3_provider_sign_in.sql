-- Each astrologer's own sign-in under format 3 (Project 005, priority 1 order 4, the sign-in session; plan session
-- 3.5 §4.1-§4.3; calls C3-C8, C11, C15, C16, C26, C29-C31; frozen shapes: the session's interfaces.md §1.1, §2,
-- §5, §7, §9-§12, with lane A1's notes a1.md for the internal columns added here). In one migration:
--   1. the `provider` login purpose: the group role appointment_system_provider_access (NOLOGIN, as 042:7-14), its
--      USAGE on the schema and the caller check `validate_caller`; caller_logins_purpose_check (latest 042:21-23),
--      provision_login (latest 042:489-520) and require_registered_caller (004:71-100 as 030 left it, read with
--      pg_get_functiondef on a database migrated 001-057) re-made with `provider` in their lists;
--   2. her tables: provider_accounts, provider_invitations, provider_code_challenges, provider_code_actions,
--      provider_password_attempts, provider_sessions, provider_sign_in_events, provider_security_events. No
--      foreign key between removable tables (the daily removal pass deletes in any order, interfaces §0.3);
--   3. her messages: message_jobs gains the subject `account` and her two code kinds on the code lane, the
--      invitation email to her, queue_provider_code_sms and queue_provider_invitation, and entry_claim_message_job
--      re-made (053:1230-1290, live = text) with her two branches;
--   4. her sign-in functions (the `provider` login) and the owner's administration of it (the `company` login),
--      plus the owner-only provider_session_check that 060's staff_scope calls;
--   5. the owner's format 3 settings save, company_save_settings (041:539, live = text), re-made so that archiving
--      her ends her sign-in server-side (review RA-2). The reviews' fixes of session 35 (RA-1: a cap that would leave
--      her no way in pauses instead, provider_way_capped; RA-3: after a restore her next code sign-in must set a new
--      password) are in sections 2, 4 and 5.
-- Python makes every code, token, secret and hash (provider_auth.py); the database sees only keyed digests,
-- sha256 of CSRF values, sealed message values and Argon2id strings. Nothing here adds a timer, a schedule, a due
-- row or a request-limit scope (the owner's database-cost rule, interfaces §0.1): expiry is checked when a row is
-- used, limits are counted from her own rows at the moment of the try, and old rows are removed by the existing
-- daily pass through message-traces-v1 (060 widens privacy_trace_rows and privacy_remove_day). The restore
-- barrier's lines for these tables are 059's (interfaces §3.7).
-- Versions 1 and 2 are untouched: every function here answers `upgrade_required` (or NULL for the owner-only
-- check) unless the saved document is format 3; the three re-made caller functions change only their lists, the
-- claim only gains branches for rows that cannot exist before this file, the message_jobs checks only widen, and the
-- re-made settings save accepts only format 3 documents (as it always did).
-- Lock order: 83124/5 shared (the maintenance barrier), the caller check, 83124/4 shared; then a request's own
-- operation lock (`provider-operation:` + id), then the source (`provider-code-source:`), then the number
-- (`provider-code:` + its digest), then the site's staff-code counter (`provider-code-site`); the password way
-- takes its username and source locks in sorted order instead. Row locks: her account row before any of her
-- session rows, never the reverse.
DO $role$ DECLARE existing record; BEGIN
 SELECT * INTO existing FROM pg_roles WHERE rolname='appointment_system_provider_access';
 IF NOT FOUND THEN
  CREATE ROLE appointment_system_provider_access NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
 ELSIF existing.rolcanlogin OR existing.rolsuper OR existing.rolcreatedb OR existing.rolcreaterole OR existing.rolreplication OR existing.rolbypassrls THEN
  RAISE EXCEPTION 'canonical non-login role is privileged';
 END IF;
END $role$;

SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- =====================================================================================================
-- 1. The `provider` purpose (interfaces §1.1).
-- =====================================================================================================
GRANT USAGE ON SCHEMA appointment_system TO appointment_system_provider_access;
-- Every Store._call checks the caller first (storage.py:87).
GRANT EXECUTE ON FUNCTION appointment_system.validate_caller(uuid,text,text,integer) TO appointment_system_provider_access;

ALTER TABLE appointment_system.caller_logins DROP CONSTRAINT caller_logins_purpose_check;
ALTER TABLE appointment_system.caller_logins ADD CONSTRAINT caller_logins_purpose_check
 CHECK(purpose IN ('web','staff','worker','company','backup','maintenance','journal','public_read','provider'));

-- Latest copy 042:489-520 (live = text); only the purpose list gains `provider`.
CREATE OR REPLACE FUNCTION appointment_system.provision_login(p_login text, p_purpose text)
 RETURNS boolean
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE config jsonb; identifier uuid; stage text; existing record;
BEGIN
 -- Handover and restore acquire the exclusive side before changing authority.
 -- Acquire this before any caller check or business lock, even for owner tools.
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_purpose NOT IN ('web','staff','worker','company','backup','maintenance','journal','public_read','provider')
  OR p_login !~ '^[a-z][a-z0-9_]{2,62}$' THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid login purpose'; END IF;
 SELECT specification#>ARRAY['database_targets',p_purpose],installation_id,environment
 INTO config,identifier,stage FROM appointment_system.installation WHERE singleton;
 IF config IS NULL OR config->>'role' IS DISTINCT FROM p_login OR config->>'database' IS DISTINCT FROM current_database()
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='declared login required'; END IF;
 SELECT * INTO existing FROM pg_roles WHERE rolname=p_login;
 IF FOUND AND (existing.rolsuper OR existing.rolcreatedb OR existing.rolcreaterole OR existing.rolreplication OR existing.rolbypassrls)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='application login is privileged'; END IF;
 IF NOT FOUND THEN EXECUTE format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS',p_login); END IF;
 IF EXISTS(SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.roleid JOIN pg_roles l ON l.oid=m.member
  WHERE l.rolname=p_login AND r.rolname<>'appointment_system_'||p_purpose||'_access')
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='login has unrelated membership'; END IF;
 EXECUTE format('GRANT %I TO %I','appointment_system_'||p_purpose||'_access',p_login);
 EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I',current_database(),p_login);
 INSERT INTO appointment_system.caller_logins(login_role,purpose,installation_id,environment,writer_contract)
 VALUES(p_login,p_purpose,identifier,stage,1) ON CONFLICT(login_role) DO UPDATE SET
  purpose=excluded.purpose,installation_id=excluded.installation_id,environment=excluded.environment,
  writer_contract=excluded.writer_contract,enabled=true;
 RETURN true;
END $function$;

-- The live definition (004:71-100 with 030's first line, pg_get_functiondef on 001-057); only the handover list
-- (004:92) and the restore-isolation list (004:95) gain `provider`, so a handover or an unfinished restore stops
-- her login too (C11). `public_read` stays out of both, as before.
CREATE OR REPLACE FUNCTION appointment_system.require_registered_caller(p_purposes text[])
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 -- A controlled schema-maintenance login may use owner functions; a registered
 -- application login never gains an exemption through an accidental membership.
 IF pg_has_role(session_user,'appointment_system_owner','MEMBER') AND
  NOT EXISTS(SELECT 1 FROM appointment_system.caller_logins WHERE login_role=session_user) THEN RETURN; END IF;
 IF NOT EXISTS(SELECT 1 FROM appointment_system.caller_logins c JOIN appointment_system.installation i ON i.singleton
  JOIN pg_roles r ON r.rolname=c.login_role
  WHERE c.login_role=session_user AND c.enabled AND c.purpose=ANY(p_purposes) AND c.environment=i.environment
   AND c.installation_id=i.installation_id AND c.writer_contract=i.writer_contract AND r.rolcanlogin
   AND NOT r.rolsuper AND NOT r.rolcreatedb AND NOT r.rolcreaterole AND NOT r.rolreplication AND NOT r.rolbypassrls
   AND i.specification#>>ARRAY['database_targets',c.purpose,'role']=session_user
   AND i.specification#>>ARRAY['database_targets',c.purpose,'database']=current_database()
   AND pg_has_role(session_user,'appointment_system_'||c.purpose||'_access','MEMBER')
   AND NOT EXISTS(SELECT 1 FROM pg_auth_members m JOIN pg_roles other ON other.oid=m.roleid
    WHERE m.member=r.oid AND other.rolname<>'appointment_system_'||c.purpose||'_access')) THEN
  RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='registered caller required'; END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.caller_logins WHERE login_role=session_user AND purpose IN ('web','staff','worker','company','provider'))
  AND EXISTS(SELECT 1 FROM appointment_system.conversion_handover WHERE phase IN ('journal_only','fenced','imported'))
 THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='controlled handover in progress'; END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.caller_logins WHERE login_role=session_user AND purpose IN ('web','staff','worker','company','journal','provider'))
  AND EXISTS(SELECT 1 FROM appointment_system.control_restore_operations r JOIN appointment_system.control_product_state s ON s.singleton
   WHERE r.result_snapshot->>'restore_generation'=s.restore_generation::text
    AND NOT EXISTS(SELECT 1 FROM appointment_system.control_restore_completions c WHERE c.restore_generation=s.restore_generation))
 THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='isolated recovery completion required'; END IF;
END $function$;

-- =====================================================================================================
-- 2. Her tables (interfaces §2.1). Internal additions (a1.md): provider_accounts.sign_in_phone_digest and
-- created_at, provider_code_actions.sms and session_digest, provider_security_events.operation_id, input_digest
-- and result.
-- =====================================================================================================

-- One per astrologer who has a sign-in. Username and number are set only by the owner's company session; the
-- number is her sign-in number, not her public contact line (E5). `sign_in_phone_digest` is Python's keyed digest
-- of the number (provider-code-digest ring, `phone`), copied from the challenge the owner confirmed, so the
-- invitation's code counts against the same per-number limits as a typed number. `credential_revision` grows on
-- every password set or clear, number change, disable and restore "confirm again"; a session of an older revision
-- is ended.
CREATE TABLE appointment_system.provider_accounts(
 provider_id text PRIMARY KEY CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$' AND provider_id<>'default'),
 username text UNIQUE CHECK(username ~ '^[a-z0-9][a-z0-9_.-]{2,63}$'),
 sign_in_phone text UNIQUE CHECK(sign_in_phone ~ '^\+[1-9][0-9]{6,14}$'),
 sign_in_phone_digest text CHECK(sign_in_phone_digest ~ '^[a-f0-9]{64}$'),
 password_hash text CHECK(password_hash ~ '^\$argon2id\$v=19\$m=19456,t=2,p=1\$[A-Za-z0-9+/]{22}\$[A-Za-z0-9+/]{43}$'),
 password_set_at timestamptz,
 credential_revision bigint NOT NULL DEFAULT 1 CHECK(credential_revision>=1),
 enabled boolean NOT NULL DEFAULT true,
 invited_at timestamptz,
 activated_at timestamptz,
 last_sign_in_at timestamptz,
 changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 password_failures integer NOT NULL DEFAULT 0 CHECK(password_failures BETWEEN 0 AND 50),
 password_off_at timestamptz,
 password_off_reason text CHECK(password_off_reason IN ('cap','restore')),
 code_failures integer NOT NULL DEFAULT 0 CHECK(code_failures BETWEEN 0 AND 50),
 code_off_at timestamptz,
 -- Review RA-1 (plan C5: a stranger can switch one way off, never both): a cap that would leave her no way in
 -- pauses that way for 24 hours instead of switching it off (provider_way_capped). While a pause runs, the way
 -- answers exactly as when it is off; it ends by itself, or with her right password or the owner's enable.
 password_paused_until timestamptz,
 code_paused_until timestamptz,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT provider_accounts_number CHECK((sign_in_phone IS NULL)=(sign_in_phone_digest IS NULL)),
 CONSTRAINT provider_accounts_password CHECK((password_hash IS NULL)=(password_set_at IS NULL)),
 CONSTRAINT provider_accounts_password_off CHECK((password_off_at IS NULL)=(password_off_reason IS NULL)));

-- The owner's invitation (plan §4.1). `id` is the owner's request id (Python seals the message values for it);
-- only the keyed digest of "<provider>-<secret>" is kept. One live invitation per astrologer (a new one revokes
-- the older, expired ones included); it lasts 7 days from its making.
CREATE TABLE appointment_system.provider_invitations(
 id uuid PRIMARY KEY,
 provider_id text NOT NULL CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 secret_digest text NOT NULL UNIQUE CHECK(secret_digest ~ '^[a-f0-9]{64}$'),
 created_by text NOT NULL CHECK(length(created_by) BETWEEN 1 AND 200),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 opened_at timestamptz,
 attempt_digest text CHECK(attempt_digest ~ '^[a-f0-9]{64}$'),
 used_at timestamptz,
 revoked_at timestamptz,
 revoked_reason text CHECK(revoked_reason IN ('replaced','activated_by_code','number_changed','disabled','archived','removed','restore')),
 CONSTRAINT provider_invitations_life CHECK(expires_at=created_at+interval '7 days'),
 CONSTRAINT provider_invitations_revoked CHECK((revoked_at IS NULL)=(revoked_reason IS NULL)),
 CONSTRAINT provider_invitations_one_end CHECK(used_at IS NULL OR revoked_at IS NULL));
CREATE UNIQUE INDEX provider_invitations_live ON appointment_system.provider_invitations(provider_id) WHERE used_at IS NULL AND revoked_at IS NULL;
CREATE INDEX provider_invitations_attempt ON appointment_system.provider_invitations(attempt_digest) WHERE attempt_digest IS NOT NULL;

-- Her code (modelled on 054's phone_code_challenges). `id` is the request id of the start that made it, so Python
-- binds the sealed code to it. `attempt_digest` is the pre-sign-in cookie's digest (for `number_change`, the
-- owner's session digest). A challenge with no astrologer (`provider_id` NULL: an unknown, disabled or archived
-- number, or one whose code way is off) sends no SMS and never verifies; it counts against the same limits.
CREATE TABLE appointment_system.provider_code_challenges(
 id uuid PRIMARY KEY,
 attempt_digest text NOT NULL CHECK(attempt_digest ~ '^[a-f0-9]{64}$'),
 purpose text NOT NULL CHECK(purpose IN ('sign_in','reset','invitation','number_change')),
 provider_id text CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 invitation_id uuid,
 phone text CHECK(phone ~ '^\+[1-9][0-9]{6,14}$'),
 phone_digest text NOT NULL CHECK(phone_digest ~ '^[a-f0-9]{64}$'),
 source_digest text NOT NULL CHECK(source_digest ~ '^[a-f0-9]{64}$'),
 language text NOT NULL CHECK(language IN ('en','hi')),
 generation integer NOT NULL DEFAULT 1 CHECK(generation BETWEEN 1 AND 3),
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 5),
 code_digest text NOT NULL CHECK(code_digest ~ '^[a-f0-9]{64}$'),
 digest_key_id text NOT NULL CHECK(digest_key_id ~ '^[a-z0-9][a-z0-9_-]{0,31}$'),
 expires_at timestamptz NOT NULL,
 last_code_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 verified_at timestamptz,
 turnstile_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT provider_code_challenges_silent CHECK((phone IS NULL)=(provider_id IS NULL)),
 CONSTRAINT provider_code_challenges_invitation CHECK((purpose='invitation')=(invitation_id IS NOT NULL)),
 CONSTRAINT provider_code_challenges_owner CHECK(purpose<>'number_change' OR provider_id IS NOT NULL),
 CONSTRAINT provider_code_challenges_turnstile CHECK((turnstile_at IS NULL)=(purpose='number_change')),
 CONSTRAINT provider_code_challenges_verified CHECK(verified_at IS NULL OR provider_id IS NOT NULL));
CREATE INDEX provider_code_challenges_attempt ON appointment_system.provider_code_challenges(attempt_digest,created_at);
CREATE INDEX provider_code_challenges_provider ON appointment_system.provider_code_challenges(provider_id) WHERE verified_at IS NULL AND provider_id IS NOT NULL;

-- One row per code request that did something (the limits read it; as 054's phone_code_actions plus the source).
-- `sent`: a code was issued (a real or a silent one: the per-number limits count both, so no limit tells a
-- registered number from another); `sms`: a real SMS was queued (the site's 60 a day counts these only);
-- `wrong`: a wrong try. `result` is what a retry of the same request gets (never a code); `session_digest` the
-- session a right check made, so a retried check after a lost answer gets a session for its own new token.
CREATE TABLE appointment_system.provider_code_actions(
 operation_id uuid PRIMARY KEY,
 attempt_digest text NOT NULL CHECK(attempt_digest ~ '^[a-f0-9]{64}$'),
 challenge_id uuid NOT NULL,
 action text NOT NULL CHECK(action IN ('start','resend','check')),
 input_digest text NOT NULL CHECK(input_digest ~ '^[a-f0-9]{64}$'),
 phone_digest text NOT NULL CHECK(phone_digest ~ '^[a-f0-9]{64}$'),
 source_digest text NOT NULL CHECK(source_digest ~ '^[a-f0-9]{64}$'),
 sent boolean NOT NULL DEFAULT false,
 sms boolean NOT NULL DEFAULT false,
 wrong boolean NOT NULL DEFAULT false,
 session_digest text CHECK(session_digest ~ '^[a-f0-9]{64}$'),
 result jsonb NOT NULL CHECK(jsonb_typeof(result)='object'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT provider_code_actions_kind CHECK(NOT (sent AND wrong) AND (sent OR NOT sms)));
CREATE INDEX provider_code_actions_sent ON appointment_system.provider_code_actions(phone_digest,created_at) WHERE sent;
CREATE INDEX provider_code_actions_site ON appointment_system.provider_code_actions(created_at) WHERE sms;
CREATE INDEX provider_code_actions_wrong ON appointment_system.provider_code_actions(attempt_digest,phone_digest,created_at) WHERE wrong;
CREATE INDEX provider_code_actions_start ON appointment_system.provider_code_actions(source_digest,created_at) WHERE action='start';

-- Her password tries (as company_login_attempts, 001:6628-6644). A try is wrong when it was consumed and did not
-- succeed; the pauses count wrong tries, the source's hourly limit counts every try.
CREATE TABLE appointment_system.provider_password_attempts(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 provider_id text CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 credential_revision bigint,
 username_digest text NOT NULL CHECK(username_digest ~ '^[a-f0-9]{64}$'),
 source_digest text NOT NULL CHECK(source_digest ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL DEFAULT (clock_timestamp()+interval '1 minute'),
 consumed_at timestamptz,
 success boolean NOT NULL DEFAULT false,
 CONSTRAINT provider_password_attempts_success CHECK(NOT success OR consumed_at IS NOT NULL));
CREATE INDEX provider_password_attempts_username ON appointment_system.provider_password_attempts(username_digest,created_at);
CREATE INDEX provider_password_attempts_source ON appointment_system.provider_password_attempts(source_digest,created_at);

-- Her sessions (plan §4.3): only the keyed digest of the 256-bit token; 8 hours at most, one hour without use
-- ends it, "fresh" 10 minutes after a sign-in; a restore or a newer credential revision ends it.
CREATE TABLE appointment_system.provider_sessions(
 token_digest text PRIMARY KEY CHECK(token_digest ~ '^[a-f0-9]{64}$'),
 provider_id text NOT NULL CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 csrf_hash text NOT NULL CHECK(csrf_hash ~ '^[a-f0-9]{64}$'),
 method text NOT NULL CHECK(method IN ('code','password','invitation','reset')),
 code_only boolean NOT NULL,
 must_set_password boolean NOT NULL DEFAULT false,
 restore_generation uuid NOT NULL,
 credential_revision bigint NOT NULL,
 created_at timestamptz NOT NULL,
 expires_at timestamptz NOT NULL,
 fresh_until timestamptz NOT NULL,
 last_used_at timestamptz NOT NULL,
 revoked_at timestamptz,
 revoked_reason text CHECK(revoked_reason IN ('signed_out','everywhere','password_changed','number_changed','disabled','archived','removed','restore')),
 device_label text NOT NULL CHECK(length(device_label) BETWEEN 1 AND 40 AND device_label !~ '[[:cntrl:]]'),
 source_digest text NOT NULL CHECK(source_digest ~ '^[a-f0-9]{64}$'),
 CONSTRAINT provider_sessions_code_only CHECK(code_only=(method<>'password')),
 CONSTRAINT provider_sessions_life CHECK(created_at<fresh_until AND fresh_until<=expires_at AND expires_at<=created_at+interval '8 hours'),
 CONSTRAINT provider_sessions_revoked CHECK((revoked_at IS NULL)=(revoked_reason IS NULL)));
CREATE INDEX provider_sessions_provider ON appointment_system.provider_sessions(provider_id) WHERE revoked_at IS NULL;

-- Her sign-in records (plan §4.1; DPDP r.6(1)(e)): who (NULL for an unknown username or number), how, the
-- outcome, a coarse device label made on the server and the source's keyed digest. A request refused before
-- anything happened (a pause, a limit) writes nothing; the try that starts a pause is recorded `paused`.
CREATE TABLE appointment_system.provider_sign_in_events(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 provider_id text CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 method text NOT NULL CHECK(method IN ('code','password','invitation','reset')),
 outcome text NOT NULL CHECK(outcome IN ('signed_in','wrong','paused','unavailable','code_needed')),
 device_label text NOT NULL CHECK(length(device_label) BETWEEN 1 AND 40 AND device_label !~ '[[:cntrl:]]'),
 source_digest text NOT NULL CHECK(source_digest ~ '^[a-f0-9]{64}$'),
 happened_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE INDEX provider_sign_in_events_provider ON appointment_system.provider_sign_in_events(provider_id,happened_at);
CREATE INDEX provider_sign_in_events_day ON appointment_system.provider_sign_in_events(happened_at);

-- Her security events (interfaces §10.1; what order 5's notices send). `detail` never holds a secret, a number or
-- a password. The internal `operation_id`, `input_digest` and `result` make the owner's administration and her
-- password change idempotent: the first event a request writes carries its id and its answer.
CREATE TABLE appointment_system.provider_security_events(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 provider_id text CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 kind text NOT NULL CHECK(kind IN ('account_created','username_changed','number_changed','password_cleared','password_set',
  'password_changed','password_way_off','password_way_on','code_way_off','code_way_on','sign_in_disabled','sign_in_enabled',
  'invited','invitation_revoked','activated','signed_out_everywhere','restore_confirm_again','account_removed',
  'password_way_paused','code_way_paused')),
 actor text NOT NULL CHECK(actor IN ('provider','owner','team','restore','cap')),
 detail jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(detail)='object' AND octet_length(detail::text)<=2000),
 happened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 operation_id uuid UNIQUE,
 input_digest text CHECK(input_digest ~ '^[a-f0-9]{64}$'),
 result jsonb CHECK(jsonb_typeof(result)='object'),
 CONSTRAINT provider_security_events_restore CHECK((provider_id IS NULL)=(kind='restore_confirm_again')),
 CONSTRAINT provider_security_events_operation CHECK((operation_id IS NULL)=(input_digest IS NULL) AND (operation_id IS NULL)=(result IS NULL)));
CREATE INDEX provider_security_events_provider ON appointment_system.provider_security_events(provider_id,happened_at);
CREATE INDEX provider_security_events_day ON appointment_system.provider_security_events(happened_at);

REVOKE ALL ON TABLE appointment_system.provider_accounts,appointment_system.provider_invitations,
 appointment_system.provider_code_challenges,appointment_system.provider_code_actions,appointment_system.provider_password_attempts,
 appointment_system.provider_sessions,appointment_system.provider_sign_in_events,appointment_system.provider_security_events FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.provider_accounts,appointment_system.provider_invitations,
 appointment_system.provider_code_challenges,appointment_system.provider_code_actions,appointment_system.provider_password_attempts,
 appointment_system.provider_sessions,appointment_system.provider_sign_in_events,appointment_system.provider_security_events
 TO appointment_system_backup_access;

-- =====================================================================================================
-- 3. Her messages (interfaces §2.2, §9). The checks only widen: every existing row still passes.
-- =====================================================================================================
ALTER TABLE appointment_system.message_jobs DROP CONSTRAINT message_jobs_subject_check,
 DROP CONSTRAINT message_jobs_subject_ids,DROP CONSTRAINT message_jobs_code_lane,DROP CONSTRAINT message_jobs_team_by_email;
ALTER TABLE appointment_system.message_jobs
 ADD CONSTRAINT message_jobs_subject_check CHECK(subject IN ('booking','interest','team','code','account')),
 ADD CONSTRAINT message_jobs_subject_ids CHECK(
  (subject='booking' AND booking_id IS NOT NULL AND request_id IS NULL) OR
  (subject='interest' AND request_id IS NOT NULL AND booking_id IS NULL) OR
  (subject IN ('team','code') AND booking_id IS NULL AND request_id IS NULL) OR
  (subject='account' AND booking_id IS NULL AND request_id IS NULL AND provider_id IS NOT NULL)),
 ADD CONSTRAINT message_jobs_code_lane CHECK((lane='verification_sms')=(subject='code')
  AND (subject<>'code' OR (channel='sms' AND ((kind='code' AND recipient='visitor' AND event_key LIKE 'challenge:%')
   OR (kind IN ('signinCode','resetCode') AND recipient='her' AND event_key LIKE 'provider-challenge:%'))))),
 ADD CONSTRAINT message_jobs_team_by_email CHECK((recipient<>'team' OR channel='email')
  AND (channel<>'email' OR recipient='team' OR (subject='account' AND kind='invite' AND recipient='her')));

-- STAFF_CODE_DAILY_LIMIT (interfaces §2.4, §16 D4): the site-wide number of her code SMS in a rolling day, an
-- engine constant (the document's `messages` block is an exact key set). The visitor's code never counts here.
CREATE FUNCTION appointment_system.staff_code_daily_limit() RETURNS integer
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$ SELECT 60 $$;

-- Her code SMS can be sent now: the SMS connection is ready and the pack holds the kind with its registered
-- template in that language. The template keys, or NULL.
CREATE FUNCTION appointment_system.provider_code_sendable(p_kind text,p_language text) RETURNS text[]
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_pack appointment_system.message_packs%ROWTYPE; v_entry jsonb; v_keys text[];
BEGIN
 IF p_kind IS NULL OR p_kind NOT IN ('signinCode','resetCode') OR p_language IS NULL OR p_language NOT IN ('en','hi') THEN RETURN NULL; END IF;
 IF NOT EXISTS(SELECT 1 FROM appointment_system.message_connections WHERE channel='sms' AND state='ready') THEN RETURN NULL; END IF;
 SELECT * INTO v_pack FROM appointment_system.message_pack_now();
 IF v_pack.revision IS NULL OR jsonb_typeof(v_pack.pack->'kinds') IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
 SELECT k INTO v_entry FROM jsonb_array_elements(v_pack.pack->'kinds') k WHERE k->>'id'=p_kind;
 IF v_entry IS NULL OR NOT coalesce(v_entry->'channels' ? 'sms',false) THEN RETURN NULL; END IF;
 v_keys:=appointment_system.message_template_keys(v_pack.pack,p_kind,'sms',p_language,
  appointment_system.message_state(v_entry->'states','{}'::jsonb));
 IF v_keys IS NULL OR NOT appointment_system.message_registered(v_pack.pack,v_keys,'sms') THEN RETURN NULL; END IF;
 RETURN v_keys;
END $$;

-- Her code SMS (the pattern of queue_phone_code_sms, 053:681-711): one row on the `verification_sms` lane, due at
-- once, for the challenge just written; `signinCode` for sign-in, invitation and number change, `resetCode` for a
-- forgotten password; recipient `her`; event key `provider-challenge:<id>:<generation>`. It follows no switch, no
-- grid and no daily message limit (E5); the worker redirects it in practice mode like every code. NULL (nothing
-- written) when it cannot be sent; the caller then answers `code_unavailable`. Owner only.
CREATE FUNCTION appointment_system.queue_provider_code_sms(p_challenge uuid,p_values text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_challenge appointment_system.provider_code_challenges%ROWTYPE; v_pack appointment_system.message_packs%ROWTYPE;
 v_kind text; v_keys text[]; v_state text; v_label text; v_job uuid;
BEGIN
 IF p_challenge IS NULL OR p_values IS NULL OR length(p_values) NOT BETWEEN 100 AND 8192 THEN RETURN NULL; END IF;
 SELECT * INTO v_challenge FROM appointment_system.provider_code_challenges WHERE id=p_challenge;
 IF NOT FOUND OR v_challenge.provider_id IS NULL OR v_challenge.verified_at IS NOT NULL OR v_challenge.expires_at<=clock_timestamp()
  OR coalesce(v_challenge.phone,'') !~ '^\+[1-9][0-9]{6,14}$' THEN RETURN NULL; END IF;
 v_kind:=CASE WHEN v_challenge.purpose='reset' THEN 'resetCode' ELSE 'signinCode' END;
 v_keys:=appointment_system.provider_code_sendable(v_kind,v_challenge.language);
 IF v_keys IS NULL THEN RETURN NULL; END IF;
 SELECT * INTO v_pack FROM appointment_system.message_pack_now();
 SELECT appointment_system.message_state(k->'states','{}'::jsonb) INTO v_state FROM jsonb_array_elements(v_pack.pack->'kinds') k WHERE k->>'id'=v_kind;
 v_label:='provider-challenge:'||v_challenge.id||':'||v_challenge.generation;
 INSERT INTO appointment_system.message_jobs(subject,provider_id,revision,event_key,kind,recipient,channel,lane,language,message_state,
  template_keys,pack_revision,snapshot,values_ciphertext,destination_digest,state,next_attempt_at)
 VALUES('code',v_challenge.provider_id,1,v_label,v_kind,'her','sms','verification_sms',v_challenge.language,v_state,v_keys,v_pack.revision,
  jsonb_build_object('format',3,'challenge_id',v_challenge.id,'language',v_challenge.language),p_values,
  appointment_system.message_digest(v_challenge.phone),'pending',clock_timestamp())
 ON CONFLICT ON CONSTRAINT message_jobs_one DO NOTHING
 RETURNING id INTO v_job;
 IF v_job IS NULL THEN
  SELECT j.id INTO v_job FROM appointment_system.message_jobs j WHERE j.subject='code' AND j.event_key=v_label AND j.kind=v_kind AND j.channel='sms';
 END IF;
 RETURN v_job;
END $$;

-- Her invitation's three messages (interfaces §2.2, §9): kind `invite` to her by WhatsApp, SMS and email through
-- the one queueing rule (queue_message_row, 053:453-503, unchanged): subject `account`, grid `security` (no switch
-- or cell), the `messages` lane (its daily limit applies to WhatsApp and SMS), her message language, event key
-- `invitation:<id>`. WhatsApp and email carry the values Python sealed (the link's secret, her username and
-- number), SMS none (its template has no link). The answer per channel: `pending` or `not_sent:<reason>`.
CREATE FUNCTION appointment_system.queue_provider_invitation(p_invitation uuid,p_values_wa text,p_values_email text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_invitation appointment_system.provider_invitations%ROWTYPE; v_account appointment_system.provider_accounts%ROWTYPE;
 v_spec jsonb:=appointment_system.current_business(); v_item jsonb; v_language text; v_email text; v_channel text; v_answer jsonb:='{}'::jsonb;
 v_row record;
BEGIN
 SELECT * INTO v_invitation FROM appointment_system.provider_invitations WHERE id=p_invitation;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid invitation'; END IF;
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=v_invitation.provider_id;
 v_item:=appointment_system.provider_document_item(v_invitation.provider_id);
 v_language:=coalesce(v_item->>'message_language',v_spec->'languages'->>0,'en');
 v_email:=appointment_system.message_her_email(appointment_system.message_her_contact(v_invitation.provider_id),v_item->'seller');
 FOREACH v_channel IN ARRAY ARRAY['whatsapp','sms','email'] LOOP
  PERFORM appointment_system.queue_message_row('account',NULL,NULL,v_invitation.provider_id,1,'invitation:'||v_invitation.id,'invite','her',
   v_channel,'security',v_language,'{}'::jsonb,
   jsonb_build_object('format',3,'provider_id',v_invitation.provider_id,'invitation_id',v_invitation.id),
   CASE WHEN v_channel='email' THEN v_email ELSE v_account.sign_in_phone END,v_spec,false,
   CASE v_channel WHEN 'whatsapp' THEN p_values_wa WHEN 'email' THEN p_values_email END);
  SELECT j.state,j.not_sent_reason INTO v_row FROM appointment_system.message_jobs j
   WHERE j.subject='account' AND j.provider_id=v_invitation.provider_id AND j.event_key='invitation:'||v_invitation.id
    AND j.kind='invite' AND j.channel=v_channel;
  v_answer:=v_answer||jsonb_build_object(v_channel,CASE WHEN v_row.state='not_sent' THEN 'not_sent:'||v_row.not_sent_reason
   WHEN v_row.state IS NULL THEN 'not_sent:message_pack_missing' ELSE 'pending' END);
 END LOOP;
 RETURN v_answer;
END $$;

-- =====================================================================================================
-- 4. Owner-only helpers.
-- =====================================================================================================

-- Her entry in the saved format 3 document, or NULL (no entry, or not format 3).
CREATE FUNCTION appointment_system.provider_document_item(p_provider text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT p.item FROM (SELECT appointment_system.current_business() AS doc) s
 CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN s.doc->'version'='3'::jsonb AND jsonb_typeof(s.doc->'providers')='array'
  THEN s.doc->'providers' ELSE '[]'::jsonb END) p(item)
 WHERE p.item->>'id'=p_provider LIMIT 1
$$;

-- She may sign in: her account is enabled and she is in the saved document and not archived.
CREATE FUNCTION appointment_system.provider_account_open(p_account appointment_system.provider_accounts) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(p_account.enabled,false)
  AND coalesce(appointment_system.provider_document_item(p_account.provider_id)->>'status','archived')<>'archived'
$$;

-- A way's pause (review RA-1) is running: its end is still ahead.
CREATE FUNCTION appointment_system.provider_pause_running(p_until timestamptz) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(p_until>clock_timestamp(),false)
$$;

-- One of her ways reached its consecutive cap of 50 (interfaces §2.4, §11; the caller holds her account row and has
-- just counted the wrong try). The rule (review RA-1, plan C5 "a stranger can switch one way off, never both"): the
-- cap switches the way off only while her other way still lets her in on its own (the code way: a sign-in number
-- whose code way is neither off nor paused; the password way: a password that is neither off, nor waiting for a
-- code after a restore, nor paused). Otherwise switching it off would leave her no way in, so the way pauses for 24
-- hours from this try instead; the count stays at the cap, so each later counted wrong try (none can be counted
-- while the pause runs) starts a new pause, and a stranger gets at most one counted guess a day. A pause answers
-- exactly as a switched-off way (nothing tells a stranger which it is) and ends by itself, or with her right
-- password, a new password, a number change or the owner's enable. Each switch-off and each pause writes its event.
CREATE FUNCTION appointment_system.provider_way_capped(p_provider text,p_way text,p_instant timestamptz) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_account appointment_system.provider_accounts%ROWTYPE; v_other boolean;
BEGIN
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=p_provider;
 IF NOT FOUND THEN RETURN; END IF;
 IF p_way='code' THEN
  v_other:=v_account.password_hash IS NOT NULL AND v_account.password_off_at IS NULL
   AND NOT appointment_system.provider_pause_running(v_account.password_paused_until);
  IF v_other THEN
   UPDATE appointment_system.provider_accounts SET code_off_at=p_instant,code_paused_until=NULL,changed_at=p_instant WHERE provider_id=p_provider;
   PERFORM appointment_system.provider_record_security_event(p_provider,'code_way_off','cap','{}'::jsonb);
  ELSE
   UPDATE appointment_system.provider_accounts SET code_paused_until=p_instant+interval '24 hours',changed_at=p_instant WHERE provider_id=p_provider;
   PERFORM appointment_system.provider_record_security_event(p_provider,'code_way_paused','cap',
    jsonb_build_object('until',p_instant+interval '24 hours','why','last_way'));
  END IF;
 ELSIF p_way='password' THEN
  v_other:=v_account.sign_in_phone IS NOT NULL AND v_account.code_off_at IS NULL
   AND NOT appointment_system.provider_pause_running(v_account.code_paused_until);
  IF v_other THEN
   UPDATE appointment_system.provider_accounts SET password_off_at=p_instant,password_off_reason='cap',password_paused_until=NULL,
    changed_at=p_instant WHERE provider_id=p_provider;
   PERFORM appointment_system.provider_record_security_event(p_provider,'password_way_off','cap','{}'::jsonb);
  ELSE
   UPDATE appointment_system.provider_accounts SET password_paused_until=p_instant+interval '24 hours',changed_at=p_instant
   WHERE provider_id=p_provider;
   PERFORM appointment_system.provider_record_security_event(p_provider,'password_way_paused','cap',
    jsonb_build_object('until',p_instant+interval '24 hours','why','last_way'));
  END IF;
 END IF;
END $$;

-- What her door shows about her: every name, the first word of the document's first language's name, her language.
CREATE FUNCTION appointment_system.provider_public_facts(p_provider text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('names',CASE WHEN jsonb_typeof(i.item->'names')='object' THEN i.item->'names' ELSE '{}'::jsonb END,
  'first_name',coalesce((regexp_split_to_array(btrim(i.item->'names'->>(s.doc->'languages'->>0)),'\s+'))[1],''),
  'language',coalesce(i.item->>'message_language',s.doc->'languages'->>0,'en'))
 FROM (SELECT appointment_system.current_business() AS doc) s
 CROSS JOIN LATERAL (SELECT appointment_system.provider_document_item(p_provider) AS item) i
$$;

-- One security event (A2's restore barrier writes the restore row through this).
CREATE FUNCTION appointment_system.provider_record_security_event(p_provider text,p_kind text,p_actor text,p_detail jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_id uuid;
BEGIN
 INSERT INTO appointment_system.provider_security_events(provider_id,kind,actor,detail)
 VALUES(p_provider,p_kind,p_actor,coalesce(p_detail,'{}'::jsonb)) RETURNING id INTO v_id;
 RETURN v_id;
END $$;

-- The first event of a request that must be idempotent carries its id, its fingerprint and its answer.
CREATE FUNCTION appointment_system.provider_record_operation(p_provider text,p_kind text,p_actor text,p_detail jsonb,
 p_operation uuid,p_fingerprint text,p_result jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 INSERT INTO appointment_system.provider_security_events(provider_id,kind,actor,detail,operation_id,input_digest,result)
 VALUES(p_provider,p_kind,p_actor,coalesce(p_detail,'{}'::jsonb),p_operation,p_fingerprint,p_result);
 RETURN p_result;
END $$;

-- An earlier answer to the same request, `request_conflict` for another request with the same id, or NULL for a
-- new request. Takes the request's lock first. One id space for her requests and the owner's.
CREATE FUNCTION appointment_system.provider_operation_replay(p_operation uuid,p_fingerprint text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_event appointment_system.provider_security_events%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-operation:'||p_operation::text,0));
 SELECT * INTO v_event FROM appointment_system.provider_security_events WHERE operation_id=p_operation;
 IF NOT FOUND THEN
  IF EXISTS(SELECT 1 FROM appointment_system.provider_code_actions WHERE operation_id=p_operation)
   OR EXISTS(SELECT 1 FROM appointment_system.provider_invitations WHERE id=p_operation) THEN
   RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN NULL;
 END IF;
 IF v_event.input_digest IS DISTINCT FROM p_fingerprint THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
 RETURN v_event.result;
END $$;

-- The same for a code request (start, resend, check): the earlier action of the same browser, or a conflict.
-- Returns the action's result; the check turns a stored `signed_in` into a session for its own new token.
CREATE FUNCTION appointment_system.provider_code_replay(p_operation uuid,p_attempt text,p_action text,p_fingerprint text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_action appointment_system.provider_code_actions%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-operation:'||p_operation::text,0));
 SELECT * INTO v_action FROM appointment_system.provider_code_actions WHERE operation_id=p_operation;
 IF NOT FOUND THEN
  IF EXISTS(SELECT 1 FROM appointment_system.provider_security_events WHERE operation_id=p_operation) THEN
   RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN NULL;
 END IF;
 IF v_action.attempt_digest<>p_attempt OR v_action.action<>p_action OR v_action.input_digest<>p_fingerprint THEN
  RETURN jsonb_build_object('code','request_conflict'); END IF;
 RETURN v_action.result;
END $$;

-- A sign-in record.
CREATE FUNCTION appointment_system.provider_sign_in_record(p_provider text,p_method text,p_outcome text,p_device text,p_source text) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 INSERT INTO appointment_system.provider_sign_in_events(provider_id,method,outcome,device_label,source_digest)
 VALUES(p_provider,p_method,p_outcome,p_device,p_source)
$$;

-- Everything that lets her in ends: her sessions, her live invitation (and its queued messages, their sealed
-- values erased), her live code challenges and her queued code SMS. For a number change, a disable and a removal
-- (the caller holds her account row). Answers how many sessions ended.
CREATE FUNCTION appointment_system.provider_end_access(p_provider text,p_reason text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_instant timestamptz:=clock_timestamp(); v_sessions integer; v_invitation uuid;
BEGIN
 UPDATE appointment_system.provider_sessions SET revoked_at=v_instant,revoked_reason=p_reason
 WHERE provider_id=p_provider AND revoked_at IS NULL;
 GET DIAGNOSTICS v_sessions=ROW_COUNT;
 FOR v_invitation IN UPDATE appointment_system.provider_invitations SET revoked_at=v_instant,revoked_reason=p_reason
  WHERE provider_id=p_provider AND used_at IS NULL AND revoked_at IS NULL RETURNING id LOOP
  PERFORM appointment_system.provider_record_security_event(p_provider,'invitation_revoked','owner',jsonb_build_object('why',p_reason));
 END LOOP;
 UPDATE appointment_system.provider_code_challenges SET expires_at=least(expires_at,v_instant)
 WHERE provider_id=p_provider AND verified_at IS NULL;
 UPDATE appointment_system.message_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,values_ciphertext=NULL,
  last_error_code=CASE WHEN subject='account' THEN 'message_invitation_ended' ELSE 'message_code_expired' END
 WHERE provider_id=p_provider AND ((subject='account' AND state IN ('pending','held'))
  OR (subject='code' AND event_key LIKE 'provider-challenge:%' AND state='pending'));
 RETURN v_sessions;
END $$;

-- The owner's company session for her administration: his actor (`company:` + sha256 of the subject, as
-- control_obligation_actor, 001:1445) and whether the session is fresh. A rejected session raises P0401
-- (`company_session_required` in company_control's mapping).
CREATE FUNCTION appointment_system.provider_owner_session(p_session text,p_csrf text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_subject text;
BEGIN
 v_subject:=appointment_system.control_authorize(p_session,'service_controller',p_csrf,false);
 RETURN jsonb_build_object('actor','company:'||encode(sha256(convert_to(v_subject,'UTF8')),'hex'),
  'fresh',EXISTS(SELECT 1 FROM appointment_system.control_company_sessions WHERE token_hash=p_session AND fresh_until>clock_timestamp()));
END $$;

-- The answer to a start or resend that leaves a code waiting (never the code, never the number).
CREATE FUNCTION appointment_system.provider_code_waiting(p_challenge appointment_system.provider_code_challenges,p_job uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('code','code_sent','challenge',p_challenge.id,'expires_at',p_challenge.expires_at,
  'resend_at',p_challenge.last_code_at+interval '30 seconds','sends_left',3-p_challenge.generation,
  'tries_left',5-p_challenge.attempts)||CASE WHEN p_job IS NOT NULL THEN jsonb_build_object('job',p_job) ELSE '{}'::jsonb END
$$;

-- The limits of interfaces §2.4, counted from her own rows at this moment (no request-limit scope; the caller
-- holds the source's and the number's locks). In order: 10 starts an hour from one source (`please_wait`, with
-- the seconds until the oldest of the ten leaves the hour), 5 wrong codes for one number in 10 minutes in one
-- browser, 5 codes an hour and 10 a day for one number, and the site's STAFF_CODE_DAILY_LIMIT real SMS in a
-- rolling day (under its own lock). Every limit counts by digest, so a registered number and another answer alike.
CREATE FUNCTION appointment_system.provider_code_refusal(p_attempt text,p_phone_digest text,p_source text,p_instant timestamptz,
 p_sending boolean,p_starting boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_edge timestamptz;
BEGIN
 IF p_starting THEN
  SELECT created_at INTO v_edge FROM appointment_system.provider_code_actions
  WHERE action='start' AND source_digest=p_source AND created_at>p_instant-interval '1 hour' ORDER BY created_at DESC OFFSET 9 LIMIT 1;
  IF FOUND THEN RETURN jsonb_build_object('code','please_wait','retry_after',
   greatest(1,ceil(extract(epoch FROM v_edge+interval '1 hour'-p_instant))::integer)); END IF;
 END IF;
 IF (SELECT count(*) FROM appointment_system.provider_code_actions WHERE wrong AND attempt_digest=p_attempt AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '10 minutes')>=5 THEN RETURN jsonb_build_object('code','code_tries_used'); END IF;
 IF NOT p_sending THEN RETURN NULL; END IF;
 IF (SELECT count(*) FROM appointment_system.provider_code_actions WHERE sent AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '1 hour')>=5
  OR (SELECT count(*) FROM appointment_system.provider_code_actions WHERE sent AND phone_digest=p_phone_digest
     AND created_at>p_instant-interval '1 day')>=10 THEN RETURN jsonb_build_object('code','code_limit_reached'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-code-site',0));
 IF (SELECT count(*) FROM appointment_system.provider_code_actions WHERE sms AND created_at>p_instant-interval '1 day')
    >=appointment_system.staff_code_daily_limit() THEN RETURN jsonb_build_object('code','code_limit_reached'); END IF;
 RETURN NULL;
END $$;

-- One code issued (start, invitation, number change; the caller holds the request's lock and found no earlier
-- answer): the source's and the number's locks, the limits, a live challenge of this browser for the same number,
-- purpose and astrologer answered again without a new SMS, otherwise the browser's other live challenges end and a
-- new one is written; a real one queues its SMS (none possible: `code_unavailable`, nothing kept), a silent one
-- (`p_provider` NULL) sends nothing but answers exactly alike, including `code_unavailable` when SMS cannot be sent.
CREATE FUNCTION appointment_system.provider_issue_code(p_operation uuid,p_attempt text,p_purpose text,p_provider text,p_invitation uuid,
 p_phone text,p_phone_digest text,p_source text,p_language text,p_turnstile boolean,p_code_digest text,p_key_id text,p_sealed text,
 p_fingerprint text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_instant timestamptz:=clock_timestamp(); v_challenge appointment_system.provider_code_challenges%ROWTYPE; v_refusal jsonb;
 v_job uuid; v_result jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-code-source:'||p_source,0));
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-code:'||p_phone_digest,0));
 v_refusal:=appointment_system.provider_code_refusal(p_attempt,p_phone_digest,p_source,v_instant,false,true);
 IF v_refusal IS NOT NULL THEN RETURN v_refusal; END IF;
 SELECT * INTO v_challenge FROM appointment_system.provider_code_challenges WHERE attempt_digest=p_attempt
 ORDER BY created_at DESC,id DESC LIMIT 1 FOR UPDATE;
 IF FOUND AND v_challenge.phone_digest=p_phone_digest AND v_challenge.purpose=p_purpose
  AND v_challenge.provider_id IS NOT DISTINCT FROM p_provider AND v_challenge.invitation_id IS NOT DISTINCT FROM p_invitation
  AND v_challenge.verified_at IS NULL AND v_challenge.expires_at>v_instant AND v_challenge.attempts<5 THEN
  v_result:=appointment_system.provider_code_waiting(v_challenge,NULL);
  INSERT INTO appointment_system.provider_code_actions(operation_id,attempt_digest,challenge_id,action,input_digest,phone_digest,source_digest,result)
  VALUES(p_operation,p_attempt,v_challenge.id,'start',p_fingerprint,p_phone_digest,p_source,v_result);
  RETURN v_result;
 END IF;
 v_refusal:=appointment_system.provider_code_refusal(p_attempt,p_phone_digest,p_source,v_instant,true,false);
 IF v_refusal IS NOT NULL THEN RETURN v_refusal; END IF;
 IF p_provider IS NULL AND appointment_system.provider_code_sendable(CASE WHEN p_purpose='reset' THEN 'resetCode' ELSE 'signinCode' END,
   p_language) IS NULL THEN RETURN jsonb_build_object('code','code_unavailable'); END IF;
 BEGIN
  UPDATE appointment_system.provider_code_challenges SET expires_at=least(expires_at,v_instant)
  WHERE attempt_digest=p_attempt AND verified_at IS NULL AND expires_at>v_instant;
  INSERT INTO appointment_system.provider_code_challenges(id,attempt_digest,purpose,provider_id,invitation_id,phone,phone_digest,source_digest,
   language,code_digest,digest_key_id,expires_at,last_code_at,turnstile_at,created_at)
  VALUES(p_operation,p_attempt,p_purpose,p_provider,p_invitation,CASE WHEN p_provider IS NOT NULL THEN p_phone END,p_phone_digest,p_source,
   p_language,p_code_digest,p_key_id,v_instant+interval '10 minutes',v_instant,CASE WHEN p_turnstile THEN v_instant END,v_instant)
  RETURNING * INTO v_challenge;
  IF p_provider IS NOT NULL THEN
   v_job:=appointment_system.queue_provider_code_sms(v_challenge.id,p_sealed);
   IF v_job IS NULL THEN RAISE EXCEPTION USING ERRCODE='PPC01',MESSAGE='provider code unavailable'; END IF;
  END IF;
  v_result:=appointment_system.provider_code_waiting(v_challenge,v_job);
  INSERT INTO appointment_system.provider_code_actions(operation_id,attempt_digest,challenge_id,action,input_digest,phone_digest,source_digest,
   sent,sms,result)
  VALUES(p_operation,p_attempt,v_challenge.id,'start',p_fingerprint,p_phone_digest,p_source,true,p_provider IS NOT NULL,v_result);
 EXCEPTION WHEN SQLSTATE 'PPC01' THEN RETURN jsonb_build_object('code','code_unavailable');
  -- A request id already used as another challenge's id (a browser's own ids are not trusted).
  WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
 END;
 RETURN v_result;
END $_$;

-- A session row for her (the caller holds her account row): a fresh 8-hour session, fresh for 10 minutes.
CREATE FUNCTION appointment_system.provider_new_session(p_provider text,p_token text,p_csrf text,p_method text,p_must boolean,
 p_revision bigint,p_device text,p_source text) RETURNS appointment_system.provider_sessions
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_instant timestamptz:=clock_timestamp(); v_row appointment_system.provider_sessions%ROWTYPE;
BEGIN
 INSERT INTO appointment_system.provider_sessions(token_digest,provider_id,csrf_hash,method,code_only,must_set_password,restore_generation,
  credential_revision,created_at,expires_at,fresh_until,last_used_at,device_label,source_digest)
 VALUES(p_token,p_provider,p_csrf,p_method,p_method<>'password',p_must,
  (SELECT restore_generation FROM appointment_system.control_product_state WHERE singleton),p_revision,
  v_instant,v_instant+interval '8 hours',v_instant+interval '10 minutes',v_instant,p_device,p_source)
 RETURNING * INTO v_row;
 RETURN v_row;
END $$;

-- The `signed_in` answer (interfaces §2.5, with the door's facts of §5.5 added so Python never reads the document).
CREATE FUNCTION appointment_system.provider_signed_in(p_session appointment_system.provider_sessions,p_has_password boolean) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('code','signed_in','provider_id',p_session.provider_id,'expires_at',p_session.expires_at,'idle_minutes',60,
  'must_set_password',p_session.must_set_password,'method',p_session.method,'has_password',coalesce(p_has_password,false))
  ||appointment_system.provider_public_facts(p_session.provider_id)
$$;

-- The state of one of her sessions, read where the frozen rules need it: NULL while it can be used, otherwise
-- the reason for `session_ended` (`expired` after 8 hours, `idle` after an hour without use, `ended` for every
-- other end). `p_allow_must`: a session that must first set a password counts as usable (her door's status and
-- the password routes); never for her bookings.
CREATE FUNCTION appointment_system.provider_session_ended(p_session appointment_system.provider_sessions,p_allow_must boolean) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_session.token_digest IS NULL OR p_session.revoked_at IS NOT NULL THEN 'ended'
  WHEN p_session.expires_at<=clock_timestamp() THEN 'expired'
  WHEN p_session.last_used_at<=clock_timestamp()-interval '60 minutes' THEN 'idle'
  WHEN p_session.must_set_password AND NOT p_allow_must THEN 'ended'
  WHEN NOT EXISTS(SELECT 1 FROM appointment_system.control_product_state s WHERE s.singleton AND s.restore_generation=p_session.restore_generation)
   OR NOT EXISTS(SELECT 1 FROM appointment_system.provider_accounts a WHERE a.provider_id=p_session.provider_id
    AND a.credential_revision=p_session.credential_revision AND appointment_system.provider_account_open(a)) THEN 'ended'
 END
$$;

-- For 060's staff_scope (frozen, interfaces §2.5): her session, usable for her bookings, or NULL. With `p_touch`
-- one UPDATE ... RETURNING marks it used (two callers never deadlock; taken after the caller's 83124/4). It never
-- calls control_admission: her area survives the big switch's OFF (C11).
CREATE FUNCTION appointment_system.provider_session_check(p_session text,p_touch boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_row appointment_system.provider_sessions%ROWTYPE; v_instant timestamptz:=clock_timestamp();
BEGIN
 IF p_session IS NULL OR p_session !~ '^[a-f0-9]{64}$' OR appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN
  RETURN NULL; END IF;
 IF coalesce(p_touch,false) THEN
  UPDATE appointment_system.provider_sessions s SET last_used_at=v_instant
  FROM appointment_system.provider_accounts a,appointment_system.control_product_state p
  WHERE s.token_digest=p_session AND s.revoked_at IS NULL AND s.expires_at>v_instant AND s.last_used_at>v_instant-interval '60 minutes'
   AND NOT s.must_set_password AND a.provider_id=s.provider_id AND a.enabled AND a.credential_revision=s.credential_revision
   AND p.singleton AND p.restore_generation=s.restore_generation
   AND coalesce(appointment_system.provider_document_item(s.provider_id)->>'status','archived')<>'archived'
  RETURNING s.* INTO v_row;
 ELSE
  SELECT s.* INTO v_row FROM appointment_system.provider_sessions s
  JOIN appointment_system.provider_accounts a ON a.provider_id=s.provider_id AND a.enabled AND a.credential_revision=s.credential_revision
  JOIN appointment_system.control_product_state p ON p.singleton AND p.restore_generation=s.restore_generation
  WHERE s.token_digest=p_session AND s.revoked_at IS NULL AND s.expires_at>v_instant AND s.last_used_at>v_instant-interval '60 minutes'
   AND NOT s.must_set_password AND coalesce(appointment_system.provider_document_item(s.provider_id)->>'status','archived')<>'archived';
 END IF;
 IF v_row.token_digest IS NULL THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('provider_id',v_row.provider_id,'method',v_row.method,'code_only',v_row.code_only,
  'fresh',v_row.fresh_until>v_instant,'expires_at',v_row.expires_at);
END $$;

-- Shared input rules.
CREATE FUNCTION appointment_system.provider_hex(p_value text) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(p_value ~ '^[a-f0-9]{64}$',false)
$$;

CREATE FUNCTION appointment_system.provider_code_inputs(p_operation uuid,p_code_digest text,p_key_id text,p_sealed text) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT p_operation IS NOT NULL AND p_operation<>'00000000-0000-0000-0000-000000000000'::uuid
  AND appointment_system.provider_hex(p_code_digest) AND coalesce(p_key_id ~ '^[a-z0-9][a-z0-9_-]{0,31}$',false)
  AND coalesce(length(p_sealed) BETWEEN 100 AND 8192,false)
$$;

CREATE FUNCTION appointment_system.provider_device_valid(p_device text) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(length(p_device) BETWEEN 1 AND 40 AND p_device !~ '[[:cntrl:]]',false)
$$;

-- =====================================================================================================
-- 5. Her sign-in (the `provider` login; interfaces §2.5, §5.3).
-- =====================================================================================================

-- POST /api/provider/code/start. `p_turnstile` is 'verified' only after Python's passing Turnstile check (action
-- staff_code); a retry of a request already answered gets that answer. An unknown, disabled or archived number,
-- or one whose code way is off or paused (review RA-1), gets a silent challenge with the same answer and the same
-- limits (C16).
CREATE FUNCTION appointment_system.provider_code_start(p_operation uuid,p_attempt text,p_purpose text,p_phone text,p_phone_digest text,
 p_language text,p_turnstile text,p_source text,p_code_digest text,p_key_id text,p_sealed text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_spec jsonb; v_fingerprint text; v_replay jsonb; v_account appointment_system.provider_accounts%ROWTYPE; v_provider text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 v_spec:=appointment_system.current_business();
 IF v_spec->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF NOT appointment_system.provider_code_inputs(p_operation,p_code_digest,p_key_id,p_sealed)
  OR NOT appointment_system.provider_hex(p_attempt) OR NOT appointment_system.provider_hex(p_phone_digest)
  OR NOT appointment_system.provider_hex(p_source) OR p_purpose IS NULL OR p_purpose NOT IN ('sign_in','reset')
  OR p_phone IS NULL OR p_phone !~ '^\+[1-9][0-9]{6,14}$' OR p_language IS NULL OR NOT coalesce(v_spec->'languages' ? p_language,false)
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','start','attempt',p_attempt,'purpose',p_purpose,
  'phone',p_phone_digest,'language',p_language));
 v_replay:=appointment_system.provider_code_replay(p_operation,p_attempt,'start',v_fingerprint);
 IF v_replay IS NOT NULL THEN RETURN v_replay; END IF;
 IF p_turnstile IS DISTINCT FROM 'verified' THEN RETURN jsonb_build_object('code','turnstile_required'); END IF;
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE sign_in_phone=p_phone;
 IF FOUND AND v_account.code_off_at IS NULL AND NOT appointment_system.provider_pause_running(v_account.code_paused_until)
  AND appointment_system.provider_account_open(v_account) THEN
  v_provider:=v_account.provider_id; END IF;
 RETURN appointment_system.provider_issue_code(p_operation,p_attempt,p_purpose,v_provider,NULL,p_phone,p_phone_digest,p_source,p_language,
  true,p_code_digest,p_key_id,p_sealed,v_fingerprint);
END $_$;

-- POST /api/provider/code/resend: a new code for this browser's latest challenge while it lives (an ended or
-- expired challenge is never brought back: a restore or the owner's change ends it for good), at least 30 seconds
-- after the last one, at most 3 sends, within the limits. Tries are not reset.
CREATE FUNCTION appointment_system.provider_code_resend(p_operation uuid,p_attempt text,p_challenge uuid,p_code_digest text,p_key_id text,p_sealed text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_fingerprint text; v_replay jsonb; v_challenge appointment_system.provider_code_challenges%ROWTYPE;
 v_account appointment_system.provider_accounts%ROWTYPE; v_instant timestamptz:=clock_timestamp(); v_refusal jsonb; v_job uuid; v_result jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF NOT appointment_system.provider_code_inputs(p_operation,p_code_digest,p_key_id,p_sealed) OR NOT appointment_system.provider_hex(p_attempt)
  OR p_challenge IS NULL THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','resend','attempt',p_attempt,'challenge',p_challenge));
 v_replay:=appointment_system.provider_code_replay(p_operation,p_attempt,'resend',v_fingerprint);
 IF v_replay IS NOT NULL THEN RETURN v_replay; END IF;
 SELECT * INTO v_challenge FROM appointment_system.provider_code_challenges
 WHERE id=p_challenge AND attempt_digest=p_attempt AND purpose<>'number_change' FOR UPDATE;
 IF NOT FOUND OR v_challenge.verified_at IS NOT NULL OR v_challenge.expires_at<=v_instant
  OR EXISTS(SELECT 1 FROM appointment_system.provider_code_challenges n WHERE n.attempt_digest=p_attempt AND n.created_at>v_challenge.created_at)
 THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 IF v_challenge.attempts>=5 THEN RETURN jsonb_build_object('code','code_tries_used'); END IF;
 IF v_challenge.generation>=3 THEN RETURN jsonb_build_object('code','code_sends_used'); END IF;
 IF v_challenge.last_code_at>v_instant-interval '30 seconds' THEN
  RETURN jsonb_build_object('code','code_wait','retry_after',
   greatest(1,ceil(extract(epoch FROM v_challenge.last_code_at+interval '30 seconds'-v_instant))::integer)); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-code-source:'||v_challenge.source_digest,0));
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-code:'||v_challenge.phone_digest,0));
 v_refusal:=appointment_system.provider_code_refusal(p_attempt,v_challenge.phone_digest,v_challenge.source_digest,v_instant,true,false);
 IF v_refusal IS NOT NULL THEN RETURN v_refusal; END IF;
 IF v_challenge.provider_id IS NOT NULL THEN
  SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=v_challenge.provider_id;
  IF NOT FOUND OR NOT appointment_system.provider_account_open(v_account) OR v_account.code_off_at IS NOT NULL
   OR appointment_system.provider_pause_running(v_account.code_paused_until)
   OR v_account.sign_in_phone IS DISTINCT FROM v_challenge.phone THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 ELSIF appointment_system.provider_code_sendable(CASE WHEN v_challenge.purpose='reset' THEN 'resetCode' ELSE 'signinCode' END,
   v_challenge.language) IS NULL THEN RETURN jsonb_build_object('code','code_unavailable');
 END IF;
 BEGIN
  UPDATE appointment_system.provider_code_challenges SET generation=generation+1,code_digest=p_code_digest,digest_key_id=p_key_id,
   expires_at=v_instant+interval '10 minutes',last_code_at=v_instant WHERE id=v_challenge.id RETURNING * INTO v_challenge;
  IF v_challenge.provider_id IS NOT NULL THEN
   v_job:=appointment_system.queue_provider_code_sms(v_challenge.id,p_sealed);
   IF v_job IS NULL THEN RAISE EXCEPTION USING ERRCODE='PPC01',MESSAGE='provider code unavailable'; END IF;
  END IF;
  v_result:=appointment_system.provider_code_waiting(v_challenge,v_job);
  INSERT INTO appointment_system.provider_code_actions(operation_id,attempt_digest,challenge_id,action,input_digest,phone_digest,source_digest,
   sent,sms,result)
  VALUES(p_operation,p_attempt,v_challenge.id,'resend',v_fingerprint,v_challenge.phone_digest,v_challenge.source_digest,true,
   v_challenge.provider_id IS NOT NULL,v_result);
 EXCEPTION WHEN SQLSTATE 'PPC01' THEN RETURN jsonb_build_object('code','code_unavailable');
 END;
 RETURN v_result;
END $_$;

-- The digest key a check must use (the challenge's latest code was digested with it), for this browser's own
-- challenge only (or, for the owner's number check, his session's). Interfaces "Changes" 1: also granted to the
-- company login, which needs it for company_provider_number_check.
CREATE FUNCTION appointment_system.provider_code_key(p_attempt text,p_challenge uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider','company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb OR NOT appointment_system.provider_hex(p_attempt) THEN
  RETURN NULL; END IF;
 RETURN (SELECT digest_key_id FROM appointment_system.provider_code_challenges WHERE id=p_challenge AND attempt_digest=p_attempt);
END $$;

-- POST /api/provider/code/check: the code as Python's keyed digest; on a right code a session for `p_token` (the
-- keyed digest of the new token) and `p_csrf` (sha256 of its CSRF value). Purpose `invitation` uses the invitation
-- and activates her; `sign_in` on an invited account activates it and revokes the live invitation; `reset`, a
-- password way switched off by the cap and a password waiting after a restore ("confirm again", review RA-3) make a
-- session that must set a password first. A wrong code counts against her number's consecutive cap (50: the code
-- way off, or paused when it is her last way in, provider_way_capped; review RA-1).
CREATE FUNCTION appointment_system.provider_code_check(p_operation uuid,p_attempt text,p_challenge uuid,p_code_digest text,p_token text,
 p_csrf text,p_device text,p_source text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_fingerprint text; v_action appointment_system.provider_code_actions%ROWTYPE; v_challenge appointment_system.provider_code_challenges%ROWTYPE;
 v_account appointment_system.provider_accounts%ROWTYPE; v_invitation appointment_system.provider_invitations%ROWTYPE;
 v_session appointment_system.provider_sessions%ROWTYPE; v_instant timestamptz:=clock_timestamp(); v_refusal jsonb; v_result jsonb;
 v_method text; v_must boolean; v_invitation_id uuid;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR p_challenge IS NULL
  OR NOT appointment_system.provider_hex(p_attempt) OR NOT appointment_system.provider_hex(p_code_digest)
  OR NOT appointment_system.provider_hex(p_token) OR NOT appointment_system.provider_hex(p_csrf)
  OR NOT appointment_system.provider_device_valid(p_device) OR NOT appointment_system.provider_hex(p_source)
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','check','attempt',p_attempt,'challenge',p_challenge,
  'code_digest',p_code_digest));
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-operation:'||p_operation::text,0));
 SELECT * INTO v_action FROM appointment_system.provider_code_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF v_action.attempt_digest<>p_attempt OR v_action.action<>'check' OR v_action.input_digest<>v_fingerprint THEN
   RETURN jsonb_build_object('code','request_conflict'); END IF;
  IF v_action.result->>'code' IS DISTINCT FROM 'signed_in' THEN RETURN v_action.result; END IF;
  -- The same check again after a lost answer: a session for this request's own token, while the first one lives.
  SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=v_action.result->>'provider_id' FOR UPDATE;
  SELECT * INTO v_session FROM appointment_system.provider_sessions WHERE token_digest=v_action.session_digest;
  IF NOT FOUND OR appointment_system.provider_session_ended(v_session,true) IS NOT NULL THEN
   RETURN jsonb_build_object('code','code_expired'); END IF;
  IF p_token<>v_session.token_digest THEN
   BEGIN
    INSERT INTO appointment_system.provider_sessions(token_digest,provider_id,csrf_hash,method,code_only,must_set_password,restore_generation,
     credential_revision,created_at,expires_at,fresh_until,last_used_at,device_label,source_digest)
    VALUES(p_token,v_session.provider_id,p_csrf,v_session.method,v_session.code_only,v_session.must_set_password,v_session.restore_generation,
     v_session.credential_revision,v_session.created_at,v_session.expires_at,v_session.fresh_until,v_instant,p_device,p_source);
   EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
   END;
  END IF;
  RETURN v_action.result;
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.provider_security_events WHERE operation_id=p_operation) THEN
  RETURN jsonb_build_object('code','request_conflict'); END IF;
 SELECT * INTO v_challenge FROM appointment_system.provider_code_challenges
 WHERE id=p_challenge AND attempt_digest=p_attempt AND purpose<>'number_change' FOR UPDATE;
 IF NOT FOUND OR v_challenge.verified_at IS NOT NULL
  OR EXISTS(SELECT 1 FROM appointment_system.provider_code_challenges n WHERE n.attempt_digest=p_attempt AND n.created_at>v_challenge.created_at)
 THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-code:'||v_challenge.phone_digest,0));
 IF v_challenge.attempts>=5 THEN RETURN jsonb_build_object('code','code_tries_used'); END IF;
 v_refusal:=appointment_system.provider_code_refusal(p_attempt,v_challenge.phone_digest,v_challenge.source_digest,v_instant,false,false);
 IF v_refusal IS NOT NULL THEN RETURN v_refusal; END IF;
 IF v_challenge.expires_at<=v_instant THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 v_method:=CASE v_challenge.purpose WHEN 'sign_in' THEN 'code' ELSE v_challenge.purpose END;
 IF v_challenge.provider_id IS NULL OR v_challenge.code_digest IS DISTINCT FROM p_code_digest THEN
  UPDATE appointment_system.provider_code_challenges SET attempts=attempts+1 WHERE id=v_challenge.id RETURNING * INTO v_challenge;
  IF v_challenge.provider_id IS NOT NULL THEN
   -- A try while her code way is paused cannot succeed and is not counted (review RA-1).
   UPDATE appointment_system.provider_accounts SET code_failures=least(50,code_failures+1)
   WHERE provider_id=v_challenge.provider_id AND NOT appointment_system.provider_pause_running(code_paused_until)
   RETURNING * INTO v_account;
   IF FOUND AND v_account.code_failures>=50 AND v_account.code_off_at IS NULL THEN
    PERFORM appointment_system.provider_way_capped(v_account.provider_id,'code',v_instant);
   END IF;
  END IF;
  PERFORM appointment_system.provider_sign_in_record(v_challenge.provider_id,v_method,'wrong',p_device,p_source);
  v_result:=jsonb_build_object('code','code_wrong','tries_left',5-v_challenge.attempts);
  INSERT INTO appointment_system.provider_code_actions(operation_id,attempt_digest,challenge_id,action,input_digest,phone_digest,source_digest,
   wrong,result)
  VALUES(p_operation,p_attempt,v_challenge.id,'check',v_fingerprint,v_challenge.phone_digest,p_source,true,v_result);
  RETURN v_result;
 END IF;
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=v_challenge.provider_id FOR UPDATE;
 IF NOT FOUND OR NOT appointment_system.provider_account_open(v_account) OR v_account.code_off_at IS NOT NULL
  OR appointment_system.provider_pause_running(v_account.code_paused_until)
  OR v_account.sign_in_phone IS DISTINCT FROM v_challenge.phone THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 IF v_challenge.purpose='invitation' THEN
  SELECT * INTO v_invitation FROM appointment_system.provider_invitations WHERE id=v_challenge.invitation_id FOR UPDATE;
  IF NOT FOUND OR v_invitation.provider_id<>v_account.provider_id OR v_invitation.used_at IS NOT NULL OR v_invitation.revoked_at IS NOT NULL
   OR v_invitation.expires_at<=v_instant THEN RETURN jsonb_build_object('code','code_expired'); END IF;
  UPDATE appointment_system.provider_invitations SET used_at=v_instant WHERE id=v_invitation.id;
 END IF;
 IF v_account.activated_at IS NULL THEN
  PERFORM appointment_system.provider_record_security_event(v_account.provider_id,'activated','provider',
   jsonb_build_object('by',CASE WHEN v_challenge.purpose='invitation' THEN 'invitation' ELSE 'code' END));
  FOR v_invitation_id IN UPDATE appointment_system.provider_invitations SET revoked_at=v_instant,revoked_reason='activated_by_code'
   WHERE provider_id=v_account.provider_id AND used_at IS NULL AND revoked_at IS NULL RETURNING id LOOP
   PERFORM appointment_system.provider_record_security_event(v_account.provider_id,'invitation_revoked','provider',
    jsonb_build_object('why','activated_by_code'));
  END LOOP;
  -- Once she is in, no invitation message of hers is still worth sending (their sealed values are erased).
  UPDATE appointment_system.message_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,values_ciphertext=NULL,
   last_error_code='message_invitation_ended'
  WHERE subject='account' AND provider_id=v_account.provider_id AND state IN ('pending','held');
 END IF;
 -- A password way switched off by its cap, or waiting after a restore (review RA-3, plan C29: the copy's password may
 -- be one she replaced because it leaked), comes back only through a new password: this session must set one first,
 -- and the way stays off until provider_set_password saves it.
 v_must:=v_challenge.purpose='reset' OR coalesce(v_account.password_off_reason IN ('cap','restore'),false);
 UPDATE appointment_system.provider_accounts SET code_failures=0,code_paused_until=NULL,last_sign_in_at=v_instant,
  activated_at=coalesce(activated_at,v_instant),changed_at=v_instant
 WHERE provider_id=v_account.provider_id RETURNING * INTO v_account;
 BEGIN
  v_session:=appointment_system.provider_new_session(v_account.provider_id,p_token,p_csrf,v_method,v_must,v_account.credential_revision,p_device,p_source);
 EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
 END;
 UPDATE appointment_system.provider_code_challenges SET verified_at=v_instant WHERE id=v_challenge.id;
 PERFORM appointment_system.provider_sign_in_record(v_account.provider_id,v_method,'signed_in',p_device,p_source);
 v_result:=appointment_system.provider_signed_in(v_session,v_account.password_hash IS NOT NULL);
 INSERT INTO appointment_system.provider_code_actions(operation_id,attempt_digest,challenge_id,action,input_digest,phone_digest,source_digest,
  session_digest,result)
 VALUES(p_operation,p_attempt,v_challenge.id,'check',v_fingerprint,v_challenge.phone_digest,p_source,p_token,v_result);
 RETURN v_result;
END $_$;

-- POST /api/provider/sign-in, first half: the stored hash or null, and an attempt. The pauses count wrong tries
-- by digest whether the username exists or not: 5 for one username from one source in 15 minutes pause that
-- username from that source; 30 for one username from anywhere pause it everywhere; 20 tries from one source in
-- an hour pause the source. The hash is null for an unknown, code-only, disabled, archived, capped or paused
-- (review RA-1) account, so Python checks against its dummy hash and the answer is the same as for a wrong password
-- (C16, OWASP).
CREATE FUNCTION appointment_system.provider_password_begin(p_username text,p_username_digest text,p_source text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_instant timestamptz:=clock_timestamp(); v_edge timestamptz; v_account appointment_system.provider_accounts%ROWTYPE;
 v_attempt uuid; v_hash text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF NOT appointment_system.provider_hex(p_username_digest) OR NOT appointment_system.provider_hex(p_source) OR p_username IS NULL
  OR length(p_username)>128 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-password:'||d,0)) FROM unnest(ARRAY[p_username_digest,p_source]) d ORDER BY d;
 SELECT created_at INTO v_edge FROM appointment_system.provider_password_attempts
 WHERE source_digest=p_source AND created_at>v_instant-interval '1 hour' ORDER BY created_at DESC OFFSET 19 LIMIT 1;
 IF FOUND THEN RETURN jsonb_build_object('code','please_wait','retry_after',
  greatest(1,ceil(extract(epoch FROM v_edge+interval '1 hour'-v_instant))::integer)); END IF;
 SELECT created_at INTO v_edge FROM appointment_system.provider_password_attempts
 WHERE username_digest=p_username_digest AND source_digest=p_source AND consumed_at IS NOT NULL AND NOT success
  AND created_at>v_instant-interval '15 minutes' ORDER BY created_at DESC OFFSET 4 LIMIT 1;
 IF NOT FOUND THEN
  SELECT created_at INTO v_edge FROM appointment_system.provider_password_attempts
  WHERE username_digest=p_username_digest AND consumed_at IS NOT NULL AND NOT success
   AND created_at>v_instant-interval '15 minutes' ORDER BY created_at DESC OFFSET 29 LIMIT 1;
 END IF;
 IF FOUND THEN RETURN jsonb_build_object('code','password_paused','retry_after',
  greatest(1,ceil(extract(epoch FROM v_edge+interval '15 minutes'-v_instant))::integer)); END IF;
 IF p_username ~ '^[a-z0-9][a-z0-9_.-]{2,63}$' THEN
  SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE username=p_username;
 END IF;
 IF v_account.provider_id IS NOT NULL AND appointment_system.provider_account_open(v_account)
  AND (v_account.password_off_reason IS NULL OR v_account.password_off_reason='restore')
  AND NOT appointment_system.provider_pause_running(v_account.password_paused_until) THEN v_hash:=v_account.password_hash; END IF;
 INSERT INTO appointment_system.provider_password_attempts(provider_id,credential_revision,username_digest,source_digest,created_at,expires_at)
 VALUES(v_account.provider_id,v_account.credential_revision,p_username_digest,p_source,v_instant,v_instant+interval '1 minute')
 RETURNING id INTO v_attempt;
 RETURN jsonb_build_object('attempt_id',v_attempt,'credential_revision',v_account.credential_revision,'password_hash',v_hash);
END $_$;

-- POST /api/provider/sign-in, second half: Python's verdict. A right password on a usable account makes a session
-- (method `password`), clears the consecutive count and, when her code way was off, switches it back on. A right
-- password while a restore asks to confirm again answers `code_needed` (no session; D13). Anything else is
-- `sign_in_failed` with the tries left from this source; a wrong password on an account with a password counts
-- towards the cap (50 in a row: the password way off, event `password_way_off`; or, when her code way cannot let
-- her in, a 24-hour pause, event `password_way_paused`, provider_way_capped; review RA-1). A right password also
-- ends a pause of either way.
CREATE FUNCTION appointment_system.provider_password_finish(p_attempt uuid,p_revision bigint,p_verified boolean,p_token text,p_csrf text,
 p_device text,p_source text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_instant timestamptz:=clock_timestamp(); v_attempt appointment_system.provider_password_attempts%ROWTYPE;
 v_account appointment_system.provider_accounts%ROWTYPE; v_usable boolean:=false; v_here integer; v_all integer; v_outcome text;
 v_session appointment_system.provider_sessions%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF p_attempt IS NULL OR NOT appointment_system.provider_hex(p_token) OR NOT appointment_system.provider_hex(p_csrf)
  OR NOT appointment_system.provider_device_valid(p_device) OR NOT appointment_system.provider_hex(p_source)
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 SELECT * INTO v_attempt FROM appointment_system.provider_password_attempts WHERE id=p_attempt;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','sign_in_failed','tries_left',0); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-password:'||d,0))
 FROM unnest(ARRAY[v_attempt.username_digest,v_attempt.source_digest]) d ORDER BY d;
 IF v_attempt.provider_id IS NOT NULL THEN
  SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=v_attempt.provider_id FOR UPDATE;
 END IF;
 SELECT * INTO v_attempt FROM appointment_system.provider_password_attempts WHERE id=p_attempt FOR UPDATE;
 IF v_attempt.consumed_at IS NULL THEN
  UPDATE appointment_system.provider_password_attempts SET consumed_at=v_instant WHERE id=p_attempt;
  v_usable:=v_attempt.expires_at>v_instant AND v_account.provider_id IS NOT NULL AND appointment_system.provider_account_open(v_account)
   AND v_account.password_hash IS NOT NULL AND (v_account.password_off_reason IS NULL OR v_account.password_off_reason='restore')
   AND NOT appointment_system.provider_pause_running(v_account.password_paused_until)
   AND v_account.credential_revision=v_attempt.credential_revision AND p_revision IS NOT DISTINCT FROM v_attempt.credential_revision;
  IF v_usable AND p_verified IS TRUE THEN
   UPDATE appointment_system.provider_password_attempts SET success=true WHERE id=p_attempt;
   IF v_account.password_off_reason='restore' THEN
    UPDATE appointment_system.provider_accounts SET password_failures=0 WHERE provider_id=v_account.provider_id;
    PERFORM appointment_system.provider_sign_in_record(v_account.provider_id,'password','code_needed',p_device,p_source);
    RETURN jsonb_build_object('code','code_needed');
   END IF;
   IF v_account.code_off_at IS NOT NULL THEN
    PERFORM appointment_system.provider_record_security_event(v_account.provider_id,'code_way_on','provider',jsonb_build_object('by','password'));
   END IF;
   UPDATE appointment_system.provider_accounts SET password_failures=0,password_paused_until=NULL,code_off_at=NULL,code_failures=0,
    code_paused_until=NULL,last_sign_in_at=v_instant,activated_at=coalesce(activated_at,v_instant),changed_at=v_instant
   WHERE provider_id=v_account.provider_id RETURNING * INTO v_account;
   BEGIN
    v_session:=appointment_system.provider_new_session(v_account.provider_id,p_token,p_csrf,'password',false,v_account.credential_revision,
     p_device,p_source);
   EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','sign_in_failed','tries_left',0);
   END;
   PERFORM appointment_system.provider_sign_in_record(v_account.provider_id,'password','signed_in',p_device,p_source);
   RETURN appointment_system.provider_signed_in(v_session,true);
  END IF;
  -- A try while her password way is paused cannot succeed and is not counted (review RA-1).
  IF v_account.provider_id IS NOT NULL AND v_account.password_hash IS NOT NULL AND appointment_system.provider_account_open(v_account)
   AND (v_account.password_off_reason IS NULL OR v_account.password_off_reason='restore')
   AND NOT appointment_system.provider_pause_running(v_account.password_paused_until) THEN
   UPDATE appointment_system.provider_accounts SET password_failures=least(50,password_failures+1)
   WHERE provider_id=v_account.provider_id RETURNING * INTO v_account;
   IF v_account.password_failures>=50 THEN
    PERFORM appointment_system.provider_way_capped(v_account.provider_id,'password',v_instant);
   END IF;
  END IF;
 END IF;
 SELECT count(*) INTO v_here FROM appointment_system.provider_password_attempts
 WHERE username_digest=v_attempt.username_digest AND source_digest=v_attempt.source_digest AND consumed_at IS NOT NULL AND NOT success
  AND created_at>v_instant-interval '15 minutes';
 SELECT count(*) INTO v_all FROM appointment_system.provider_password_attempts
 WHERE username_digest=v_attempt.username_digest AND consumed_at IS NOT NULL AND NOT success AND created_at>v_instant-interval '15 minutes';
 v_outcome:=CASE WHEN v_here>=5 OR v_all>=30 THEN 'paused'
  WHEN v_account.provider_id IS NOT NULL AND NOT v_usable AND p_verified IS NOT TRUE AND (v_account.password_hash IS NULL
   OR NOT appointment_system.provider_account_open(v_account) OR v_account.password_off_reason='cap'
   OR appointment_system.provider_pause_running(v_account.password_paused_until)) THEN 'unavailable' ELSE 'wrong' END;
 PERFORM appointment_system.provider_sign_in_record(v_attempt.provider_id,'password',v_outcome,p_device,p_source);
 RETURN jsonb_build_object('code','sign_in_failed','tries_left',greatest(0,5-v_here));
END $_$;

-- POST /api/provider/invitation/open: the page sends "<provider>-<secret>" as Python's keyed digest; the answer
-- says only valid (with her first name and language) or unavailable (unknown, expired, used, revoked, a disabled
-- or archived astrologer, or no sign-in number: one answer). A valid opening binds the invitation to this browser.
CREATE FUNCTION appointment_system.provider_invitation_open(p_attempt text,p_provider text,p_secret_digest text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_invitation appointment_system.provider_invitations%ROWTYPE; v_account appointment_system.provider_accounts%ROWTYPE; v_facts jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF NOT appointment_system.provider_hex(p_attempt) OR NOT appointment_system.provider_hex(p_secret_digest)
  OR coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' THEN RETURN jsonb_build_object('code','invitation_unavailable'); END IF;
 -- A wrong secret takes no lock at all; a right one locks her account row before the invitation (the lock order).
 IF NOT EXISTS(SELECT 1 FROM appointment_system.provider_invitations WHERE secret_digest=p_secret_digest AND provider_id=p_provider) THEN
  RETURN jsonb_build_object('code','invitation_unavailable'); END IF;
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=p_provider FOR UPDATE;
 SELECT * INTO v_invitation FROM appointment_system.provider_invitations WHERE secret_digest=p_secret_digest AND provider_id=p_provider FOR UPDATE;
 IF NOT FOUND OR v_invitation.used_at IS NOT NULL OR v_invitation.revoked_at IS NOT NULL OR v_invitation.expires_at<=clock_timestamp()
  OR v_account.provider_id IS NULL OR NOT appointment_system.provider_account_open(v_account) OR v_account.sign_in_phone IS NULL
 THEN RETURN jsonb_build_object('code','invitation_unavailable'); END IF;
 UPDATE appointment_system.provider_invitations SET opened_at=coalesce(opened_at,clock_timestamp()),attempt_digest=p_attempt
 WHERE id=v_invitation.id;
 v_facts:=appointment_system.provider_public_facts(p_provider);
 RETURN jsonb_build_object('code','invitation_valid','first_name',v_facts->'first_name','language',v_facts->'language');
END $_$;

-- POST /api/provider/invitation/code: a code to her registered number for the invitation this browser opened
-- (purpose `invitation`); then code/check signs her in. Turnstile as every start (D12).
CREATE FUNCTION appointment_system.provider_invitation_code(p_operation uuid,p_attempt text,p_language text,p_turnstile text,p_source text,
 p_code_digest text,p_key_id text,p_sealed text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_spec jsonb; v_fingerprint text; v_replay jsonb; v_invitation appointment_system.provider_invitations%ROWTYPE;
 v_account appointment_system.provider_accounts%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 v_spec:=appointment_system.current_business();
 IF v_spec->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF NOT appointment_system.provider_code_inputs(p_operation,p_code_digest,p_key_id,p_sealed) OR NOT appointment_system.provider_hex(p_attempt)
  OR NOT appointment_system.provider_hex(p_source) OR p_language IS NULL OR NOT coalesce(v_spec->'languages' ? p_language,false)
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','start','attempt',p_attempt,'purpose','invitation',
  'language',p_language));
 v_replay:=appointment_system.provider_code_replay(p_operation,p_attempt,'start',v_fingerprint);
 IF v_replay IS NOT NULL THEN RETURN v_replay; END IF;
 IF p_turnstile IS DISTINCT FROM 'verified' THEN RETURN jsonb_build_object('code','turnstile_required'); END IF;
 SELECT * INTO v_invitation FROM appointment_system.provider_invitations WHERE attempt_digest=p_attempt AND used_at IS NULL
  AND revoked_at IS NULL AND expires_at>clock_timestamp() ORDER BY opened_at DESC,id LIMIT 1;
 IF FOUND THEN SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=v_invitation.provider_id; END IF;
 IF v_invitation.id IS NULL OR v_account.provider_id IS NULL OR NOT appointment_system.provider_account_open(v_account)
  OR v_account.sign_in_phone IS NULL THEN RETURN jsonb_build_object('code','invitation_unavailable'); END IF;
 RETURN appointment_system.provider_issue_code(p_operation,p_attempt,'invitation',
  CASE WHEN v_account.code_off_at IS NULL AND NOT appointment_system.provider_pause_running(v_account.code_paused_until)
   THEN v_account.provider_id END,v_invitation.id,v_account.sign_in_phone,
  v_account.sign_in_phone_digest,p_source,p_language,true,p_code_digest,p_key_id,p_sealed,v_fingerprint);
END $_$;

-- GET /api/provider/status (and every route's session read): signed in, with her names, language, method, the
-- session's end, its idle end and freshness, whether it must set a password and whether she has one; or
-- `session_ended` with its reason. Marks the session used.
CREATE FUNCTION appointment_system.provider_session_status(p_session text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_session appointment_system.provider_sessions%ROWTYPE; v_reason text; v_instant timestamptz:=clock_timestamp();
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF appointment_system.provider_hex(p_session) THEN
  SELECT * INTO v_session FROM appointment_system.provider_sessions WHERE token_digest=p_session;
 END IF;
 v_reason:=appointment_system.provider_session_ended(v_session,true);
 IF v_reason IS NOT NULL THEN RETURN jsonb_build_object('code','session_ended','reason',v_reason); END IF;
 UPDATE appointment_system.provider_sessions SET last_used_at=v_instant WHERE token_digest=p_session AND revoked_at IS NULL
 RETURNING * INTO v_session;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','session_ended','reason','ended'); END IF;
 RETURN appointment_system.provider_signed_in(v_session,
   (SELECT password_hash IS NOT NULL FROM appointment_system.provider_accounts WHERE provider_id=v_session.provider_id))
  ||jsonb_build_object('idle_until',v_session.last_used_at+interval '60 minutes','fresh_until',v_session.fresh_until);
END $_$;

-- Her own words for Python's password rule (interfaces §12.1): username, every name of hers in the document, her
-- sign-in number. A fresh session only (signed in within 10 minutes, or just through a code).
CREATE FUNCTION appointment_system.provider_password_context(p_session text,p_csrf text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_session appointment_system.provider_sessions%ROWTYPE; v_reason text; v_account appointment_system.provider_accounts%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF appointment_system.provider_hex(p_session) THEN
  SELECT * INTO v_session FROM appointment_system.provider_sessions WHERE token_digest=p_session;
 END IF;
 v_reason:=appointment_system.provider_session_ended(v_session,true);
 IF v_reason IS NOT NULL THEN RETURN jsonb_build_object('code','session_ended','reason',v_reason); END IF;
 IF p_csrf IS DISTINCT FROM v_session.csrf_hash THEN RETURN jsonb_build_object('code','request_rejected'); END IF;
 IF v_session.fresh_until<=clock_timestamp() THEN RETURN jsonb_build_object('code','fresh_required'); END IF;
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=v_session.provider_id;
 RETURN jsonb_build_object('code','ok','username',v_account.username,'sign_in_phone',v_account.sign_in_phone,
  'names',coalesce((SELECT jsonb_agg(n.value ORDER BY n.key) FROM jsonb_each_text(
    CASE WHEN jsonb_typeof(appointment_system.provider_document_item(v_session.provider_id)->'names')='object'
     THEN appointment_system.provider_document_item(v_session.provider_id)->'names' ELSE '{}'::jsonb END) n),'[]'::jsonb));
END $_$;

-- POST /api/provider/password: the new Argon2id hash Python made after the rule passed. A fresh session only; her
-- other sessions end (`password_changed`), this one keeps going without `must_set_password`, a switched-off or
-- restore-waiting password way comes back on (event `password_way_on`), a pause of it ends, the revision grows. Event `password_set` or `password_changed` with `code_only`
-- (a password set from a session that came only through a code is shown to the owner, I7).
CREATE FUNCTION appointment_system.provider_set_password(p_session text,p_csrf text,p_operation uuid,p_hash text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_fingerprint text; v_replay jsonb; v_session appointment_system.provider_sessions%ROWTYPE; v_reason text;
 v_account appointment_system.provider_accounts%ROWTYPE; v_instant timestamptz:=clock_timestamp(); v_first boolean; v_capped boolean;
 v_result jsonb:=jsonb_build_object('code','password_saved');
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR NOT appointment_system.provider_hex(p_session)
  OR coalesce(p_hash,'') !~ '^\$argon2id\$v=19\$m=19456,t=2,p=1\$[A-Za-z0-9+/]{22}\$[A-Za-z0-9+/]{43}$'
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 -- The hash is new on every try (its salt), so a retry of the same request differs only by it.
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','password','session',p_session));
 v_replay:=appointment_system.provider_operation_replay(p_operation,v_fingerprint);
 IF v_replay IS NOT NULL THEN RETURN v_replay; END IF;
 SELECT * INTO v_session FROM appointment_system.provider_sessions WHERE token_digest=p_session;
 IF FOUND THEN SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=v_session.provider_id FOR UPDATE; END IF;
 SELECT * INTO v_session FROM appointment_system.provider_sessions WHERE token_digest=p_session FOR UPDATE;
 v_reason:=appointment_system.provider_session_ended(v_session,true);
 IF v_reason IS NOT NULL THEN RETURN jsonb_build_object('code','session_ended','reason',v_reason); END IF;
 IF p_csrf IS DISTINCT FROM v_session.csrf_hash THEN RETURN jsonb_build_object('code','request_rejected'); END IF;
 IF v_session.fresh_until<=v_instant THEN RETURN jsonb_build_object('code','fresh_required'); END IF;
 v_first:=v_account.password_hash IS NULL;
 -- Review RA-3: a password waiting after a restore comes back on here too, through the new password.
 v_capped:=coalesce(v_account.password_off_reason IN ('cap','restore'),false);
 UPDATE appointment_system.provider_accounts SET password_hash=p_hash,password_set_at=v_instant,credential_revision=credential_revision+1,
  password_failures=0,password_off_at=NULL,password_off_reason=NULL,password_paused_until=NULL,changed_at=v_instant
 WHERE provider_id=v_account.provider_id RETURNING * INTO v_account;
 UPDATE appointment_system.provider_sessions SET revoked_at=v_instant,revoked_reason='password_changed'
 WHERE provider_id=v_account.provider_id AND revoked_at IS NULL AND token_digest<>p_session;
 UPDATE appointment_system.provider_sessions SET credential_revision=v_account.credential_revision,must_set_password=false,last_used_at=v_instant
 WHERE token_digest=p_session;
 PERFORM appointment_system.provider_record_operation(v_account.provider_id,CASE WHEN v_first THEN 'password_set' ELSE 'password_changed' END,
  'provider',jsonb_build_object('code_only',v_session.code_only),p_operation,v_fingerprint,v_result);
 IF v_capped THEN
  PERFORM appointment_system.provider_record_security_event(v_account.provider_id,'password_way_on','provider',jsonb_build_object('by','code'));
 END IF;
 RETURN v_result;
END $_$;

-- POST /api/provider/sign-out and /sign-out-everywhere: this session ends; "everywhere" ends every session of hers
-- (event `signed_out_everywhere`), only from a session that can still be used. Always `signed_out` for an unknown
-- or ended session; `request_rejected` when the CSRF value does not match.
CREATE FUNCTION appointment_system.provider_sign_out(p_session text,p_csrf text,p_everywhere boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_session appointment_system.provider_sessions%ROWTYPE; v_instant timestamptz:=clock_timestamp();
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF NOT appointment_system.provider_hex(p_session) THEN RETURN jsonb_build_object('code','signed_out'); END IF;
 SELECT * INTO v_session FROM appointment_system.provider_sessions WHERE token_digest=p_session;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','signed_out'); END IF;
 IF p_csrf IS DISTINCT FROM v_session.csrf_hash THEN RETURN jsonb_build_object('code','request_rejected'); END IF;
 PERFORM 1 FROM appointment_system.provider_accounts WHERE provider_id=v_session.provider_id FOR UPDATE;
 SELECT * INTO v_session FROM appointment_system.provider_sessions WHERE token_digest=p_session FOR UPDATE;
 IF coalesce(p_everywhere,false) AND appointment_system.provider_session_ended(v_session,true) IS NULL THEN
  UPDATE appointment_system.provider_sessions SET revoked_at=v_instant,revoked_reason='everywhere'
  WHERE provider_id=v_session.provider_id AND revoked_at IS NULL;
  PERFORM appointment_system.provider_record_security_event(v_session.provider_id,'signed_out_everywhere','provider','{}'::jsonb);
 ELSIF v_session.revoked_at IS NULL THEN
  UPDATE appointment_system.provider_sessions SET revoked_at=v_instant,revoked_reason='signed_out' WHERE token_digest=p_session;
 END IF;
 RETURN jsonb_build_object('code','signed_out');
END $_$;

-- =====================================================================================================
-- 6. The owner's administration of her sign-in (the `company` login; interfaces §2.5, §5.4). Each starts with his
-- company session (a rejected one raises P0401: company_session_required); every change needs a fresh one
-- (`fresh_required` otherwise) and its CSRF value; request ids are idempotent.
-- =====================================================================================================

-- GET /api/company/providers/{provider}/sign-in.
CREATE FUNCTION appointment_system.company_provider_sign_in(p_session text,p_provider text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_account appointment_system.provider_accounts%ROWTYPE; v_invitation appointment_system.provider_invitations%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.control_authorize(p_session,'service_controller');
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF appointment_system.provider_document_item(p_provider) IS NULL THEN RETURN jsonb_build_object('code','provider_unavailable'); END IF;
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=p_provider;
 SELECT * INTO v_invitation FROM appointment_system.provider_invitations WHERE provider_id=p_provider AND used_at IS NULL AND revoked_at IS NULL;
 RETURN jsonb_build_object('code','ok','provider_id',p_provider,'username',v_account.username,'sign_in_phone',v_account.sign_in_phone,
  'state',CASE WHEN v_account.provider_id IS NULL THEN 'none' WHEN NOT v_account.enabled THEN 'disabled'
   WHEN v_account.activated_at IS NOT NULL THEN 'active' WHEN v_account.invited_at IS NOT NULL THEN 'invited' ELSE 'none' END,
  'invited_at',v_account.invited_at,'invitation_expires_at',v_invitation.expires_at,'activated_at',v_account.activated_at,
  'last_sign_in_at',v_account.last_sign_in_at,'has_password',coalesce(v_account.password_hash IS NOT NULL,false),
  'password_way',CASE WHEN v_account.password_off_at IS NOT NULL THEN 'off' ELSE 'on' END,
  'code_way',CASE WHEN v_account.code_off_at IS NOT NULL OR v_account.sign_in_phone IS NULL THEN 'off' ELSE 'on' END,
  -- Review RA-1 (additive): the end of a running pause of either way, else null.
  'password_paused_until',CASE WHEN appointment_system.provider_pause_running(v_account.password_paused_until)
   THEN v_account.password_paused_until END,
  'code_paused_until',CASE WHEN appointment_system.provider_pause_running(v_account.code_paused_until) THEN v_account.code_paused_until END);
END $_$;

-- POST …/sign-in/username: her username, never one of the company's (both writers take the same lock, A2's too).
CREATE FUNCTION appointment_system.company_save_provider_username(p_session text,p_csrf text,p_operation uuid,p_provider text,p_username text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_owner jsonb; v_fingerprint text; v_replay jsonb; v_item jsonb; v_account appointment_system.provider_accounts%ROWTYPE;
 v_result jsonb:=jsonb_build_object('code','saved');
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.provider_hex(p_csrf) THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_owner:=appointment_system.provider_owner_session(p_session,p_csrf);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$'
  OR coalesce(p_username,'') !~ '^[a-z0-9][a-z0-9_.-]{2,63}$' THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','username','provider',p_provider,'username',p_username));
 v_replay:=appointment_system.provider_operation_replay(p_operation,v_fingerprint);
 IF v_replay IS NOT NULL THEN RETURN v_replay; END IF;
 IF NOT (v_owner->>'fresh')::boolean THEN RETURN jsonb_build_object('code','fresh_required'); END IF;
 v_item:=appointment_system.provider_document_item(p_provider);
 IF v_item IS NULL OR v_item->>'status'='archived' THEN RETURN jsonb_build_object('code','provider_unavailable'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('account-username:'||p_username,0));
 IF EXISTS(SELECT 1 FROM appointment_system.company_credentials WHERE username=p_username)
  OR EXISTS(SELECT 1 FROM appointment_system.provider_accounts WHERE username=p_username AND provider_id<>p_provider) THEN
  RETURN jsonb_build_object('code','username_taken'); END IF;
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=p_provider FOR UPDATE;
 IF NOT FOUND THEN
  INSERT INTO appointment_system.provider_accounts(provider_id,username) VALUES(p_provider,p_username);
  RETURN appointment_system.provider_record_operation(p_provider,'account_created','owner','{}'::jsonb,p_operation,v_fingerprint,v_result);
 END IF;
 IF v_account.username IS NOT DISTINCT FROM p_username THEN RETURN v_result; END IF;
 UPDATE appointment_system.provider_accounts SET username=p_username,changed_at=clock_timestamp() WHERE provider_id=p_provider;
 RETURN appointment_system.provider_record_operation(p_provider,'username_changed','owner',
  jsonb_build_object('first',v_account.username IS NULL),p_operation,v_fingerprint,v_result);
END $_$;

-- POST …/sign-in/number/start: a code in English to the new number (the owner reads it with her on the phone,
-- chunk 32 §7.6), bound to his session; the per-number and site limits apply.
CREATE FUNCTION appointment_system.company_provider_number_start(p_session text,p_csrf text,p_operation uuid,p_provider text,p_phone text,
 p_phone_digest text,p_code_digest text,p_key_id text,p_sealed text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_owner jsonb; v_fingerprint text; v_replay jsonb; v_item jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.provider_hex(p_csrf) THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_owner:=appointment_system.provider_owner_session(p_session,p_csrf);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF NOT appointment_system.provider_code_inputs(p_operation,p_code_digest,p_key_id,p_sealed) OR NOT appointment_system.provider_hex(p_session)
  OR NOT appointment_system.provider_hex(p_phone_digest) OR coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$'
  OR coalesce(p_phone,'') !~ '^\+[1-9][0-9]{6,14}$' THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','number_start','provider',p_provider,'phone',p_phone_digest));
 v_replay:=appointment_system.provider_code_replay(p_operation,p_session,'start',v_fingerprint);
 IF v_replay IS NOT NULL THEN RETURN v_replay; END IF;
 IF NOT (v_owner->>'fresh')::boolean THEN RETURN jsonb_build_object('code','fresh_required'); END IF;
 v_item:=appointment_system.provider_document_item(p_provider);
 IF v_item IS NULL OR v_item->>'status'='archived' THEN RETURN jsonb_build_object('code','provider_unavailable'); END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.provider_accounts WHERE sign_in_phone=p_phone AND provider_id<>p_provider) THEN
  RETURN jsonb_build_object('code','number_taken'); END IF;
 RETURN appointment_system.provider_issue_code(p_operation,p_session,'number_change',p_provider,NULL,p_phone,p_phone_digest,p_session,'en',
  false,p_code_digest,p_key_id,p_sealed,v_fingerprint);
END $_$;

-- POST …/sign-in/number/check: the right code saves the number, clears her password (a SIM swap's password must
-- not survive the owner's fix, I7), ends every session, the live invitation, her live codes and her queued
-- invitation messages, and grows the revision. Her code way and its count start again with the new number.
CREATE FUNCTION appointment_system.company_provider_number_check(p_session text,p_csrf text,p_operation uuid,p_provider text,p_challenge uuid,
 p_code_digest text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_owner jsonb; v_fingerprint text; v_replay jsonb; v_item jsonb; v_challenge appointment_system.provider_code_challenges%ROWTYPE;
 v_account appointment_system.provider_accounts%ROWTYPE; v_instant timestamptz:=clock_timestamp(); v_result jsonb; v_had_password boolean;
 v_first boolean; v_code_off boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.provider_hex(p_csrf) THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_owner:=appointment_system.provider_owner_session(p_session,p_csrf);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR p_challenge IS NULL
  OR NOT appointment_system.provider_hex(p_session) OR NOT appointment_system.provider_hex(p_code_digest)
  OR coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','number_check','provider',p_provider,'challenge',p_challenge,
  'code_digest',p_code_digest));
 v_replay:=appointment_system.provider_code_replay(p_operation,p_session,'check',v_fingerprint);
 IF v_replay IS NOT NULL THEN RETURN v_replay; END IF;
 IF NOT (v_owner->>'fresh')::boolean THEN RETURN jsonb_build_object('code','fresh_required'); END IF;
 SELECT * INTO v_challenge FROM appointment_system.provider_code_challenges
 WHERE id=p_challenge AND attempt_digest=p_session AND purpose='number_change' AND provider_id=p_provider FOR UPDATE;
 IF NOT FOUND OR v_challenge.verified_at IS NOT NULL
  OR EXISTS(SELECT 1 FROM appointment_system.provider_code_challenges n WHERE n.attempt_digest=p_session AND n.created_at>v_challenge.created_at)
 THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-code:'||v_challenge.phone_digest,0));
 IF v_challenge.attempts>=5 THEN RETURN jsonb_build_object('code','code_tries_used'); END IF;
 IF v_challenge.expires_at<=v_instant THEN RETURN jsonb_build_object('code','code_expired'); END IF;
 IF v_challenge.code_digest IS DISTINCT FROM p_code_digest THEN
  UPDATE appointment_system.provider_code_challenges SET attempts=attempts+1 WHERE id=v_challenge.id RETURNING * INTO v_challenge;
  v_result:=jsonb_build_object('code','code_wrong','tries_left',5-v_challenge.attempts);
  INSERT INTO appointment_system.provider_code_actions(operation_id,attempt_digest,challenge_id,action,input_digest,phone_digest,source_digest,
   wrong,result)
  VALUES(p_operation,p_session,v_challenge.id,'check',v_fingerprint,v_challenge.phone_digest,p_session,true,v_result);
  RETURN v_result;
 END IF;
 v_item:=appointment_system.provider_document_item(p_provider);
 IF v_item IS NULL OR v_item->>'status'='archived' THEN RETURN jsonb_build_object('code','provider_unavailable'); END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.provider_accounts WHERE sign_in_phone=v_challenge.phone AND provider_id<>p_provider) THEN
  RETURN jsonb_build_object('code','number_taken'); END IF;
 UPDATE appointment_system.provider_code_challenges SET verified_at=v_instant WHERE id=v_challenge.id;
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=p_provider FOR UPDATE;
 IF NOT FOUND THEN
  INSERT INTO appointment_system.provider_accounts(provider_id,sign_in_phone,sign_in_phone_digest) VALUES(p_provider,v_challenge.phone,v_challenge.phone_digest);
  PERFORM appointment_system.provider_record_security_event(p_provider,'account_created','owner','{}'::jsonb);
  PERFORM appointment_system.provider_record_security_event(p_provider,'number_changed','owner',jsonb_build_object('first',true));
 ELSE
  v_had_password:=v_account.password_hash IS NOT NULL;
  v_first:=v_account.sign_in_phone IS NULL;
  v_code_off:=v_account.code_off_at IS NOT NULL;
  UPDATE appointment_system.provider_accounts SET sign_in_phone=v_challenge.phone,sign_in_phone_digest=v_challenge.phone_digest,
   password_hash=NULL,password_set_at=NULL,password_off_at=NULL,password_off_reason=NULL,password_failures=0,code_failures=0,code_off_at=NULL,
   password_paused_until=NULL,code_paused_until=NULL,credential_revision=credential_revision+1,changed_at=v_instant
  WHERE provider_id=p_provider;
  PERFORM appointment_system.provider_end_access(p_provider,'number_changed');
  PERFORM appointment_system.provider_record_security_event(p_provider,'number_changed','owner',jsonb_build_object('first',v_first));
  IF v_had_password THEN
   PERFORM appointment_system.provider_record_security_event(p_provider,'password_cleared','owner',jsonb_build_object('why','number_changed'));
  END IF;
  IF v_code_off THEN
   PERFORM appointment_system.provider_record_security_event(p_provider,'code_way_on','owner',jsonb_build_object('by','number_changed'));
  END IF;
 END IF;
 v_result:=jsonb_build_object('code','number_saved');
 INSERT INTO appointment_system.provider_code_actions(operation_id,attempt_digest,challenge_id,action,input_digest,phone_digest,source_digest,result)
 VALUES(p_operation,p_session,v_challenge.id,'check',v_fingerprint,v_challenge.phone_digest,p_session,v_result);
 RETURN v_result;
END $_$;

-- POST …/sign-in/enabled: disabling clears her password and ends every way in (`disabled`); enabling, or the
-- owner's enable on an enabled account, also switches both capped ways back on and ends a running pause of either
-- (interfaces §11; review RA-1).
CREATE FUNCTION appointment_system.company_set_provider_sign_in(p_session text,p_csrf text,p_operation uuid,p_provider text,p_enabled boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_owner jsonb; v_fingerprint text; v_replay jsonb; v_item jsonb; v_account appointment_system.provider_accounts%ROWTYPE;
 v_instant timestamptz:=clock_timestamp(); v_result jsonb:=jsonb_build_object('code','saved'); v_recorded boolean:=false;
 v_kind text; v_kinds text[]:=ARRAY[]::text[]; v_detail jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.provider_hex(p_csrf) THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_owner:=appointment_system.provider_owner_session(p_session,p_csrf);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR p_enabled IS NULL
  OR coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','enabled','provider',p_provider,'enabled',p_enabled));
 v_replay:=appointment_system.provider_operation_replay(p_operation,v_fingerprint);
 IF v_replay IS NOT NULL THEN RETURN v_replay; END IF;
 IF NOT (v_owner->>'fresh')::boolean THEN RETURN jsonb_build_object('code','fresh_required'); END IF;
 v_item:=appointment_system.provider_document_item(p_provider);
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=p_provider FOR UPDATE;
 IF NOT FOUND OR v_item IS NULL OR (p_enabled AND v_item->>'status'='archived') THEN RETURN jsonb_build_object('code','provider_unavailable'); END IF;
 IF NOT p_enabled THEN
  IF NOT v_account.enabled AND v_account.password_hash IS NULL THEN RETURN v_result; END IF;
  UPDATE appointment_system.provider_accounts SET enabled=false,password_hash=NULL,password_set_at=NULL,password_off_at=NULL,
   password_off_reason=NULL,password_failures=0,password_paused_until=NULL,credential_revision=credential_revision+1,changed_at=v_instant
  WHERE provider_id=p_provider;
  PERFORM appointment_system.provider_end_access(p_provider,'disabled');
  IF v_account.enabled THEN v_kinds:=v_kinds||'sign_in_disabled'::text; END IF;
  IF v_account.password_hash IS NOT NULL THEN v_kinds:=v_kinds||'password_cleared'::text; END IF;
 ELSE
  IF NOT v_account.enabled THEN v_kinds:=v_kinds||'sign_in_enabled'::text; END IF;
  -- A running pause of either way (review RA-1) ends with the owner's enable too.
  IF v_account.password_off_reason='cap' OR appointment_system.provider_pause_running(v_account.password_paused_until) THEN
   v_kinds:=v_kinds||'password_way_on'::text; END IF;
  IF v_account.code_off_at IS NOT NULL OR appointment_system.provider_pause_running(v_account.code_paused_until) THEN
   v_kinds:=v_kinds||'code_way_on'::text; END IF;
  IF cardinality(v_kinds)=0 THEN RETURN v_result; END IF;
  UPDATE appointment_system.provider_accounts SET enabled=true,
   password_off_at=CASE WHEN password_off_reason='cap' THEN NULL ELSE password_off_at END,
   password_failures=CASE WHEN password_off_reason='cap' OR appointment_system.provider_pause_running(password_paused_until)
    THEN 0 ELSE password_failures END,
   password_off_reason=CASE WHEN password_off_reason='cap' THEN NULL ELSE password_off_reason END,
   password_paused_until=NULL,code_off_at=NULL,code_failures=0,code_paused_until=NULL,changed_at=v_instant
  WHERE provider_id=p_provider;
 END IF;
 FOREACH v_kind IN ARRAY v_kinds LOOP
  v_detail:=CASE WHEN v_kind='password_cleared' THEN jsonb_build_object('why','disabled')
   WHEN v_kind IN ('password_way_on','code_way_on') THEN jsonb_build_object('by','owner') ELSE '{}'::jsonb END;
  IF NOT v_recorded THEN
   PERFORM appointment_system.provider_record_operation(p_provider,v_kind,'owner',v_detail,p_operation,v_fingerprint,v_result);
   v_recorded:=true;
  ELSE
   PERFORM appointment_system.provider_record_security_event(p_provider,v_kind,'owner',v_detail);
  END IF;
 END LOOP;
 RETURN v_result;
END $_$;

-- POST …/sign-in/invite: a new invitation (the request id is its id; Python sealed the values for it), 7 days,
-- its three messages queued; an older live one is revoked (`replaced`) with its queued messages.
CREATE FUNCTION appointment_system.company_invite_provider(p_session text,p_csrf text,p_operation uuid,p_provider text,p_secret_digest text,
 p_values_wa text,p_values_email text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_owner jsonb; v_fingerprint text; v_replay jsonb; v_item jsonb; v_account appointment_system.provider_accounts%ROWTYPE;
 v_instant timestamptz:=clock_timestamp(); v_old uuid; v_messages jsonb; v_result jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.provider_hex(p_csrf) THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_owner:=appointment_system.provider_owner_session(p_session,p_csrf);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$'
  OR NOT appointment_system.provider_hex(p_secret_digest)
  OR coalesce(length(p_values_wa) BETWEEN 100 AND 8192,false) IS NOT TRUE OR coalesce(length(p_values_email) BETWEEN 100 AND 8192,false) IS NOT TRUE
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 -- The secret is new on every try, so a retry of the same request differs only by it (and its sealed values).
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','invite','provider',p_provider));
 v_replay:=appointment_system.provider_operation_replay(p_operation,v_fingerprint);
 IF v_replay IS NOT NULL THEN RETURN v_replay; END IF;
 IF NOT (v_owner->>'fresh')::boolean THEN RETURN jsonb_build_object('code','fresh_required'); END IF;
 v_item:=appointment_system.provider_document_item(p_provider);
 IF v_item IS NULL OR v_item->>'status'='archived' THEN RETURN jsonb_build_object('code','provider_unavailable'); END IF;
 SELECT * INTO v_account FROM appointment_system.provider_accounts WHERE provider_id=p_provider FOR UPDATE;
 IF FOUND AND NOT v_account.enabled THEN RETURN jsonb_build_object('code','provider_unavailable'); END IF;
 IF v_account.sign_in_phone IS NULL THEN RETURN jsonb_build_object('code','number_required'); END IF;
 IF v_account.username IS NULL THEN RETURN jsonb_build_object('code','username_required'); END IF;
 FOR v_old IN UPDATE appointment_system.provider_invitations SET revoked_at=v_instant,revoked_reason='replaced'
  WHERE provider_id=p_provider AND used_at IS NULL AND revoked_at IS NULL RETURNING id LOOP
  PERFORM appointment_system.provider_record_security_event(p_provider,'invitation_revoked','owner',jsonb_build_object('why','replaced'));
  UPDATE appointment_system.message_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,values_ciphertext=NULL,
   last_error_code='message_invitation_ended'
  WHERE subject='account' AND provider_id=p_provider AND event_key='invitation:'||v_old AND state IN ('pending','held');
 END LOOP;
 BEGIN
  INSERT INTO appointment_system.provider_invitations(id,provider_id,secret_digest,created_by,created_at,expires_at)
  VALUES(p_operation,p_provider,p_secret_digest,v_owner->>'actor',v_instant,v_instant+interval '7 days');
 EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
 END;
 UPDATE appointment_system.provider_accounts SET invited_at=v_instant,changed_at=v_instant WHERE provider_id=p_provider;
 v_messages:=appointment_system.queue_provider_invitation(p_operation,p_values_wa,p_values_email);
 v_result:=jsonb_build_object('code','invited','expires_at',v_instant+interval '7 days','messages',v_messages);
 RETURN appointment_system.provider_record_operation(p_provider,'invited','owner','{}'::jsonb,p_operation,v_fingerprint,v_result);
END $_$;

-- POST …/sign-in/remove: only for an astrologer archived in the saved document; her account row goes (username
-- and number erased) and every way in ends. Her sign-in records, security events and code challenges are
-- processing records: they stay for their year and leave with the daily removal pass (DPDP r.8(3)).
CREATE FUNCTION appointment_system.company_remove_provider_account(p_session text,p_csrf text,p_operation uuid,p_provider text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE v_owner jsonb; v_fingerprint text; v_replay jsonb; v_item jsonb; v_result jsonb:=jsonb_build_object('code','removed');
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.provider_hex(p_csrf) THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_owner:=appointment_system.provider_owner_session(p_session,p_csrf);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$'
 THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 v_fingerprint:=appointment_system.settings_digest(jsonb_build_object('action','remove','provider',p_provider));
 v_replay:=appointment_system.provider_operation_replay(p_operation,v_fingerprint);
 IF v_replay IS NOT NULL THEN RETURN v_replay; END IF;
 IF NOT (v_owner->>'fresh')::boolean THEN RETURN jsonb_build_object('code','fresh_required'); END IF;
 v_item:=appointment_system.provider_document_item(p_provider);
 IF v_item IS NULL OR v_item->>'status' IS DISTINCT FROM 'archived' THEN RETURN jsonb_build_object('code','provider_not_archived'); END IF;
 PERFORM 1 FROM appointment_system.provider_accounts WHERE provider_id=p_provider FOR UPDATE;
 IF NOT FOUND THEN RETURN v_result; END IF;
 PERFORM appointment_system.provider_end_access(p_provider,'removed');
 DELETE FROM appointment_system.provider_accounts WHERE provider_id=p_provider;
 RETURN appointment_system.provider_record_operation(p_provider,'account_removed','owner','{}'::jsonb,p_operation,v_fingerprint,v_result);
END $_$;

-- The owner's format 3 settings save (POST /api/company/settings), re-made once from its definition AS IT RUNS on a
-- database migrated 001-057 (read with pg_get_functiondef; = 041:539's text). Only change (review RA-2; plan §4.3,
-- "ended server-side by ... archiving her"): when the saved document archives astrologers, each one's sign-in ends
-- in the same transaction (provider_end_access: her sessions `archived`, her live invitation, her live code
-- challenges and her queued code SMS), her account row locked first in id order, so un-archiving her later revives
-- none of them. Her password and her account stay (she may come back; removal is the owner's own step). The lock
-- order is the live one plus her account rows after intake_settings (her own functions never lock intake_settings
-- after her account row).
CREATE OR REPLACE FUNCTION appointment_system.company_save_settings(p_session text, p_csrf text, p_operation uuid, p_expected bigint, p_spec jsonb, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor text;old appointment_system.company_configuration_actions%ROWTYPE;config appointment_system.intake_settings%ROWTYPE;
 prior jsonb;digest text;result jsonb;clean_reason text;known text[];listed text[];archived text[];ended text;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 IF p_spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF octet_length(p_spec::text)>131072 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings too large'; END IF;
 IF NOT appointment_system.has_shown_provider(p_spec) AND appointment_system.settings_providers_valid(p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='no provider active and shown'; END IF;
 clean_reason:=appointment_system.settings_reason(p_reason);
 IF p_csrf IS NULL OR p_operation IS NULL OR p_expected IS NULL OR p_expected<1 OR p_expected>=9223372036854775807
  OR NOT appointment_system.settings_reason_valid(clean_reason)
  OR appointment_system.validate_business(p_spec) IS DISTINCT FROM true THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid business settings'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 -- A private calendar map refuses format 3 until P2 (S12).
 IF NOT appointment_system.resource_calendar_map_valid((SELECT specification FROM appointment_system.installation WHERE singleton),p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='calendar resources must remain declared';END IF;
 actor:=appointment_system.control_authorize(p_session,'service_controller',p_csrf,false);
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT * INTO old FROM appointment_system.company_configuration_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.expected_revision IS DISTINCT FROM p_expected
   OR old.specification IS DISTINCT FROM p_spec OR old.reason IS DISTINCT FROM clean_reason THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='configuration operation changed'; END IF;
  RETURN old.result;
 END IF;
 PERFORM appointment_system.control_authorize(p_session,'service_controller',p_csrf,true);
 IF config.configuration_revision<>p_expected THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='settings changed'; END IF;
 SELECT specification INTO prior FROM appointment_system.booking_policies WHERE version=config.policy_version;
 PERFORM appointment_system.refuse_settings_removals(prior,p_spec);
 known:=appointment_system.settings_ids(prior,'providers');
 listed:=appointment_system.settings_ids(p_spec,'providers');
 IF prior->'version'='3'::jsonb THEN
  PERFORM appointment_system.refuse_provider_moves(prior,p_spec);
  PERFORM appointment_system.refuse_booked_service_moves(prior,p_spec);
  PERFORM appointment_system.refuse_new_incompleteness(prior,p_spec);
 ELSE
  -- The first format 3 document is set-up: her row cannot exist yet, so a provider may start
  -- active (S5) and only U6 applies (S7); after it, no save may make her incomplete.
  IF EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE released_at IS NULL AND ends_at>clock_timestamp()
   AND NOT resource_id=ANY(listed)) THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider with active claims cannot be removed'; END IF;
 END IF;
 IF clean_reason IS NULL AND appointment_system.settings_reason_required(prior,p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='reason required'; END IF;
 digest:=appointment_system.settings_digest(p_spec);
 INSERT INTO appointment_system.booking_policies(version,specification) VALUES(digest,p_spec)
 ON CONFLICT(version) DO NOTHING;
 UPDATE appointment_system.intake_settings SET policy_version=digest,configuration_revision=configuration_revision+1 WHERE singleton;
 INSERT INTO appointment_system.provider_profiles(provider_id,updated_by)
 SELECT id,actor FROM unnest(listed) id WHERE NOT id=ANY(known);
 SELECT coalesce(array_agg(after->>'id'),ARRAY[]::text[]) INTO archived
 FROM jsonb_array_elements(prior->'providers') before JOIN jsonb_array_elements(p_spec->'providers') after ON before->>'id'=after->>'id'
 WHERE before->>'status'<>'archived' AND after->>'status'='archived';
 -- 058 (review RA-2): her sign-in ends with her archiving, server-side, so un-archiving her revives nothing.
 FOR ended IN SELECT a.provider_id FROM appointment_system.provider_accounts a WHERE a.provider_id=ANY(archived)
  ORDER BY a.provider_id FOR UPDATE LOOP
  PERFORM appointment_system.provider_end_access(ended,'archived');
 END LOOP;
 result:=jsonb_build_object('saved',true,'revision',(config.configuration_revision+1)::text,'quote_version',digest,
  'upcoming_bookings',appointment_system.upcoming_bookings_of(archived));
 INSERT INTO appointment_system.company_configuration_actions(operation_id,actor,expected_revision,
  configuration_revision,settings_digest,specification,reason,result,previous_settings_digest)
 VALUES(p_operation,actor,p_expected,config.configuration_revision+1,digest,p_spec,clean_reason,result,config.policy_version);
 -- S16, last: public_read_state after intake_settings and her rows (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN result;
END $function$;

-- =====================================================================================================
-- 7. The worker's claim (re-made from 053:1230-1290, live = text), adding her two branches before the visitor's
-- code: her code SMS finds its number in provider_code_challenges (an ended challenge or an older send is
-- suppressed); an invitation message is suppressed once the invitation is used, revoked or expired, or her
-- account is no longer open, and otherwise goes to her sign-in number (WhatsApp, SMS) or her email (her email line
-- while shown, else her seller email, as message_her_email). Everything else byte-identical.
-- =====================================================================================================
CREATE OR REPLACE FUNCTION appointment_system.entry_claim_message_job(p_lane text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE candidate record; j appointment_system.message_jobs%ROWTYPE; b appointment_system.bookings%ROWTYPE;
 e appointment_system.enquiries%ROWTYPE; challenge record; destination text; closed text;
 her_invitation appointment_system.provider_invitations%ROWTYPE; her_account appointment_system.provider_accounts%ROWTYPE;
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
  ELSIF j.subject='code' AND j.event_key LIKE 'provider-challenge:%' THEN
   SELECT c.phone,c.expires_at,c.verified_at,c.generation INTO challenge FROM appointment_system.provider_code_challenges c
   WHERE c.id=substring(j.event_key FROM '^provider-challenge:([0-9a-f-]{36}):')::uuid;
   IF NOT FOUND OR challenge.verified_at IS NOT NULL OR challenge.expires_at<=clock_timestamp() THEN closed:='message_code_expired';
   ELSIF substring(j.event_key FROM ':([0-9]+)$')::integer<challenge.generation THEN closed:='message_code_replaced';
   ELSIF challenge.phone ~ '^\+[1-9][0-9]{6,14}$' THEN destination:=challenge.phone; END IF;
  ELSIF j.subject='account' THEN
   SELECT * INTO her_invitation FROM appointment_system.provider_invitations
   WHERE id=substring(j.event_key FROM '^invitation:([0-9a-f-]{36})$')::uuid AND provider_id=j.provider_id;
   SELECT * INTO her_account FROM appointment_system.provider_accounts WHERE provider_id=j.provider_id;
   IF her_invitation.id IS NULL OR her_invitation.used_at IS NOT NULL OR her_invitation.revoked_at IS NOT NULL
    OR her_invitation.expires_at<=clock_timestamp() OR her_account.provider_id IS NULL
    OR NOT appointment_system.provider_account_open(her_account) THEN closed:='message_invitation_ended';
   ELSIF j.channel='email' THEN
    destination:=appointment_system.message_her_email(appointment_system.message_her_contact(j.provider_id),
     appointment_system.provider_document_item(j.provider_id)->'seller');
   ELSIF her_account.sign_in_phone ~ '^\+[1-9][0-9]{6,14}$' THEN destination:=her_account.sign_in_phone; END IF;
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
END $function$;

-- =====================================================================================================
-- 8. Grants: every function of this file revoked from PUBLIC; her sign-in to her login, her administration to the
-- company login, provider_code_key to both; every other function owner-only.
-- =====================================================================================================
DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('provision_login','require_registered_caller','entry_claim_message_job','staff_code_daily_limit','provider_code_sendable',
  'queue_provider_code_sms','queue_provider_invitation','provider_document_item','provider_account_open','provider_public_facts',
  'provider_record_security_event','provider_record_operation','provider_operation_replay','provider_code_replay','provider_sign_in_record',
  'provider_end_access','provider_owner_session','provider_code_waiting','provider_code_refusal','provider_issue_code','provider_new_session',
  'provider_signed_in','provider_session_ended','provider_session_check','provider_hex','provider_code_inputs','provider_device_valid',
  'provider_code_start','provider_code_resend','provider_code_key','provider_code_check','provider_password_begin','provider_password_finish',
  'provider_invitation_open','provider_invitation_code','provider_session_status','provider_password_context','provider_set_password',
  'provider_sign_out','company_provider_sign_in','company_save_provider_username','company_provider_number_start',
  'company_provider_number_check','company_set_provider_sign_in','company_invite_provider','company_remove_provider_account',
  'provider_pause_running','provider_way_capped','company_save_settings') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
GRANT EXECUTE ON FUNCTION appointment_system.provider_code_start(uuid,text,text,text,text,text,text,text,text,text,text),
 appointment_system.provider_code_resend(uuid,text,uuid,text,text,text),
 appointment_system.provider_code_key(text,uuid),
 appointment_system.provider_code_check(uuid,text,uuid,text,text,text,text,text),
 appointment_system.provider_password_begin(text,text,text),
 appointment_system.provider_password_finish(uuid,bigint,boolean,text,text,text,text),
 appointment_system.provider_invitation_open(text,text,text),
 appointment_system.provider_invitation_code(uuid,text,text,text,text,text,text,text),
 appointment_system.provider_session_status(text),
 appointment_system.provider_password_context(text,text),
 appointment_system.provider_set_password(text,text,uuid,text),
 appointment_system.provider_sign_out(text,text,boolean) TO appointment_system_provider_access;
GRANT EXECUTE ON FUNCTION appointment_system.company_provider_sign_in(text,text),
 appointment_system.company_save_provider_username(text,text,uuid,text,text),
 appointment_system.company_provider_number_start(text,text,uuid,text,text,text,text,text,text),
 appointment_system.company_provider_number_check(text,text,uuid,text,uuid,text),
 appointment_system.company_set_provider_sign_in(text,text,uuid,text,boolean),
 appointment_system.company_invite_provider(text,text,uuid,text,text,text,text),
 appointment_system.company_remove_provider_account(text,text,uuid,text),
 appointment_system.provider_code_key(text,uuid) TO appointment_system_company_access;
RESET ROLE;
