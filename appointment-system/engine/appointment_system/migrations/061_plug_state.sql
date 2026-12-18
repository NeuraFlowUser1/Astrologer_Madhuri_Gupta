-- The room's plug, part 1 of 4: the plug's own state (contract `docs/room-plug.md` section 5, section 9.5, section 20, section 22, section 23; the build
-- map 09 section 2). The room's signed request is the website's only evidence of who is acting (RD-48): people, their keys
-- and their passwords live only in the room, so the website keeps no person, key or sign-in proof. It keeps the plug's
-- own state (shut or open, its limits, the session cutoff and the rotation due after a shut) and the operator tool's
-- steps. Nothing here holds a password, a private key, a token, a body or a customer detail. In one file:
--   1. the table plug_state (with the session cutoff, the rotation due after a shut and the room keys reported);
--   2. what 062's plug_open, plug_shut_now and plug_reopen call: the room keys the website reports, the marks a shut
--      leaves, the rotation check;
--   3. the operator tool's steps (the maintenance login): status and limits;
--   4. the emergency booking switch: entry_control_command re-made from its running definition into the switch's
--      body, called with the company session as before or with the principal `operator`, and
--      operator_booking_switch;
--   5. grants.
-- No foreign key joins this table to any other: the backup restores tables in any order. Nothing here adds a timer, a
-- schedule or a due row.
-- Lock order: the migration takes 83124/5 then 83124/4, exclusive. Every function: the caller check (83124/5 shared),
-- 83124/4 shared (the switch: exclusive, as the engine's own), then the rows.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- =====================================================================================================
-- 1. The table (frozen columns of the build map 08 section 4.2 as RD-48 left them; later files may add columns, never rename
-- these).
-- =====================================================================================================

-- 1a. The plug's own state: one row. `shut` until the operator reopens it (a shut by the operator tool or by a
-- restore); `restored_at` is set by the restore barrier and `sessions_after` by every shut, and a room session whose
-- start (`sst`) is not later than either opens no lease and makes no request here again (contract section 9.2, section 22). A shut
-- by the operator also makes a rotation of the room's signing keys due (`rotation_due_since`, with the thumbprints the
-- website held then, `shut_kids`): reopening waits until the deployed website reports a key list sharing none of them
-- (`seen_kids`, written by plug_open when the list changes). Thumbprints are public. The limits (section 5) are changed only
-- by the operator tool.
CREATE TABLE appointment_system.plug_state(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 shut boolean NOT NULL DEFAULT false,
 shut_at timestamptz,
 shut_by text CHECK(shut_by IN ('operator','restore')),
 shut_reason text CHECK(shut_reason IS NULL OR (length(btrim(shut_reason)) BETWEEN 1 AND 500 AND shut_reason !~ '[[:cntrl:]]')),
 restored_at timestamptz,
 reads_per_minute integer NOT NULL DEFAULT 120 CHECK(reads_per_minute BETWEEN 1 AND 6000),
 writes_per_minute integer NOT NULL DEFAULT 12 CHECK(writes_per_minute BETWEEN 1 AND 600),
 requests_per_hour integer NOT NULL DEFAULT 600 CHECK(requests_per_hour BETWEEN 1 AND 100000),
 changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 sessions_after timestamptz,
 rotation_due_since timestamptz,
 shut_kids text[],
 seen_kids text[],
 seen_kids_at timestamptz,
 CONSTRAINT plug_state_shut CHECK(NOT shut OR (shut_at IS NOT NULL AND shut_by IS NOT NULL)),
 CONSTRAINT plug_state_kids CHECK((seen_kids IS NULL)=(seen_kids_at IS NULL)
  AND (shut_kids IS NULL OR rotation_due_since IS NOT NULL)
  AND (seen_kids IS NULL OR (cardinality(seen_kids) BETWEEN 1 AND 2
   AND array_to_string(seen_kids,',') ~ '^[A-Za-z0-9_-]{43}(,[A-Za-z0-9_-]{43})?$'
   AND (cardinality(seen_kids)=1 OR seen_kids[1] COLLATE "C"<seen_kids[2] COLLATE "C")))
  AND (shut_kids IS NULL OR (cardinality(shut_kids) BETWEEN 1 AND 2
   AND array_to_string(shut_kids,',') ~ '^[A-Za-z0-9_-]{43}(,[A-Za-z0-9_-]{43})?$'))));
INSERT INTO appointment_system.plug_state(singleton) VALUES(true);

REVOKE ALL ON TABLE appointment_system.plug_state FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.plug_state TO appointment_system_backup_access;

-- =====================================================================================================
-- 2. The security review's marks, called by 062 (owner-only helpers; contract section 9.5, section 22, section 24).
-- =====================================================================================================

-- The room-key thumbprints the deployed website holds (`plug_config`), reported by plug_open on every request that
-- reaches the database, shut or not: sorted, unique, one or two of 43 base64url characters; written only when they
-- change, so an ordinary request writes nothing here.
CREATE FUNCTION appointment_system.plug_note_kids(p_kids text[]) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF p_kids IS NULL OR cardinality(p_kids) NOT BETWEEN 1 AND 2
  OR EXISTS(SELECT 1 FROM unnest(p_kids) k WHERE k IS NULL OR k !~ '^[A-Za-z0-9_-]{43}$')
  OR (cardinality(p_kids)=2 AND NOT p_kids[1] COLLATE "C"<p_kids[2] COLLATE "C") THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid plug request'; END IF;
 UPDATE appointment_system.plug_state SET seen_kids=p_kids,seen_kids_at=clock_timestamp()
 WHERE singleton AND seen_kids IS DISTINCT FROM p_kids;
END $$;

-- What every shut by the operator leaves (062's plug_shut_now): the session cutoff (no room session that started at
-- or before this instant opens a lease again, so everyone signs in again after a reopen) and, unless one is already
-- due, a rotation of the room's signing keys, remembering the thumbprints the website held.
CREATE FUNCTION appointment_system.plug_shut_marks() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_now timestamptz:=clock_timestamp();
BEGIN
 UPDATE appointment_system.plug_state SET sessions_after=v_now,
  shut_kids=CASE WHEN rotation_due_since IS NULL THEN seen_kids ELSE shut_kids END,
  rotation_due_since=coalesce(rotation_due_since,v_now) WHERE singleton;
END $$;

-- The rotation: `not_needed` (none due), `recorded` (the website reported, after it fell due, a key list sharing no
-- thumbprint with the one it held then) or `required`. When the held list was never reported, any list reported
-- after the shut counts: `status` shows `room_keys_at_shut` empty, and the operator guide says to check the keys.
CREATE FUNCTION appointment_system.plug_rotation_state() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN rotation_due_since IS NULL THEN 'not_needed'
  WHEN seen_kids_at>rotation_due_since AND NOT seen_kids && coalesce(shut_kids,'{}'::text[]) THEN 'recorded'
  ELSE 'required' END FROM appointment_system.plug_state WHERE singleton
$$;

-- 062's plug_reopen asks this first: false while a rotation is required (the plug stays shut); true otherwise, and a
-- recorded rotation is then cleared.
CREATE FUNCTION appointment_system.plug_rotation_done() RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_state text:=appointment_system.plug_rotation_state();
BEGIN
 IF v_state='required' THEN RETURN false; END IF;
 IF v_state='recorded' THEN
  UPDATE appointment_system.plug_state SET rotation_due_since=NULL,shut_kids=NULL WHERE singleton;
 END IF;
 RETURN true;
END $$;

-- =====================================================================================================
-- 3. The operator tool's functions (contract section 23), through the maintenance login (or the migration login, which the
-- caller check lets through as the schema's owner). Bad arguments raise P0422 'invalid plug request'.
-- =====================================================================================================

-- 3a. status: shut or open, the session cutoff, the rotation, the limits, the leases alive and the last requests'
-- actions and outcomes (no person, provider or address).
CREATE FUNCTION appointment_system.plug_operator_status() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE v_state appointment_system.plug_state%ROWTYPE; v_now timestamptz:=clock_timestamp();
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO v_state FROM appointment_system.plug_state WHERE singleton;
 RETURN jsonb_build_object('code','ok',
  'identities',(SELECT jsonb_object_agg(s.subject,coalesce(i.enabled,false)) FROM unnest(ARRAY['plug-team','plug-client']) s(subject)
   LEFT JOIN appointment_system.control_company_identities i ON i.subject=s.subject),
  'shut',v_state.shut,'shut_at',v_state.shut_at,'shut_by',v_state.shut_by,'restored_at',v_state.restored_at,
  'sessions_after',v_state.sessions_after,'rotation',appointment_system.plug_rotation_state(),
  'rotation_due_since',v_state.rotation_due_since,'room_keys_at_shut',to_jsonb(v_state.shut_kids),
  'room_keys_seen',to_jsonb(v_state.seen_kids),'room_keys_seen_at',v_state.seen_kids_at,
  'limits',jsonb_build_object('reads_per_minute',v_state.reads_per_minute,'writes_per_minute',v_state.writes_per_minute,
   'requests_per_hour',v_state.requests_per_hour),
  'leases_alive',(SELECT count(*) FROM appointment_system.plug_leases WHERE ended_at IS NULL AND ends_at>v_now
   AND last_used_at>v_now-interval '30 minutes'),
  'recent',coalesce((SELECT jsonb_agg(jsonb_build_object('action',action,'outcome',outcome,'received_at',received_at)
   ORDER BY received_at DESC,jti_digest) FROM (SELECT action,outcome,received_at,jti_digest FROM appointment_system.plug_requests
   ORDER BY received_at DESC,jti_digest LIMIT 20) r),'[]'::jsonb));
END $$;

-- 3b. limits (contract section 5).
CREATE FUNCTION appointment_system.plug_operator_limits(p_reads integer,p_writes integer,p_hourly integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_reads IS NULL OR p_reads NOT BETWEEN 1 AND 6000 OR p_writes IS NULL OR p_writes NOT BETWEEN 1 AND 600
  OR p_hourly IS NULL OR p_hourly NOT BETWEEN 1 AND 100000 THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid plug request'; END IF;
 UPDATE appointment_system.plug_state SET reads_per_minute=p_reads,writes_per_minute=p_writes,requests_per_hour=p_hourly,
  changed_at=clock_timestamp() WHERE singleton;
 RETURN jsonb_build_object('code','ok','reads_per_minute',p_reads,'writes_per_minute',p_writes,'requests_per_hour',p_hourly);
END $$;

-- =====================================================================================================
-- 4. The emergency booking switch (contract section 23, plan section 14, RD-24): the operator turns booking off or on without the
-- room, through the same entry body as the engine's own switch, with the principal `operator`.
-- =====================================================================================================

-- 4a. The switch's body, moved out of entry_control_command (running definition: pg_get_functiondef on a target
-- migrated to 060, which is 017's text) with only this change: the principal is either the company session's
-- identity (`control_authorize`, both times, exactly as before) or, with no session, the operator; a company identity
-- named like the operator principal is refused, so the two never share operations; the operator's answer is
-- `control_operator_answer`. Everything else is the running text.
CREATE FUNCTION appointment_system.control_command_body(p_principal text,p_token text,p_csrf text,p_operation uuid,
 p_generation uuid,p_revision bigint,p_enabled boolean,p_reason text,p_hash text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE actor text; prior appointment_system.control_operations%ROWTYPE;
 current appointment_system.control_product_state%ROWTYPE; accepted jsonb;
BEGIN
 -- Acquire the exclusive barrier before a principal row, matching business work.
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 IF p_principal IS NULL THEN
  actor:=appointment_system.control_authorize(p_token,'service_controller',p_csrf,false);
  IF actor='operator' THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company session required'; END IF;
 ELSIF p_principal='operator' AND p_token IS NULL AND p_csrf IS NULL THEN actor:=p_principal;
 ELSE RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid control command'; END IF;
 IF p_operation IS NULL OR p_generation IS NULL OR p_revision IS NULL OR p_revision<1
  OR p_enabled IS NULL OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 5 AND 300
  OR p_reason ~ '[[:cntrl:]]' OR coalesce(p_hash,'') !~ '^[a-f0-9]{64}$'
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid control command'; END IF;
 SELECT * INTO prior FROM appointment_system.control_operations WHERE id=p_operation;
 IF FOUND THEN
  IF prior.actor_subject IS DISTINCT FROM actor OR prior.body_hash IS DISTINCT FROM p_hash
   OR prior.expected_generation IS DISTINCT FROM p_generation OR prior.expected_revision IS DISTINCT FROM p_revision
   OR prior.target_enabled IS DISTINCT FROM p_enabled OR prior.reason IS DISTINCT FROM btrim(p_reason)
  THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='control operation conflict'; END IF;
  RETURN CASE WHEN p_principal IS NULL THEN appointment_system.control_command_result(p_token,p_operation)
   ELSE appointment_system.control_operator_answer(p_operation) END;
 END IF;
 IF p_principal IS NULL THEN
  PERFORM appointment_system.control_authorize(p_token,'service_controller',p_csrf,true);
 END IF;
 SELECT * INTO current FROM appointment_system.control_product_state WHERE singleton FOR UPDATE;
 IF NOT FOUND OR current.restore_generation IS DISTINCT FROM p_generation OR current.revision IS DISTINCT FROM p_revision
 THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='control state changed'; END IF;
 IF current.revision=9223372036854775807 THEN
  RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='control revision exhausted'; END IF;
 UPDATE appointment_system.control_command_progress SET state='superseded',updated_at=clock_timestamp()
 WHERE operation_id=current.winning_operation AND state<>'superseded';
 UPDATE appointment_system.control_product_state SET requested_enabled=p_enabled,
  enabled=false,revision=revision+1,activation_epoch=gen_random_uuid(),winning_operation=p_operation,
  updated_at=clock_timestamp(),provenance='company_command' WHERE singleton;
 accepted:=appointment_system.control_snapshot();
 INSERT INTO appointment_system.control_operations(id,actor_subject,body_hash,expected_generation,expected_revision,
  target_enabled,reason,result_snapshot) VALUES(p_operation,actor,p_hash,p_generation,p_revision,p_enabled,btrim(p_reason),accepted);
 INSERT INTO appointment_system.control_command_progress(operation_id,state) VALUES(p_operation,'accepted');
 INSERT INTO appointment_system.control_publications(operation_id,snapshot) VALUES(p_operation,accepted);
 RETURN CASE WHEN p_principal IS NULL THEN appointment_system.control_command_result(p_token,p_operation)
  ELSE appointment_system.control_operator_answer(p_operation) END;
END $function$;

-- 4b. The operator's answer: the receipt and progress exactly as the company's answer has them
-- (entry_control_command_result), and the switch's current state; no session or CSRF value exists here.
CREATE FUNCTION appointment_system.control_operator_answer(p_operation uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE operation appointment_system.control_operations%ROWTYPE; progress appointment_system.control_command_progress%ROWTYPE;
BEGIN
 SELECT * INTO operation FROM appointment_system.control_operations WHERE id=p_operation AND actor_subject='operator';
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT * INTO progress FROM appointment_system.control_command_progress WHERE operation_id=p_operation;
 RETURN jsonb_build_object('receipt',jsonb_build_object('operation_id',operation.id,
  'requested_enabled',operation.target_enabled,'accepted_snapshot',operation.result_snapshot,
  'accepted_at',operation.created_at),'progress',progress.state,'error_code',progress.error_code,
  'current',appointment_system.control_snapshot());
END $function$;

-- 4c. entry_control_command, re-made from its running definition (017's text) as the company-session call of 4a:
-- same signature, owner and grants; its answers and refusals are unchanged.
CREATE OR REPLACE FUNCTION appointment_system.entry_control_command(p_token text, p_csrf text, p_operation uuid, p_generation uuid, p_revision bigint, p_enabled boolean, p_reason text, p_hash text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 RETURN appointment_system.control_command_body(NULL,p_token,p_csrf,p_operation,p_generation,p_revision,p_enabled,p_reason,p_hash);
END $function$;

-- 4d. booking-off / booking-on: the maintenance login, in control_command's own lock order (042's wrapper), against
-- the switch's current generation and revision; the read is refreshed last, so OFF takes effect at the commit and ON
-- follows the worker's publication. The same operation again (same direction and reason) answers its first result.
-- The body digest is of the same canonical body the company route sends.
CREATE FUNCTION appointment_system.operator_booking_switch(p_operation uuid,p_enabled boolean,p_reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE prior appointment_system.control_operations%ROWTYPE; current appointment_system.control_product_state%ROWTYPE;
 result jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR p_enabled IS NULL
  OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 5 AND 300 OR p_reason ~ '[[:cntrl:]]' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid control command'; END IF;
 SELECT * INTO prior FROM appointment_system.control_operations WHERE id=p_operation;
 IF FOUND THEN
  IF prior.actor_subject<>'operator' OR prior.target_enabled<>p_enabled OR prior.reason<>btrim(p_reason) THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='control operation conflict'; END IF;
  RETURN appointment_system.control_operator_answer(p_operation);
 END IF;
 SELECT * INTO current FROM appointment_system.control_product_state WHERE singleton;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='control state changed'; END IF;
 result:=appointment_system.control_command_body('operator',NULL,NULL,p_operation,current.restore_generation,
  current.revision,p_enabled,p_reason,encode(sha256(convert_to(jsonb_build_object('operation_id',p_operation::text,
  'generation',current.restore_generation::text,'revision',current.revision::text,'enabled',p_enabled,
  'reason',btrim(p_reason))::text,'UTF8')),'hex'));
 PERFORM appointment_system.refresh_public_read();
 RETURN result;
END $function$;

-- =====================================================================================================
-- 5. Grants: every function of this file is closed to PUBLIC (the re-made entry_control_command keeps its own: owner
-- only); the maintenance login calls the operator tool's; every other function is an owner-only helper.
-- =====================================================================================================
DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('plug_operator_status','plug_operator_limits','control_command_body','control_operator_answer',
  'entry_control_command','operator_booking_switch','plug_note_kids','plug_shut_marks','plug_rotation_state',
  'plug_rotation_done') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
GRANT EXECUTE ON FUNCTION appointment_system.plug_operator_status(),
 appointment_system.plug_operator_limits(integer,integer,integer),
 appointment_system.operator_booking_switch(uuid,boolean,text) TO appointment_system_maintenance_access;
RESET ROLE;
