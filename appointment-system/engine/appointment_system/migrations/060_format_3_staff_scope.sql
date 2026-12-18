-- The staff filter under format 3 (Project 005, priority 1 order 4, the sign-in session; plan session 3.5 §4.9-§4.10,
-- §6 C8-C15 and C26; frozen shapes: the session's interfaces.md §4 and §6, with lane A3's notes a3.md). Each
-- astrologer sees and changes only her own bookings; the owner's company support area keeps seeing every astrologer
-- (D-132); the Google studio's sessions are closed on format 3 everywhere (critique I3). In one migration:
--   1. staff_access_events and its owner-only writer record_staff_access (DPDP r.6(1)(c): one record per opened,
--      moved, cancelled or found booking, one coarse record per list, range or month call; format 3 only);
--   2. staff_scope (the one place that decides who a staff caller is: `owner`, `provider` or, on versions 1 and 2
--      only, `staff`) and staff_sees (inside every re-made WHERE clause, before any LIMIT, cursor or count);
--   3. the two old actors re-made so that on format 3 a studio session of any role is refused (studio_calendar_actor
--      from 038:716-732, staff_actor(4 args) from 041:1010-1031), and staff_signin_start (038:987-1003) refusing on
--      format 3; the company support branch of both actors unchanged; and (review RB-1) entry_studio_session
--      (001:4428), staff_signin_consume (038:950) and staff_signin_finish (038:970) refusing on format 3, so an
--      attempt stored earlier never finishes into a session and no studio session answers "who am I";
--   4. every staff function her login may call, re-made once on staff_scope from its definition AS IT RUNS on a
--      database migrated 001-059 (read with pg_get_functiondef; every one equals its last text copy, step-r.md B),
--      with only the named change: studio_time_context (044:302-316), studio_resolve_time (022:13-32),
--      studio_calendar_list (044:367-376) + entry (044:141-170), studio_calendar_month (001:6078-6100),
--      studio_appointment_detail (044:334-343) + entry (051:328-348), studio_appointment_reschedule (044:345-354) +
--      entry (051:352-440), studio_appointment_cancel (044:323-332) + entry (051:275-325), studio_action_result
--      (001:6018-6022) + entry (037:336-374), and studio_booking_lookup's entry (051:254-272; owner and versions 1-2
--      only); the new studio_calendar_range and studio_booking_by_number; her booking page's format 3 facts;
--   5. the records policy message-traces-v1 widened to the sign-in rows of 058 and 059 and the access records:
--      privacy_trace_rows (055:437-467) and privacy_remove_day (055:479-516) re-made once (live = text);
--   6. grants: her login gets exactly interfaces §4.3's "P" rows; the company login also gets the two new functions.
-- Versions 1 and 2 answer byte-identically: staff_scope's `staff` kind is the old actor's answer, staff_sees is true
-- for it, the format 3 facts and the access records exist only for format 3, and each re-made body is otherwise its
-- live text. Nothing here adds a timer, a schedule, a due row or a request-limit scope (the owner's database-cost rule,
-- interfaces §0.1): staff_scope checks her session when a request uses it, the access records are written by the read
-- that makes them, and old rows leave only with the existing daily removal pass (section 5).
-- Lock order (unchanged): 83124/5 shared (the maintenance barrier), the caller check, 83124/4 shared (staff_scope takes
-- it first, exactly where the old actors took it); her session row (provider_session_check's touch) before every row a
-- function locks afterwards; a move or a cancel then takes its operation lock and its rows in the live order.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- Born closed (C10), found by this session's catalogue check: 001:8491's `ALTER DEFAULT PRIVILEGES IN SCHEMA
-- appointment_system REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC` changes nothing (a schema's default privileges only add
-- to the global ones, and PUBLIC's EXECUTE on new functions is global), so until now a function made by the owner was
-- executable by every login until its own migration revoked it. The owner's global default now closes every new
-- function at birth; every migration's explicit REVOKE ... FROM PUBLIC stays as it is.
ALTER DEFAULT PRIVILEGES FOR ROLE appointment_system_owner REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

-- =====================================================================================================
-- 1. Access records (interfaces §4.5). Removed after 366 days by message-traces-v1 (section 5).
-- =====================================================================================================
CREATE TABLE appointment_system.staff_access_events(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 actor text NOT NULL CHECK(length(actor) BETWEEN 3 AND 200 AND actor !~ '[[:cntrl:]]'),
 scope_kind text NOT NULL CHECK(scope_kind IN ('owner','provider')),
 provider_id text CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 booking_id uuid,
 what text NOT NULL CHECK(what IN ('opened','moved','cancelled','found_by_number','looked_up','listed','ranged','month')),
 day_from date,
 day_to date,
 rows integer CHECK(rows>=0),
 happened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT staff_access_events_scope CHECK((scope_kind='provider')=(provider_id IS NOT NULL)
  AND (scope_kind<>'provider' OR actor='provider:'||provider_id)),
 CONSTRAINT staff_access_events_shape CHECK(CASE WHEN what IN ('opened','moved','cancelled','found_by_number','looked_up')
  THEN booking_id IS NOT NULL AND day_from IS NULL AND day_to IS NULL AND rows IS NULL
  ELSE booking_id IS NULL AND day_from IS NOT NULL AND day_to IS NOT NULL AND day_to>=day_from AND rows IS NOT NULL END));
CREATE INDEX staff_access_events_day ON appointment_system.staff_access_events(happened_at);
CREATE INDEX staff_access_events_provider ON appointment_system.staff_access_events(provider_id,happened_at) WHERE provider_id IS NOT NULL;
CREATE INDEX staff_access_events_booking ON appointment_system.staff_access_events(booking_id,happened_at) WHERE booking_id IS NOT NULL;
REVOKE ALL ON TABLE appointment_system.staff_access_events FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.staff_access_events TO appointment_system_backup_access;

-- One record, in the transaction of the answer it describes, only for a format 3 installation and only for the owner
-- or her (a versions 1-2 studio session writes nothing, so those versions change nothing).
CREATE FUNCTION appointment_system.record_staff_access(p_scope jsonb,p_what text,p_booking uuid,p_from date,p_to date,p_rows integer)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF p_scope IS NULL OR p_scope->>'kind' NOT IN ('owner','provider')
  OR appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN; END IF;
 INSERT INTO appointment_system.staff_access_events(actor,scope_kind,provider_id,booking_id,what,day_from,day_to,rows)
 VALUES(p_scope->>'actor',p_scope->>'kind',CASE WHEN p_scope->>'kind'='provider' THEN p_scope->>'provider_id' END,
  p_booking,p_what,p_from,p_to,p_rows);
END $$;

-- =====================================================================================================
-- 2. The scope (interfaces §4.1). It calls studio_calendar_actor, re-made in section 3.
-- =====================================================================================================

-- Who a staff caller is, or NULL. Her branch: format 3, her own registered login, origin + '/studio', the client
-- marker 'provider', and a usable session (provider_session_check: live, not idle, current revision and restore
-- generation, account enabled, no password to set, her provider in the saved document and not archived; it touches
-- the session and never calls control_admission, so her area survives the big switch's OFF, C11). The owner and the
-- versions 1-2 studio: the (re-made) old actor, never for a login that is registered as, or a member of, the provider
-- purpose (critique m5).
CREATE FUNCTION appointment_system.staff_scope(p_session text,p_client text,p_origin text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE checked jsonb; principal text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_client='provider' AND p_origin=(appointment_system.installation_value('origin')||'/studio') THEN
  IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb
   OR NOT EXISTS(SELECT 1 FROM appointment_system.caller_logins WHERE login_role=session_user AND purpose='provider' AND enabled) THEN
   RETURN NULL; END IF;
  checked:=appointment_system.provider_session_check(p_session,true);
  IF checked IS NULL OR coalesce(checked->>'provider_id','')='' THEN RETURN NULL; END IF;
  RETURN jsonb_build_object('kind','provider','actor','provider:'||(checked->>'provider_id'),'provider_id',checked->>'provider_id',
   'fresh',coalesce(checked->'fresh','false'::jsonb));
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.caller_logins WHERE login_role=session_user AND purpose='provider')
  OR EXISTS(SELECT 1 FROM pg_auth_members m JOIN pg_roles g ON g.oid=m.roleid JOIN pg_roles l ON l.oid=m.member
   WHERE l.rolname=session_user AND g.rolname='appointment_system_provider_access') THEN RETURN NULL; END IF;
 principal:=appointment_system.studio_calendar_actor(p_session,p_client,p_origin);
 IF principal IS NULL THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('kind',CASE WHEN principal LIKE 'company:%' THEN 'owner' ELSE 'staff' END,'actor',principal,'provider_id',NULL);
END $$;

-- True for the owner and the versions 1-2 studio; for her only when the row is her own. Never NULL.
CREATE FUNCTION appointment_system.staff_sees(p_scope jsonb,p_resource text) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(p_scope->>'kind' IN ('owner','staff')
  OR (p_scope->>'kind'='provider' AND p_resource IS NOT NULL AND p_scope->>'provider_id' IS NOT NULL AND p_resource=p_scope->>'provider_id'),false)
$$;

-- =====================================================================================================
-- 3. The old actors and the Google studio on format 3 (interfaces §4.2).
-- =====================================================================================================

-- Re-made from 038:716-732 (live = text). Only change: on format 3, after the company support branch, every studio
-- session is refused (NULL) before any admission or row lock. Versions 1 and 2: the live body.
CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_actor(p_session text, p_client text, p_origin text)
 RETURNS text
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE s appointment_system.studio_sessions%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_origin=(appointment_system.installation_value('origin')||'/company/booking-support') THEN
  RETURN appointment_system.control_obligation_actor(p_session,p_client,p_origin);
 END IF;
 -- Format 3 (plan C9): the website has no single "client"; the owner works through the company support area and each
 -- astrologer through her own sign-in (staff_scope). No Google studio session of any role is an actor here.
 IF appointment_system.current_business()->'version'='3'::jsonb THEN RETURN NULL; END IF;
 PERFORM appointment_system.control_admission(NULL);
 SELECT * INTO s FROM appointment_system.studio_sessions WHERE digest=p_session FOR SHARE;
 IF NOT FOUND OR (s.role<>'client' AND NOT(s.role='agency' AND appointment_system.current_business()->'version'='2'::jsonb AND EXISTS(SELECT 1 FROM appointment_system.installation WHERE singleton AND specification->'schedule_management' ? 'agency'))) OR s.client_id IS DISTINCT FROM p_client OR s.origin IS DISTINCT FROM p_origin
  OR s.revoked_at IS NOT NULL OR s.expires_at<=clock_timestamp()
  OR NOT EXISTS(SELECT 1 FROM appointment_system.studio_identities i WHERE i.role=s.role AND i.subject=s.subject) THEN RETURN NULL; END IF;
 RETURN s.role||':'||encode(sha256(convert_to(s.subject,'UTF8')),'hex');
END $function$;

-- Re-made from 041:1010-1031 (live = text). Only change: the same format 3 refusal after the company support branch.
-- The 3-argument overload (001:5758-5763) delegates here and is not re-made.
CREATE OR REPLACE FUNCTION appointment_system.staff_actor(p_session text, p_client text, p_origin text, p_capability text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE s appointment_system.studio_sessions%ROWTYPE;principal text;
BEGIN
 IF p_capability IS NULL OR p_capability NOT IN ('booking','enquiry') THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_origin=(appointment_system.installation_value('origin')||'/company/booking-support') THEN
  principal:=appointment_system.control_obligation_actor(p_session,p_client,p_origin);
  IF principal IS NULL THEN RETURN NULL; END IF;
  RETURN jsonb_build_object('role','client','actor',principal);
 END IF;
 -- Format 3 (plan C9): no Google studio session of any role is an actor (see studio_calendar_actor).
 IF appointment_system.current_business()->'version'='3'::jsonb THEN RETURN NULL; END IF;
 SELECT * INTO s FROM appointment_system.studio_sessions WHERE digest=p_session FOR SHARE;
 IF NOT FOUND OR s.client_id IS DISTINCT FROM p_client OR s.origin IS DISTINCT FROM p_origin
  OR s.revoked_at IS NOT NULL OR s.expires_at<=clock_timestamp()
  OR NOT EXISTS(SELECT 1 FROM appointment_system.studio_identities i WHERE i.role=s.role AND i.subject=s.subject) THEN RETURN NULL; END IF;
 IF s.role='agency' AND p_origin=appointment_system.installation_value('origin') AND appointment_system.current_business()->'version' IN ('2'::jsonb,'3'::jsonb) THEN RETURN NULL; END IF;
 IF s.role<>'client' AND p_capability='enquiry' THEN RETURN NULL; END IF;
 IF s.role='client' AND p_capability='booking' THEN PERFORM appointment_system.control_admission(NULL); END IF;
 RETURN jsonb_build_object('role',s.role,'actor',s.role||':'||encode(sha256(convert_to(s.subject,'UTF8')),'hex'));
END $function$;

-- Re-made from 038:987-1003 (live = text). Only change: false on format 3 before anything is stored, so no Google
-- sign-in attempt exists for staff_signin_consume / staff_signin_finish to use.
CREATE OR REPLACE FUNCTION appointment_system.staff_signin_start(p_state text, p_browser text, p_purpose text, p_role text, p_encrypted text, p_session text, p_client text, p_origin text, p_portal text)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff']);
 IF appointment_system.current_business()->'version'='3'::jsonb THEN RETURN false; END IF;
 IF p_purpose IS DISTINCT FROM 'signin' OR (p_role IS DISTINCT FROM 'client' AND NOT(p_role='agency' AND p_portal='booking' AND (appointment_system.current_business()->'version'='2'::jsonb AND EXISTS(SELECT 1 FROM appointment_system.installation WHERE singleton AND specification->'schedule_management' ? 'agency')))) OR p_session IS NOT NULL
  OR p_portal IS NULL OR p_portal NOT IN ('booking','enquiry') OR p_origin IS DISTINCT FROM appointment_system.installation_value('origin')
  OR p_state IS NULL OR p_state!~'^[a-f0-9]{64}$' OR p_browser IS NULL OR p_browser!~'^[a-f0-9]{64}$'
  OR p_encrypted IS NULL OR length(p_encrypted) NOT BETWEEN 128 AND 8192
  OR p_client IS NULL OR length(p_client) NOT BETWEEN 20 AND 250 THEN RETURN false; END IF;
 IF p_portal='booking' THEN PERFORM appointment_system.control_admission(NULL); END IF;
 IF NOT appointment_system.entry_start_google_attempt(p_state,p_browser,p_purpose,p_role,p_encrypted,p_session,p_client,p_origin) THEN RETURN false; END IF;
 UPDATE appointment_system.google_attempts SET portal=p_portal WHERE state_digest=p_state;
 RETURN true;
END $function$;

-- Review RB-1 (plan C9 and §9.1 item 3: the Google studio is closed everywhere on format 3): a Google sign-in attempt
-- stored before the installation moved to format 3 (or before 060) must not still finish into a new studio session,
-- and no studio session may still answer "who am I". The three are re-made from their definitions AS THEY RUN on a
-- database migrated 001-059 (read with pg_get_functiondef; entry_studio_session = 001:4428's text, the other two =
-- 038:950 and 038:970), each with only the format 3 refusal added; versions 1 and 2 answer byte-identically.
-- studio_logout stays as it is (ending a session is harmless).

-- Only change: no session answers on format 3 (NULL, as for an unknown session).
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_session(p_digest text, p_client text, p_origin text)
 RETURNS jsonb
 LANGUAGE sql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
    SELECT (SELECT jsonb_build_object('role',s.role,'subject',s.subject,'expires_at',s.expires_at)
      FROM appointment_system.studio_sessions s JOIN appointment_system.studio_identities i
        ON i.role=s.role AND i.subject=s.subject
      WHERE s.digest=p_digest AND s.client_id=p_client AND s.origin=p_origin
        AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp()
        AND appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb)
$function$;

-- Only change: NULL on format 3 after the caller check, before any attempt is read or consumed.
CREATE OR REPLACE FUNCTION appointment_system.staff_signin_consume(p_state text, p_browser text, p_purpose text, p_client text, p_origin text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE a appointment_system.google_attempts%ROWTYPE;result jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff']);
 IF appointment_system.current_business()->'version'='3'::jsonb THEN RETURN NULL; END IF;
 IF p_purpose IS DISTINCT FROM 'signin' OR p_origin IS DISTINCT FROM appointment_system.installation_value('origin') THEN RETURN NULL; END IF;
 SELECT * INTO a FROM appointment_system.google_attempts WHERE state_digest=p_state FOR UPDATE;
 IF NOT FOUND OR (a.role<>'client' AND NOT(a.role='agency' AND a.portal='booking' AND (appointment_system.current_business()->'version'='2'::jsonb AND EXISTS(SELECT 1 FROM appointment_system.installation WHERE singleton AND specification->'schedule_management' ? 'agency')))) OR a.purpose<>'signin' THEN RETURN NULL; END IF;
 IF a.portal='booking' THEN
  IF NOT coalesce((SELECT enabled FROM appointment_system.control_product_state WHERE singleton),false) THEN RETURN NULL; END IF;
  PERFORM appointment_system.control_admission(NULL);
 END IF;
 result:=appointment_system.entry_consume_google_attempt(p_state,p_browser,p_purpose,p_client,p_origin);
 IF result IS NULL THEN RETURN NULL; END IF;
 RETURN result||jsonb_build_object('portal',a.portal);
END $function$;

-- Only change: false on format 3 after the caller check (as staff_signin_start above), before any session is written
-- or any studio identity pinned.
CREATE OR REPLACE FUNCTION appointment_system.staff_signin_finish(p_state text, p_subject text, p_session text)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE a appointment_system.google_attempts%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff']);
 IF appointment_system.current_business()->'version'='3'::jsonb THEN RETURN false; END IF;
 SELECT * INTO a FROM appointment_system.google_attempts WHERE state_digest=p_state;
 IF NOT FOUND OR (a.role<>'client' AND NOT(a.role='agency' AND a.portal='booking' AND (appointment_system.current_business()->'version'='2'::jsonb AND EXISTS(SELECT 1 FROM appointment_system.installation WHERE singleton AND specification->'schedule_management' ? 'agency')))) OR a.purpose<>'signin' OR p_session IS NULL OR p_session!~'^[a-f0-9]{64}$' THEN RETURN false; END IF;
 IF a.portal='booking' THEN
  IF NOT coalesce((SELECT enabled FROM appointment_system.control_product_state WHERE singleton),false) THEN RETURN false; END IF;
  PERFORM appointment_system.control_admission(NULL);
 END IF;
 RETURN appointment_system.entry_finish_google_signin(p_state,p_subject,p_session);
END $function$;

-- =====================================================================================================
-- 4. Every staff function her login may call (interfaces §4.3).
-- =====================================================================================================

-- Re-made from 044:302-316 (live = text). Changes: the caller list gains 'provider'; the actor becomes staff_scope;
-- format 3's `resources` are those the scope sees (herself only for her; every astrologer not archived for the owner).
CREATE OR REPLACE FUNCTION appointment_system.studio_time_context(p_session text, p_client text, p_origin text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE zone text;scope jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN
  RETURN jsonb_build_object('code','access_unavailable');END IF;
 zone:=appointment_system.current_business()->>'timezone';
 RETURN jsonb_build_object('code','ok','timezone',zone,'today',(clock_timestamp() AT TIME ZONE zone)::date)||CASE WHEN appointment_system.current_business()->'version'='2'::jsonb THEN jsonb_build_object('policy_version',2,'resources',(SELECT jsonb_agg(jsonb_build_object('id',r->>'id','name',r->>'name') ORDER BY r->>'id') FROM jsonb_array_elements(appointment_system.current_business()->'resources') r))
  WHEN appointment_system.current_business()->'version'='3'::jsonb THEN jsonb_build_object('policy_version',3,'resources',coalesce((SELECT jsonb_agg(jsonb_build_object('id',r->>'id','name',r#>>ARRAY['names',appointment_system.current_business()->'languages'->>0]) ORDER BY r->>'id') FROM jsonb_array_elements(appointment_system.current_business()->'providers') r WHERE r->>'status'<>'archived' AND appointment_system.staff_sees(scope,r->>'id')),'[]'::jsonb)) ELSE '{}'::jsonb END;
END $function$;

-- Re-made from 022:13-32 (live = text). Only change: the caller list gains 'provider' (it reads studio_time_context,
-- which applies the scope).
CREATE OR REPLACE FUNCTION appointment_system.studio_resolve_time(p_session text, p_client text, p_origin text, p_local text, p_zone text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE context jsonb;local_time timestamp;instant timestamptz;zone text;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 context:=appointment_system.studio_time_context(p_session,p_client,p_origin);
 IF context->>'code'<>'ok' THEN RETURN context;END IF;
 zone:=context->>'timezone';
 IF p_zone IS DISTINCT FROM zone THEN RETURN jsonb_build_object('code','timezone_changed');END IF;
 IF p_local IS NULL OR p_local !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}$' THEN
  RETURN jsonb_build_object('code','invalid_local_time');END IF;
 BEGIN local_time:=p_local::timestamp;EXCEPTION WHEN datetime_field_overflow OR invalid_datetime_format THEN
  RETURN jsonb_build_object('code','invalid_local_time');END;
 IF to_char(local_time,'YYYY-MM-DD"T"HH24:MI')<>p_local THEN
  RETURN jsonb_build_object('code','invalid_local_time');END IF;
 instant:=local_time AT TIME ZONE zone;
 -- A skipped daylight-saving time must not silently become a later time.
 IF instant AT TIME ZONE zone<>local_time THEN RETURN jsonb_build_object('code','invalid_local_time');END IF;
 RETURN jsonb_build_object('code','ok','timezone',zone,'local',p_local,'instant',instant);
END $function$;

-- Re-made from 044:367-376 (live = text). Only change: the caller list gains 'provider'.
CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_list(p_session text, p_client text, p_origin text, p_day date, p_after uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 PERFORM appointment_system.locked_settings_version();
 RETURN appointment_system.entry_studio_calendar_list(p_session, p_client, p_origin, p_day, p_after);
END $function$;

-- Re-made from 044:141-170 (live = text). Changes: the actor becomes staff_scope; staff_sees(scope, the claim's
-- astrologer) in the page's WHERE clause, before the 51-row LIMIT and the cursor, so paging and the next cursor never
-- reveal another astrologer's rows; one coarse access record (format 3, the owner or her).
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_calendar_list(p_session text, p_client text, p_origin text, p_day date, p_after uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE result jsonb; from_time timestamptz; to_time timestamptz; scope jsonb;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_day IS NULL OR NOT isfinite(p_day) OR p_day<(clock_timestamp() AT TIME ZONE (appointment_system.current_business()->>'timezone'))::date-31
    OR p_day>(clock_timestamp() AT TIME ZONE (appointment_system.current_business()->>'timezone'))::date+366 THEN
   RETURN jsonb_build_object('code','invalid_calendar_date'); END IF;
 from_time:=p_day::timestamp AT TIME ZONE (appointment_system.current_business()->>'timezone');
 to_time:=(p_day+1)::timestamp AT TIME ZONE (appointment_system.current_business()->>'timezone');
 WITH page AS (
  SELECT s.id,s.booking_id,s.resource_id,coalesce(b.starts_at,s.starts_at) AS starts_at,coalesce(b.ends_at,s.ends_at) AS ends_at,s.closure_reason,b.full_name,b.state,b.service_snapshot
  FROM appointment_system.slot_claims s LEFT JOIN appointment_system.bookings b ON b.id=s.booking_id
  WHERE s.released_at IS NULL AND (s.booking_id IS NULL OR b.state='confirmed') AND coalesce(b.starts_at,s.starts_at)<to_time AND coalesce(b.ends_at,s.ends_at)>from_time
    AND appointment_system.staff_sees(scope,s.resource_id)
    AND (p_after IS NULL OR s.id>p_after) ORDER BY s.id LIMIT 51
 ), shown AS (SELECT * FROM page ORDER BY id LIMIT 50)
 SELECT jsonb_build_object('code','ok','day',p_day,'timezone',(appointment_system.current_business()->>'timezone'),
   'items',coalesce((SELECT jsonb_agg(jsonb_build_object('id',id,'kind',CASE WHEN booking_id IS NULL THEN 'closure' ELSE 'appointment' END,
      'starts_at',starts_at,'ends_at',ends_at,'reason',CASE WHEN booking_id IS NULL THEN closure_reason ELSE NULL END,
      'name',CASE WHEN booking_id IS NOT NULL THEN full_name ELSE NULL END,
      'service',CASE WHEN booking_id IS NOT NULL THEN service_snapshot->>'name' ELSE NULL END,
      'state',CASE WHEN booking_id IS NOT NULL THEN state ELSE NULL END)||CASE WHEN appointment_system.current_business()->'version'='2'::jsonb THEN jsonb_build_object('resource_id',resource_id,'resource_name',coalesce(service_snapshot->>'resource_name',(SELECT r->>'name' FROM jsonb_array_elements(appointment_system.current_business()->'resources') r WHERE r->>'id'=resource_id)))
      WHEN appointment_system.current_business()->'version'='3'::jsonb THEN jsonb_build_object('resource_id',resource_id,'resource_name',coalesce(service_snapshot->>'resource_name',(SELECT r#>>ARRAY['names',appointment_system.current_business()->'languages'->>0] FROM jsonb_array_elements(appointment_system.current_business()->'providers') r WHERE r->>'id'=resource_id))) ELSE '{}'::jsonb END ORDER BY id) FROM shown),'[]'::jsonb),
   'next_cursor',CASE WHEN (SELECT count(*) FROM page)>50 THEN (SELECT id FROM shown ORDER BY id DESC LIMIT 1) ELSE NULL END)
 INTO result;
 PERFORM appointment_system.record_staff_access(scope,'listed',NULL,p_day,p_day,jsonb_array_length(result->'items'));
 RETURN result;
END $function$;

-- New (interfaces §4.3): her "next three weeks" in one answer. Format 3 only; 0-30 days after `p_from`, inside the
-- list's window (31 days back, 366 ahead); the list's item shape, ordered by time, at most 300 (`truncated` beyond);
-- staff_sees in the WHERE clause before the LIMIT; one coarse access record.
CREATE FUNCTION appointment_system.studio_calendar_range(p_session text,p_client text,p_origin text,p_from date,p_to date) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE scope jsonb; zone text; today date; from_time timestamptz; to_time timestamptz; result jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 zone:=appointment_system.current_business()->>'timezone';
 today:=(clock_timestamp() AT TIME ZONE zone)::date;
 IF p_from IS NULL OR p_to IS NULL OR NOT isfinite(p_from) OR NOT isfinite(p_to) OR p_to<p_from OR p_to-p_from>30
  OR p_from<today-31 OR p_to>today+366 THEN RETURN jsonb_build_object('code','invalid_calendar_date'); END IF;
 from_time:=p_from::timestamp AT TIME ZONE zone;
 to_time:=(p_to+1)::timestamp AT TIME ZONE zone;
 WITH page AS (
  SELECT s.id,s.booking_id,s.resource_id,coalesce(b.starts_at,s.starts_at) AS starts_at,coalesce(b.ends_at,s.ends_at) AS ends_at,s.closure_reason,b.full_name,b.state,b.service_snapshot
  FROM appointment_system.slot_claims s LEFT JOIN appointment_system.bookings b ON b.id=s.booking_id
  WHERE s.released_at IS NULL AND (s.booking_id IS NULL OR b.state='confirmed') AND coalesce(b.starts_at,s.starts_at)<to_time AND coalesce(b.ends_at,s.ends_at)>from_time
   AND appointment_system.staff_sees(scope,s.resource_id)
  ORDER BY coalesce(b.starts_at,s.starts_at),s.id LIMIT 301
 ), shown AS (SELECT * FROM page ORDER BY starts_at,id LIMIT 300)
 SELECT jsonb_build_object('code','ok','from',p_from,'to',p_to,'timezone',zone,
   'items',coalesce((SELECT jsonb_agg(jsonb_build_object('id',id,'kind',CASE WHEN booking_id IS NULL THEN 'closure' ELSE 'appointment' END,
      'starts_at',starts_at,'ends_at',ends_at,'reason',CASE WHEN booking_id IS NULL THEN closure_reason ELSE NULL END,
      'name',CASE WHEN booking_id IS NOT NULL THEN full_name ELSE NULL END,
      'service',CASE WHEN booking_id IS NOT NULL THEN service_snapshot->>'name' ELSE NULL END,
      'state',CASE WHEN booking_id IS NOT NULL THEN state ELSE NULL END,
      'resource_id',resource_id,'resource_name',coalesce(service_snapshot->>'resource_name',(SELECT r#>>ARRAY['names',appointment_system.current_business()->'languages'->>0] FROM jsonb_array_elements(appointment_system.current_business()->'providers') r WHERE r->>'id'=resource_id)))
      ORDER BY starts_at,id) FROM shown),'[]'::jsonb),
   'truncated',(SELECT count(*) FROM page)>300)
 INTO result;
 PERFORM appointment_system.record_staff_access(scope,'ranged',NULL,p_from,p_to,jsonb_array_length(result->'items'));
 RETURN result;
END $$;

-- Re-made from 001:6078-6100 (live = text; never re-made before). Changes: the caller list gains 'provider'; the actor
-- becomes staff_scope; both counts filtered by staff_sees before counting (her counts only); one coarse access record.
CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_month(p_session text, p_client text, p_origin text, p_month date)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE zone text; first_day date;last_day date;scope jsonb;result jsonb;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 zone:=appointment_system.current_business()->>'timezone';
 IF p_month IS NULL OR NOT isfinite(p_month) OR p_month<(clock_timestamp() AT TIME ZONE zone)::date-interval '2 months'
 OR p_month>(clock_timestamp() AT TIME ZONE zone)::date+interval '13 months' THEN RETURN jsonb_build_object('code','invalid_calendar_date'); END IF;
 first_day:=date_trunc('month',p_month)::date;last_day:=(first_day+interval '1 month')::date;
 result:=jsonb_build_object('code','ok','month',first_day,'timezone',zone,'days',coalesce((
  SELECT jsonb_agg(jsonb_build_object('date',day,'appointments',appointments,'closures',closures) ORDER BY day)
  FROM (SELECT day::date AS day,
   (SELECT count(*) FROM appointment_system.bookings b JOIN appointment_system.slot_claims c ON c.booking_id=b.id
    WHERE c.released_at IS NULL AND b.state='confirmed' AND b.starts_at>=day::timestamp AT TIME ZONE zone
    AND b.starts_at<(day+interval '1 day')::timestamp AT TIME ZONE zone AND appointment_system.staff_sees(scope,c.resource_id)) AS appointments,
   (SELECT count(*) FROM appointment_system.slot_claims c WHERE c.booking_id IS NULL AND c.released_at IS NULL
    AND c.starts_at<(day+interval '1 day')::timestamp AT TIME ZONE zone AND c.ends_at>day::timestamp AT TIME ZONE zone
    AND appointment_system.staff_sees(scope,c.resource_id)) AS closures
   FROM generate_series(first_day,last_day-1,interval '1 day') days(day)) totals),'[]'::jsonb));
 PERFORM appointment_system.record_staff_access(scope,'month',NULL,first_day,last_day-1,
  (SELECT coalesce(sum((d->>'appointments')::integer+(d->>'closures')::integer),0)::integer FROM jsonb_array_elements(result->'days') d));
 RETURN result;
END $function$;

-- Her booking page's format 3 facts (interfaces §4.4), additive keys of the detail: the receipt facts (056:96,
-- unchanged), the contact, each person's birth details as kept (one, or two with the second person of 052), the
-- question, the language and the history. `history.by`: `you` for the caller's own actor, for the owner `astrologer`
-- when the astrologer herself moved or cancelled it (review RB-2, additive), `team` for any other staff actor,
-- `visitor` for the booking itself; a reason only to the actor who wrote it and to the owner (C14). A booking
-- whose personal details were removed (055) answers exactly what its row keeps (empty strings and nulls).
CREATE FUNCTION appointment_system.staff_booking_facts(p_booking appointment_system.bookings,p_scope jsonb,p_at timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object(
  'receipt',appointment_system.booking_receipt_facts(p_booking,p_at),
  'contact',jsonb_build_object('name',b.full_name,'mobile',b.phone,'email',b.email),
  'people',jsonb_build_array(jsonb_build_object('name',b.full_name,
    'birth_date',nullif(b.preparation->>'birth_date',''),'birth_time',nullif(b.preparation->>'birth_time',''),
    'birth_place',nullif(b.preparation->>'birth_place','')))
   ||CASE WHEN jsonb_typeof(b.preparation->'person2')='object' THEN jsonb_build_array(jsonb_build_object(
    'name',coalesce(b.preparation#>>'{person2,name}',''),'birth_date',nullif(b.preparation#>>'{person2,birth_date}',''),
    'birth_time',nullif(b.preparation#>>'{person2,birth_time}',''),'birth_place',nullif(b.preparation#>>'{person2,birth_place}','')))
    ELSE '[]'::jsonb END,
  'question',CASE WHEN coalesce(btrim(b.preparation->>'notes'),'')='' THEN NULL ELSE b.preparation->>'notes' END,
  'language',b.language,
  'history',jsonb_build_array(jsonb_build_object('at',b.created_at,'what','booked','by','visitor','from',NULL,
    'to',coalesce((SELECT (a.before_state->>'starts_at')::timestamptz FROM appointment_system.staff_appointment_actions a
      WHERE a.booking_id=b.id AND a.action='reschedule' ORDER BY a.revision LIMIT 1),b.original_starts_at,b.starts_at),'reason',NULL))
   ||coalesce((SELECT jsonb_agg(jsonb_build_object('at',a.created_at,'what',CASE WHEN a.action='reschedule' THEN 'moved' ELSE 'cancelled' END,
     'by',CASE WHEN a.actor=p_scope->>'actor' THEN 'you' WHEN p_scope->>'kind'='owner' AND a.actor LIKE 'provider:%' THEN 'astrologer'
      ELSE 'team' END,
     'from',(a.before_state->>'starts_at')::timestamptz,'to',CASE WHEN a.action='reschedule' THEN a.new_starts_at END,
     'reason',CASE WHEN p_scope->>'kind'='owner' OR a.actor=p_scope->>'actor' THEN a.reason END) ORDER BY a.revision)
    FROM appointment_system.staff_appointment_actions a WHERE a.booking_id=b.id),'[]'::jsonb))
 FROM (SELECT (p_booking).*) b
$$;

-- The detail's answer for one claim the scope sees (the body of 051:328-348 after its actor line, live = text), shared
-- by the detail and the search by booking number so both answer exactly alike. Changes: staff_sees(scope, the claim's
-- astrologer) in the WHERE clause (another astrologer's claim answers exactly as a missing one); format 3 adds the
-- facts above beside `booking_for`.
CREATE FUNCTION appointment_system.staff_appointment_answer(p_scope jsonb,p_claim uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE b appointment_system.bookings%ROWTYPE; spec jsonb; mode text; active boolean;
BEGIN
 SELECT booking.* INTO b FROM appointment_system.bookings booking JOIN appointment_system.slot_claims s ON s.booking_id=booking.id
 WHERE s.id=p_claim AND appointment_system.staff_sees(p_scope,s.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 spec:=appointment_system.current_business();mode:=appointment_system.appointment_change_mode(spec);
 active:=b.state='confirmed' AND (mode='staff_discretion' OR b.starts_at>clock_timestamp()) AND EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL);
 RETURN jsonb_build_object('appointment_changes',mode,'code','ok','claim_id',p_claim,'revision',b.revision,'state',b.state,'name',b.full_name,
 'service',b.service_snapshot->>'name','reference',b.request_id,'starts_at',b.starts_at,'ends_at',b.ends_at,
 'can_cancel',active,
 'can_reschedule',active AND CASE WHEN spec->'version'='3'::jsonb
  THEN EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived')
  ELSE (mode='legacy_notice' OR EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'resources') r WHERE r->>'id'=b.resource_id)) END,
 'policy_guidance',CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' WHEN mode='staff_discretion' THEN 'staff_decision' WHEN EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND action='reschedule') THEN 'staff_review' WHEN b.starts_at>=clock_timestamp()+interval '24 hours' THEN 'full_refund_review'
 WHEN b.starts_at>=clock_timestamp()+interval '12 hours' THEN 'staff_review' ELSE 'late_reschedule_review' END)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name','payment_method',b.payment_method) ELSE '{}'::jsonb END
 ||CASE WHEN b.service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_for',b.booking_for)
   ||appointment_system.staff_booking_facts(b,p_scope,clock_timestamp()) ELSE '{}'::jsonb END;
END $$;

-- Re-made from 044:334-343 (live = text). Only change: the caller list gains 'provider'.
CREATE OR REPLACE FUNCTION appointment_system.studio_appointment_detail(p_session text, p_client text, p_origin text, p_claim uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 PERFORM appointment_system.locked_settings_version();
 RETURN appointment_system.entry_studio_appointment_detail(p_session, p_client, p_origin, p_claim);
END $function$;

-- Re-made from 051:328-348 (live = text). Changes: the actor becomes staff_scope; the answer is built by
-- staff_appointment_answer (the same body, filtered, with the format 3 facts); one access record `opened`.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_appointment_detail(p_session text, p_client text, p_origin text, p_claim uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE scope jsonb; answer jsonb;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 answer:=appointment_system.staff_appointment_answer(scope,p_claim);
 IF answer->>'code'='ok' THEN
  PERFORM appointment_system.record_staff_access(scope,'opened',(SELECT booking_id FROM appointment_system.slot_claims WHERE id=p_claim),NULL,NULL,NULL);
 END IF;
 RETURN answer;
END $function$;

-- New (interfaces §4.3): the staff search by booking number. Format 3 only; exactly the detail's answer for that
-- booking's claim, or `appointment_unavailable` (a malformed, unknown or another astrologer's number alike); one
-- access record `found_by_number`.
CREATE FUNCTION appointment_system.studio_booking_by_number(p_session text,p_client text,p_origin text,p_number text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE scope jsonb; claim uuid; booking uuid; answer jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 IF p_number IS NULL OR p_number !~ '^[0-9]{8}$' THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 SELECT s.id,b.id INTO claim,booking FROM appointment_system.bookings b JOIN appointment_system.slot_claims s ON s.booking_id=b.id
 WHERE b.booking_number=p_number AND appointment_system.staff_sees(scope,b.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 answer:=appointment_system.staff_appointment_answer(scope,claim);
 IF answer->>'code'='ok' THEN PERFORM appointment_system.record_staff_access(scope,'found_by_number',booking,NULL,NULL,NULL); END IF;
 RETURN answer;
END $$;

-- Re-made from 044:345-354 (live = text). Only change: the caller list gains 'provider'.
CREATE OR REPLACE FUNCTION appointment_system.studio_appointment_reschedule(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text, p_start timestamp with time zone)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 PERFORM appointment_system.locked_settings_version();
 RETURN appointment_system.entry_studio_appointment_reschedule(p_session, p_client, p_origin, p_operation, p_claim, p_revision, p_reason, p_start);
END $function$;

-- Re-made from 051:352-440 (live = text; chain 001:4051 -> 010:2 -> 036:600 -> 038:445 -> 039:84 -> 044:49 -> 051:352).
-- Changes: the actor is staff_scope's (her move needs no control_admission, so it works while booking is OFF, C11);
-- staff_sees(scope, her id) in the claim's WHERE clause (another astrologer's claim answers `appointment_unavailable`
-- before any lock or change); both re-checks after a lock repeat staff_scope; one access record `moved` when the move
-- is made (a replay of a saved move writes none).
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_appointment_reschedule(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text, p_start timestamp with time zone)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE policy_mode text; policy_version text; prior_state jsonb; result_state jsonb; actor text;old appointment_system.staff_appointment_actions%ROWTYPE;b appointment_system.bookings%ROWTYPE;
 booking uuid;context uuid;provider text;instant timestamptz;spec jsonb;local_start timestamp;offer record;new_end timestamptz;deadline timestamptz;late boolean;old_snapshot jsonb;snapshot jsonb;
 timing jsonb;scope jsonb;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 actor:=scope->>'actor';
 IF p_operation IS NULL OR p_claim IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR p_start IS NULL OR NOT isfinite(p_start) OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]'
 THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-appointment-operation:'||p_operation::text,0));
 -- Her id (resource_id) cannot change (043's protect_booking_resource), so it is known before the booking row is read.
 SELECT s.booking_id,bk.context_id,bk.resource_id INTO booking,context,provider FROM appointment_system.slot_claims s JOIN appointment_system.bookings bk ON bk.id=s.booking_id WHERE s.id=p_claim
  AND appointment_system.staff_sees(scope,bk.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable');END IF;
 SELECT p.specification,s.policy_version INTO spec,policy_version FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton FOR SHARE OF s;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','time_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(spec);
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 -- Format 3 (D5): her row before her hours are read, after the context and before the capacity window, as checkout (S16).
 IF spec->'version'='3'::jsonb THEN PERFORM 1 FROM appointment_system.provider_profiles WHERE provider_id=provider FOR SHARE; END IF;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 SELECT * INTO old FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.action<>'reschedule' OR old.actor IS DISTINCT FROM actor OR old.claim_id IS DISTINCT FROM p_claim OR old.previous_revision IS DISTINCT FROM p_revision
  OR old.reason IS DISTINCT FROM p_reason OR old.new_starts_at IS DISTINCT FROM p_start THEN RETURN jsonb_build_object('code','request_conflict');END IF;
  RETURN jsonb_build_object('code','rescheduled','revision',old.revision,'starts_at',old.new_starts_at,'ends_at',old.new_ends_at);
 END IF;

 SELECT * INTO b FROM appointment_system.bookings WHERE id=booking;
 -- Format 3 (session 3.1, D-100/D-103): her own gap after, the same effective value her starts below
 -- are found with (resource_schedule_starts); v1 and v2 read the document as before.
 timing:=CASE WHEN spec->'version'='3'::jsonb THEN appointment_system.provider_timing(spec,provider) ELSE spec END;
 PERFORM appointment_system.lock_capacity_window(
  p_start-make_interval(mins=>(timing->>'buffer_before_minutes')::integer),
  p_start+(b.ends_at-b.starts_at)+make_interval(mins=>(timing->>'buffer_after_minutes')::integer),
  (SELECT starts_at FROM appointment_system.slot_claims WHERE id=p_claim),
  (SELECT ends_at FROM appointment_system.slot_claims WHERE id=p_claim));

 PERFORM appointment_system.lock_move_capacity(booking,
  p_start-make_interval(mins=>(timing->>'buffer_before_minutes')::integer),
  p_start+(b.ends_at-b.starts_at)+make_interval(mins=>(timing->>'buffer_after_minutes')::integer));
 SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR UPDATE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 instant:=clock_timestamp();
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed');END IF;
 IF b.state<>'confirmed' OR (policy_mode='legacy_notice' AND b.starts_at<=instant) OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL)
 THEN RETURN jsonb_build_object('code','appointment_unavailable');END IF;
 IF spec->'version'='3'::jsonb AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived') THEN RETURN jsonb_build_object('code','resource_unavailable'); END IF;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb AND policy_mode='staff_discretion' AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'resources') r WHERE r->>'id'=b.resource_id) THEN RETURN jsonb_build_object('code','resource_unavailable'); END IF;
 IF p_start=b.starts_at THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 late:=policy_mode='legacy_notice' AND b.starts_at<instant+interval '12 hours';
 IF late AND (b.preparation->'_legacy_late_reschedule_used'='true'::jsonb OR EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND late_exception))
 THEN RETURN jsonb_build_object('code','late_reschedule_used');END IF;
 IF late AND b.original_starts_at IS NULL AND b.reschedule_deadline_at IS NULL
 THEN RETURN jsonb_build_object('code','original_time_review_required');END IF;
 deadline:=CASE WHEN policy_mode='legacy_notice' THEN coalesce(b.reschedule_deadline_at,CASE WHEN late THEN b.original_starts_at+interval '14 days' END) END;
 SELECT * INTO offer FROM appointment_system.resource_schedule_starts(spec,b.resource_id,
  (extract(epoch FROM b.ends_at-b.starts_at)/60)::integer,
  (p_start AT TIME ZONE (spec->>'timezone'))::date,instant,deadline) s WHERE s.starts_at=p_start;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','time_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(spec);
 new_end:=offer.ends_at;
 IF EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id<>p_claim AND released_at IS NULL AND resource_id=b.resource_id
  AND tstzrange(starts_at,ends_at,'[)')&&tstzrange(offer.occupied_start,offer.occupied_end,'[)'))
 THEN RETURN jsonb_build_object('code','time_already_reserved'); END IF;
 prior_state:=jsonb_build_object('state',b.state,'starts_at',b.starts_at,'ends_at',b.ends_at,'revision',b.revision);
 old_snapshot:=appointment_system.booking_snapshot(b.id);
 snapshot:=old_snapshot||jsonb_build_object('revision',b.revision+1,'starts_at',p_start,'ends_at',new_end);
 BEGIN
  UPDATE appointment_system.slot_claims SET starts_at=offer.occupied_start,ends_at=offer.occupied_end WHERE id=p_claim;
  UPDATE appointment_system.bookings SET starts_at=p_start,ends_at=new_end,revision=revision+1,
  hold_expires_at=CASE WHEN payment_method='online' THEN least(hold_expires_at,p_start) END,receipt_expires_at=greatest(receipt_expires_at,new_end+interval '24 hours'),reschedule_deadline_at=CASE WHEN policy_mode='staff_discretion' THEN b.reschedule_deadline_at ELSE deadline END WHERE id=b.id;
  INSERT INTO appointment_system.staff_appointment_actions(operation_id,claim_id,booking_id,action,actor,reason,previous_revision,revision,starts_at,notice_seconds,policy_guidance,new_starts_at,new_ends_at,late_exception,change_policy_mode,change_policy_version,before_state,after_state)
  VALUES(p_operation,p_claim,b.id,'reschedule',actor,p_reason,b.revision,b.revision+1,b.starts_at,floor(extract(epoch FROM b.starts_at-instant))::bigint,
  CASE WHEN policy_mode='staff_discretion' THEN CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' ELSE 'staff_decision' END WHEN late THEN 'late_reschedule_review' ELSE 'free_reschedule' END,p_start,new_end,late,policy_mode,policy_version,prior_state,jsonb_build_object('state','confirmed','starts_at',p_start,'ends_at',new_end,'revision',b.revision+1));
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,'booking_cancelled','calendar',b.revision,old_snapshot
 WHERE b.service_snapshot->>'meeting'='google_meet' ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,kind,role,b.revision+1,snapshot FROM(VALUES('sheet_booking','client_sheet'),('sheet_booking','agency_sheet'),('booking_calendar','calendar')) jobs(kind,role) WHERE kind<>'booking_calendar' OR b.service_snapshot->>'meeting'='google_meet';
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,'booking_ack',role,b.revision+1,jsonb_build_object('booking_id',b.id,'reference',b.request_id,
  'service',b.service_snapshot->>'name','starts_at',p_start,'ends_at',new_end,'amount_paise',b.amount_paise,'currency',b.currency,'change_kind','rescheduled') FROM(VALUES('customer'),('client')) roles(role) WHERE role<>'customer' OR b.email IS NOT NULL;
 EXCEPTION WHEN exclusion_violation THEN RETURN jsonb_build_object('code','time_already_reserved');END;
 PERFORM appointment_system.record_staff_access(scope,'moved',b.id,NULL,NULL,NULL);
 RETURN jsonb_build_object('code','rescheduled','revision',b.revision+1,'starts_at',p_start,'ends_at',new_end);
END $function$;

-- Re-made from 044:323-332 (live = text). Only change: the caller list gains 'provider'.
CREATE OR REPLACE FUNCTION appointment_system.studio_appointment_cancel(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 PERFORM appointment_system.locked_settings_version();
 RETURN appointment_system.entry_studio_appointment_cancel(p_session, p_client, p_origin, p_operation, p_claim, p_revision, p_reason);
END $function$;

-- Re-made from 051:275-325 (live = text; chain 001:3988 -> 036:553 -> 038:522 -> 039:166 -> 051:275). Changes as the
-- move: the actor is staff_scope's; staff_sees in the claim's WHERE clause; both re-checks repeat staff_scope; one
-- access record `cancelled` when the cancellation is made.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_appointment_cancel(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE policy_mode text; policy_version text; prior_state jsonb; result_state jsonb; actor text;old appointment_system.staff_appointment_actions%ROWTYPE;b appointment_system.bookings%ROWTYPE;
 booking uuid;context uuid;instant timestamptz;guidance text;spec jsonb;snapshot jsonb;old_snapshot jsonb;scope jsonb;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 actor:=scope->>'actor';
 IF p_operation IS NULL OR p_claim IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_change'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-appointment-operation:'||p_operation::text,0));
 SELECT s.booking_id,bk.context_id INTO booking,context FROM appointment_system.slot_claims s JOIN appointment_system.bookings bk ON bk.id=s.booking_id WHERE s.id=p_claim
  AND appointment_system.staff_sees(scope,bk.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 SELECT p.specification,s.policy_version INTO spec,policy_version FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton FOR SHARE OF s;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(spec);
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 SELECT * INTO old FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.action<>'cancel' OR old.actor IS DISTINCT FROM actor OR old.claim_id IS DISTINCT FROM p_claim OR old.previous_revision IS DISTINCT FROM p_revision OR old.reason IS DISTINCT FROM p_reason THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN jsonb_build_object('code','cancelled','revision',old.revision,'policy_guidance',old.policy_guidance);
 END IF;
 SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR UPDATE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 instant:=clock_timestamp();
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed'); END IF;
 IF b.state<>'confirmed' OR (policy_mode='legacy_notice' AND b.starts_at<=instant) OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL) THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 guidance:=CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' WHEN policy_mode='staff_discretion' THEN 'staff_decision' WHEN EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND action='reschedule') THEN 'staff_review' WHEN b.starts_at>=instant+interval '24 hours' THEN 'full_refund_review' WHEN b.starts_at>=instant+interval '12 hours' THEN 'staff_review' ELSE 'late_reschedule_review' END;
 prior_state:=jsonb_build_object('state',b.state,'starts_at',b.starts_at,'ends_at',b.ends_at,'revision',b.revision);
 old_snapshot:=appointment_system.booking_snapshot(b.id);
 snapshot:=old_snapshot||jsonb_build_object('revision',b.revision+1,'state','cancelled','cancelled_at',instant)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('amount_due_paise',0) ELSE '{}'::jsonb END;
 INSERT INTO appointment_system.staff_appointment_actions(operation_id,claim_id,booking_id,action,actor,reason,previous_revision,revision,starts_at,notice_seconds,policy_guidance,change_policy_mode,change_policy_version,before_state,after_state)
 VALUES(p_operation,p_claim,b.id,'cancel',actor,p_reason,b.revision,b.revision+1,b.starts_at,floor(extract(epoch FROM b.starts_at-instant))::bigint,guidance,policy_mode,policy_version,prior_state,jsonb_build_object('state','cancelled','starts_at',b.starts_at,'ends_at',b.ends_at,'revision',b.revision+1));
 UPDATE appointment_system.bookings SET state='cancelled',cancelled_at=instant,revision=revision+1 WHERE id=b.id;
 UPDATE appointment_system.slot_claims SET released_at=instant WHERE id=p_claim;
 -- Never erase accepted evidence or revoke an in-flight completion lease.
 UPDATE appointment_system.delivery_jobs SET state='suppressed',last_error_code='appointment_cancelled'
 WHERE booking_id=b.id AND booking_revision=b.revision AND kind IN ('booking_ack','booking_details','booking_calendar')
 AND state IN ('pending','retry_wait') AND first_attempt_at IS NULL AND payload IS NULL AND provider_id IS NULL AND lease_token IS NULL;
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
 SELECT gen_random_uuid(),b.id,'booking_cancelled','calendar',b.revision,old_snapshot
 WHERE b.service_snapshot->>'meeting'='google_meet'
 ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
 SELECT gen_random_uuid(),b.id,'sheet_booking',role,b.revision+1,snapshot FROM (VALUES('client_sheet'),('agency_sheet')) roles(role);
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision)
 SELECT gen_random_uuid(),b.id,'booking_cancelled',role,b.revision+1 FROM (VALUES('customer'),('client')) roles(role) WHERE role<>'customer' OR b.email IS NOT NULL;
 PERFORM appointment_system.record_staff_access(scope,'cancelled',b.id,NULL,NULL,NULL);
 RETURN jsonb_build_object('code','cancelled','revision',b.revision+1,'policy_guidance',guidance);
END $function$;

-- Re-made from 001:6018-6022 (live = text). Only change: the caller list gains 'provider'.
CREATE OR REPLACE FUNCTION appointment_system.studio_action_result(p_session text, p_client text, p_origin text, p_operation uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']); RETURN appointment_system.entry_studio_action_result(p_session, p_client, p_origin, p_operation); END $function$;

-- Re-made from 037:336-374 (live = text). Changes: the actor is staff_scope's (so only operations whose actor is
-- `provider:<her id>` are found for her; another's answers `operation_not_found`); for her, also only when the
-- operation's booking is one she sees (defence in depth; nothing changes for the owner or versions 1-2).
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_action_result(p_session text, p_client text, p_origin text, p_operation uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE principal_actor text; appointment appointment_system.staff_appointment_actions%ROWTYPE;
 recovery appointment_system.receipt_recoveries%ROWTYPE;review appointment_system.staff_reviews%ROWTYPE;
 target uuid;reference uuid;matches integer;result jsonb;scope jsonb;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 principal_actor:=scope->>'actor';
 IF p_operation IS NULL THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 SELECT * INTO appointment FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation AND staff_appointment_actions.actor=principal_actor;
 SELECT * INTO recovery FROM appointment_system.receipt_recoveries WHERE operation_id=p_operation AND receipt_recoveries.actor=principal_actor;
 SELECT * INTO review FROM appointment_system.staff_reviews WHERE operation_id=p_operation AND staff_reviews.actor=principal_actor;
 matches:=(CASE WHEN appointment.operation_id IS NOT NULL THEN 1 ELSE 0 END)
  +(CASE WHEN recovery.operation_id IS NOT NULL THEN 1 ELSE 0 END)+(CASE WHEN review.operation_id IS NOT NULL THEN 1 ELSE 0 END);
 IF matches=0 THEN RETURN jsonb_build_object('code','operation_not_found','operation_id',p_operation);END IF;
 IF matches<>1 THEN RETURN jsonb_build_object('code','operation_conflict','operation_id',p_operation);END IF;
 IF appointment.operation_id IS NOT NULL THEN
  target:=appointment.booking_id;
  result:=jsonb_build_object('code',CASE WHEN appointment.action='cancel' THEN 'cancelled' ELSE 'rescheduled' END,
   'revision',appointment.revision,'operation_id',p_operation,'starts_at',appointment.new_starts_at,'ends_at',appointment.new_ends_at);
 ELSIF recovery.operation_id IS NOT NULL THEN
  SELECT id INTO target FROM appointment_system.bookings WHERE request_id=recovery.request_id;
  result:=jsonb_build_object('code',CASE WHEN recovery.action='contact_correction' THEN 'contact_corrected' ELSE 'operation_retired' END,
   'revision',recovery.revision,'operation_id',p_operation,'reference',recovery.request_id);
 ELSE
  IF review.item_key NOT LIKE 'payment:%' OR review.action NOT IN('verified_refund','resource_reviewed') THEN
   RETURN jsonb_build_object('code','operation_not_found','operation_id',p_operation);END IF;
  SELECT booking_id INTO target FROM appointment_system.payment_cases WHERE id=substring(review.item_key FROM 9)::uuid;
  result:=jsonb_build_object('code',CASE WHEN review.action='verified_refund' THEN 'refund_verified' ELSE 'resource_reviewed' END,
   'revision',review.revision,'operation_id',p_operation);
 END IF;
 IF principal_actor LIKE 'company:%' AND NOT(EXISTS(SELECT 1 FROM appointment_system.accepted_payments WHERE booking_id=target)
   OR EXISTS(SELECT 1 FROM appointment_system.payment_cases WHERE booking_id=target)) THEN
  RETURN jsonb_build_object('code','operation_not_found','operation_id',p_operation);END IF;
 IF scope->>'kind'='provider' AND NOT EXISTS(SELECT 1 FROM appointment_system.bookings WHERE id=target AND appointment_system.staff_sees(scope,resource_id)) THEN
  RETURN jsonb_build_object('code','operation_not_found','operation_id',p_operation);END IF;
 SELECT request_id INTO reference FROM appointment_system.bookings WHERE id=target;
 RETURN result||jsonb_build_object('reference',reference);
END $function$;

-- Re-made from 051:254-272 (live = text). Not granted to her (no route calls it; interfaces §4.3, step-r D6); the
-- wrapper (001:6042-6046) is unchanged. Changes: the actor is staff_scope's (the agency refusal kept); staff_sees in the
-- booking's WHERE clause; one access record `looked_up` (format 3, the owner).
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_booking_lookup(p_session text, p_client text, p_origin text, p_reference uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE b appointment_system.bookings%ROWTYPE;result jsonb;scope jsonb;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'actor' LIKE 'agency:%' THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 SELECT * INTO b FROM appointment_system.bookings WHERE request_id=p_reference AND appointment_system.staff_sees(scope,resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','booking_unavailable');END IF;
 SELECT jsonb_build_object('code','ok','reference',b.request_id,'revision',b.revision,'state',b.state,'name',b.full_name,'email',b.email,'phone',b.phone,'contact_email_required',(SELECT (specification#>>'{booking_verification,email}')::boolean FROM appointment_system.booking_policies WHERE version=b.policy_version),
 'service',b.service_snapshot->>'name','starts_at',b.starts_at,'ends_at',b.ends_at,'amount_paise',b.amount_paise,'currency',b.currency,
 'claim_id',(SELECT id FROM appointment_system.slot_claims WHERE booking_id=b.id),
 'unresolved_payments',(SELECT count(*) FROM appointment_system.payment_cases WHERE booking_id=b.id AND resolved_at IS NULL),
 'payments',coalesce((SELECT jsonb_agg(x ORDER BY x.observed_at DESC,x.id DESC) FROM (SELECT id,payment_id,status,amount_paise,refunded_paise,currency,captured,observed_at FROM appointment_system.payment_observations WHERE booking_id=b.id ORDER BY observed_at DESC,id DESC LIMIT 20)x),'[]'::jsonb)) INTO result;
 PERFORM appointment_system.record_staff_access(scope,'looked_up',b.id,NULL,NULL,NULL);
 RETURN result||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object(
  'facts_version',2,'resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name',
  'payment_method',b.payment_method,'amount_due_paise',CASE WHEN appointment_system.paid_outside(b.payment_method) AND b.state='confirmed' THEN b.amount_paise ELSE 0 END,
  'location',b.service_snapshot->'location','display_duration',b.service_snapshot->'display_duration') ELSE '{}'::jsonb END;
END $function$;

-- =====================================================================================================
-- 5. The records policy message-traces-v1 widened (interfaces §6; the owner's D-84 approval, 366 days). Last in this
-- file, after every table it reads exists. privacy_due reads privacy_trace_rows and needs no change.
-- =====================================================================================================

-- Re-made from 055:437-467 (live = text). Changes: the message_jobs arm also takes sent account messages (her
-- invitations, 058); fifteen new sources: her sign-in rows (058), the owner's sign-in rows (001, 059) and the access
-- records, each only when finished.
CREATE OR REPLACE FUNCTION appointment_system.privacy_trace_rows(p_cutoff timestamp with time zone)
 RETURNS TABLE(target uuid, day date, source text, key text, row_hash text)
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 WITH limit_day AS (SELECT (p_cutoff AT TIME ZONE 'UTC')::date AS first_kept),
 rows AS (
  SELECT (e.received_at AT TIME ZONE 'UTC')::date d,'message_delivery_events' s,e.provider_request_id||'|'||e.status k,to_jsonb(e)::text body
   FROM appointment_system.message_delivery_events e
  UNION ALL SELECT (j.created_at AT TIME ZONE 'UTC')::date,'message_jobs',j.id::text,to_jsonb(j)::text
   FROM appointment_system.message_jobs j
   WHERE j.state='not_sent' OR (j.subject IN ('code','account') AND j.state IN ('sent','delivery_unknown','failed','suppressed'))
  UNION ALL SELECT (c.expires_at AT TIME ZONE 'UTC')::date,'phone_code_challenges',c.id::text,to_jsonb(c)::text
   FROM appointment_system.phone_code_challenges c
  UNION ALL SELECT (g.expires_at AT TIME ZONE 'UTC')::date,'phone_code_grants',g.digest,to_jsonb(g)::text
   FROM appointment_system.phone_code_grants g
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'phone_code_actions',a.operation_id::text,to_jsonb(a)::text
   FROM appointment_system.phone_code_actions a
  UNION ALL SELECT (c.expires_at AT TIME ZONE 'UTC')::date,'booking_verification_challenges',c.id::text,to_jsonb(c)::text
   FROM appointment_system.booking_verification_challenges c
   WHERE NOT EXISTS(SELECT 1 FROM appointment_system.booking_verification_mail m WHERE m.challenge_id=c.id AND m.state IN ('pending','processing'))
  UNION ALL SELECT (g.expires_at AT TIME ZONE 'UTC')::date,'booking_verification_grants',g.digest,to_jsonb(g)::text
   FROM appointment_system.booking_verification_grants g
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'booking_verification_actions',a.operation_id::text,to_jsonb(a)::text
   FROM appointment_system.booking_verification_actions a
  UNION ALL SELECT (i.processed_at AT TIME ZONE 'UTC')::date,'provider_inbox',i.account_id||'|'||i.environment||'|'||i.event_id,to_jsonb(i)::text
   FROM appointment_system.provider_inbox i WHERE i.provider='resend' AND i.processed_at IS NOT NULL
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'provider_sign_in_events',e.id::text,to_jsonb(e)::text
   FROM appointment_system.provider_sign_in_events e
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'provider_security_events',e.id::text,to_jsonb(e)::text
   FROM appointment_system.provider_security_events e
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'provider_password_attempts',a.id::text,to_jsonb(a)::text
   FROM appointment_system.provider_password_attempts a WHERE a.consumed_at IS NOT NULL OR a.expires_at<p_cutoff
  UNION ALL SELECT (c.expires_at AT TIME ZONE 'UTC')::date,'provider_code_challenges',c.id::text,to_jsonb(c)::text
   FROM appointment_system.provider_code_challenges c
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'provider_code_actions',a.operation_id::text,to_jsonb(a)::text
   FROM appointment_system.provider_code_actions a
  UNION ALL SELECT (greatest(i.expires_at,coalesce(i.used_at,i.revoked_at,i.expires_at)) AT TIME ZONE 'UTC')::date,'provider_invitations',i.id::text,to_jsonb(i)::text
   FROM appointment_system.provider_invitations i WHERE i.used_at IS NOT NULL OR i.revoked_at IS NOT NULL OR i.expires_at<p_cutoff
  UNION ALL SELECT (greatest(s.expires_at,coalesce(s.revoked_at,s.expires_at)) AT TIME ZONE 'UTC')::date,'provider_sessions',s.token_digest,to_jsonb(s)::text
   FROM appointment_system.provider_sessions s WHERE s.revoked_at IS NOT NULL OR s.expires_at<p_cutoff
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'company_account_events',e.id::text,to_jsonb(e)::text
   FROM appointment_system.company_account_events e
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'company_security_events',e.attempt_id::text,to_jsonb(e)::text
   FROM appointment_system.company_security_events e
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'company_login_attempts',a.id::text,to_jsonb(a)::text
   FROM appointment_system.company_login_attempts a WHERE a.consumed_at IS NOT NULL OR a.expires_at<p_cutoff
  UNION ALL SELECT (p.expires_at AT TIME ZONE 'UTC')::date,'company_pending_second_steps',p.digest,to_jsonb(p)::text
   FROM appointment_system.company_pending_second_steps p WHERE p.finished_at IS NOT NULL OR p.revoked_at IS NOT NULL OR p.expires_at<p_cutoff
  UNION ALL SELECT (l.expires_at AT TIME ZONE 'UTC')::date,'company_set_up_links',l.digest,to_jsonb(l)::text
   FROM appointment_system.company_set_up_links l WHERE l.used_at IS NOT NULL OR l.revoked_at IS NOT NULL OR l.expires_at<p_cutoff
  UNION ALL SELECT (coalesce(r.used_at,r.voided_at) AT TIME ZONE 'UTC')::date,'company_recovery_codes',r.subject||'|'||r.set_revision||'|'||r.idx,to_jsonb(r)::text
   FROM appointment_system.company_recovery_codes r WHERE r.used_at IS NOT NULL OR r.voided_at IS NOT NULL
  UNION ALL SELECT (greatest(s.expires_at,coalesce(s.revoked_at,s.expires_at)) AT TIME ZONE 'UTC')::date,'control_company_sessions',s.token_hash,to_jsonb(s)::text
   FROM appointment_system.control_company_sessions s WHERE s.revoked_at IS NOT NULL OR s.expires_at<p_cutoff
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'staff_access_events',e.id::text,to_jsonb(e)::text
   FROM appointment_system.staff_access_events e
 )
 SELECT appointment_system.privacy_day_target('message-traces',r.d),r.d,r.s,r.k,encode(sha256(convert_to(r.body,'UTF8')),'hex')
 FROM rows r,limit_day l WHERE r.d<l.first_kept
$function$;

-- Re-made from 055:479-516 (live = text). Only change: one arm for each new source of privacy_trace_rows (without
-- them the day's removal would stop at CASE_NOT_FOUND).
CREATE OR REPLACE FUNCTION appointment_system.privacy_remove_day(p_kind text, p_target uuid, p_cutoff timestamp with time zone)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE chosen record;removed integer:=0;changed integer;day_rows jsonb;
BEGIN
 SELECT coalesce(jsonb_agg(jsonb_build_object('source',g.source,'keys',g.keys)),'[]'::jsonb) INTO day_rows FROM
  (SELECT r.source,array_agg(r.key) keys FROM (SELECT * FROM appointment_system.privacy_change_rows(p_cutoff) WHERE p_kind='change_record'
    UNION ALL SELECT * FROM appointment_system.privacy_trace_rows(p_cutoff) WHERE p_kind='message_traces') r
   WHERE r.target=p_target GROUP BY r.source) g;
 FOR chosen IN SELECT x->>'source' source,ARRAY(SELECT jsonb_array_elements_text(x->'keys')) keys
  FROM jsonb_array_elements(day_rows) x ORDER BY x->>'source' LOOP
  CASE chosen.source
   WHEN 'company_configuration_actions' THEN DELETE FROM appointment_system.company_configuration_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'provider_profile_actions' THEN DELETE FROM appointment_system.provider_profile_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'staff_appointment_actions' THEN DELETE FROM appointment_system.staff_appointment_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'resource_closure_actions' THEN DELETE FROM appointment_system.resource_closure_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'studio_audit' THEN DELETE FROM appointment_system.studio_audit WHERE id::text=ANY(chosen.keys);
   WHEN 'receipt_recoveries' THEN DELETE FROM appointment_system.receipt_recoveries WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'message_packs' THEN DELETE FROM appointment_system.message_packs WHERE revision::text=ANY(chosen.keys);
   WHEN 'message_delivery_events' THEN DELETE FROM appointment_system.message_delivery_events WHERE provider_request_id||'|'||status=ANY(chosen.keys);
   WHEN 'message_jobs' THEN DELETE FROM appointment_system.message_jobs WHERE id::text=ANY(chosen.keys);
   WHEN 'phone_code_challenges' THEN DELETE FROM appointment_system.phone_code_challenges WHERE id::text=ANY(chosen.keys);
   WHEN 'phone_code_grants' THEN DELETE FROM appointment_system.phone_code_grants WHERE digest=ANY(chosen.keys);
   WHEN 'phone_code_actions' THEN DELETE FROM appointment_system.phone_code_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'staff_reviews' THEN DELETE FROM appointment_system.staff_reviews WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'staff_calendar_actions' THEN DELETE FROM appointment_system.staff_calendar_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'company_sheet_reviews' THEN DELETE FROM appointment_system.company_sheet_reviews WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'booking_verification_challenges' THEN PERFORM appointment_system.privacy_remove_email_code(chosen.keys::uuid[]);
   WHEN 'booking_verification_grants' THEN DELETE FROM appointment_system.booking_verification_grants WHERE digest=ANY(chosen.keys);
   WHEN 'booking_verification_actions' THEN DELETE FROM appointment_system.booking_verification_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'provider_inbox' THEN DELETE FROM appointment_system.provider_inbox WHERE provider='resend' AND processed_at IS NOT NULL
    AND account_id||'|'||environment||'|'||event_id=ANY(chosen.keys);
   WHEN 'provider_sign_in_events' THEN DELETE FROM appointment_system.provider_sign_in_events WHERE id::text=ANY(chosen.keys);
   WHEN 'provider_security_events' THEN DELETE FROM appointment_system.provider_security_events WHERE id::text=ANY(chosen.keys);
   WHEN 'provider_password_attempts' THEN DELETE FROM appointment_system.provider_password_attempts WHERE id::text=ANY(chosen.keys);
   WHEN 'provider_code_challenges' THEN DELETE FROM appointment_system.provider_code_challenges WHERE id::text=ANY(chosen.keys);
   WHEN 'provider_code_actions' THEN DELETE FROM appointment_system.provider_code_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'provider_invitations' THEN DELETE FROM appointment_system.provider_invitations WHERE id::text=ANY(chosen.keys);
   WHEN 'provider_sessions' THEN DELETE FROM appointment_system.provider_sessions WHERE token_digest=ANY(chosen.keys);
   WHEN 'company_account_events' THEN DELETE FROM appointment_system.company_account_events WHERE id::text=ANY(chosen.keys);
   WHEN 'company_security_events' THEN DELETE FROM appointment_system.company_security_events WHERE attempt_id::text=ANY(chosen.keys);
   WHEN 'company_login_attempts' THEN DELETE FROM appointment_system.company_login_attempts WHERE id::text=ANY(chosen.keys);
   WHEN 'company_pending_second_steps' THEN DELETE FROM appointment_system.company_pending_second_steps WHERE digest=ANY(chosen.keys);
   WHEN 'company_set_up_links' THEN DELETE FROM appointment_system.company_set_up_links WHERE digest=ANY(chosen.keys);
   WHEN 'company_recovery_codes' THEN DELETE FROM appointment_system.company_recovery_codes WHERE subject||'|'||set_revision||'|'||idx=ANY(chosen.keys);
   WHEN 'control_company_sessions' THEN DELETE FROM appointment_system.control_company_sessions WHERE token_hash=ANY(chosen.keys);
   WHEN 'staff_access_events' THEN DELETE FROM appointment_system.staff_access_events WHERE id::text=ANY(chosen.keys);
  END CASE;
  GET DIAGNOSTICS changed=ROW_COUNT;removed:=removed+changed;
 END LOOP;
 RETURN removed;
END $function$;

-- =====================================================================================================
-- 6. Grants (interfaces §4.3): every function of this file revoked from PUBLIC (re-made ones keep their grants); her
-- login gets exactly the "P" rows; the company login also gets the two new functions; every helper owner-only.
-- =====================================================================================================
DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('record_staff_access','studio_calendar_actor','staff_actor','staff_signin_start','staff_scope','staff_sees','studio_time_context',
  'studio_resolve_time','studio_calendar_list','entry_studio_calendar_list','studio_calendar_range','studio_calendar_month',
  'staff_booking_facts','staff_appointment_answer','studio_appointment_detail','entry_studio_appointment_detail',
  'studio_booking_by_number','studio_appointment_reschedule','entry_studio_appointment_reschedule','studio_appointment_cancel',
  'entry_studio_appointment_cancel','studio_action_result','entry_studio_action_result','entry_studio_booking_lookup',
  'privacy_trace_rows','privacy_remove_day','entry_studio_session','staff_signin_consume','staff_signin_finish') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
GRANT EXECUTE ON FUNCTION appointment_system.studio_time_context(text,text,text),
 appointment_system.studio_resolve_time(text,text,text,text,text),
 appointment_system.studio_calendar_list(text,text,text,date,uuid),
 appointment_system.studio_calendar_range(text,text,text,date,date),
 appointment_system.studio_calendar_month(text,text,text,date),
 appointment_system.studio_appointment_detail(text,text,text,uuid),
 appointment_system.studio_booking_by_number(text,text,text,text),
 appointment_system.studio_appointment_reschedule(text,text,text,uuid,uuid,integer,text,timestamp with time zone),
 appointment_system.studio_appointment_cancel(text,text,text,uuid,uuid,integer,text),
 appointment_system.studio_action_result(text,text,text,uuid) TO appointment_system_provider_access;
GRANT EXECUTE ON FUNCTION appointment_system.studio_calendar_range(text,text,text,date,date),
 appointment_system.studio_booking_by_number(text,text,text,text) TO appointment_system_company_access;
RESET ROLE;
