-- The room's plug, part 2 of 4: the protocol's own rows (contract `docs/room-plug.md` section 4-section 9, section 15, section 19, section 20, section 22; the
-- build map 08 section 4.2 "062", as build map 09 section 2 and section 12 changed it). The website records every plug request it checks
-- (single use, limits, the processing log), keeps one lease per room session, person, role and provider with the
-- engine session row it authorises through, keeps the sign-out marks and the catalogue lane P builds, makes the two
-- company identities the leases act as, and re-makes the engine's two session checks so that a session is accepted
-- only while its lease is alive and the plug is not shut. The room's signed request is the website's only evidence of
-- who is acting (RD-48); the website still enforces the role, the provider filter, the features and each save's own
-- members here, as Python does first. Nothing here holds a token, a body, a reason, a key-ring value or a customer
-- detail.
-- No foreign key joins these tables to each other, to the session rows or to 061's table: the daily removal pass
-- deletes them in any order (contract section 20).
-- Lock order: 83124/5 shared, the caller check, 83124/4 shared, then the plug's own rows (the lease's advisory lock,
-- then its row); the migration itself takes both exclusively.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- =====================================================================================================
-- 1. The tables (frozen columns of the build map section 4.2; later files may add columns, never rename these).
-- =====================================================================================================

-- 1a. Every request that reached the database (contract section 5, section 20): the website's processing log for the plug, kept at
-- least a year. The primary key is the single-use digest sha256("plug-jti:" || aud || ":" || jti), inserted in the
-- transaction that checks the request. It holds no token, no body, no reason and no customer detail; `sid` is the room
-- session's digest sha256("plug-sid:" || sid), never the session id itself; `booking_id` is resolved here from the
-- claim, reference or case the body names; `auth_time` and `amr` are recorded only (how and when the person signed in
-- at the room). `outcome` is the refusal code, or the action's own answer code once the action has run (plug_record).
CREATE TABLE appointment_system.plug_requests(
 jti_digest text PRIMARY KEY CHECK(jti_digest ~ '^[a-f0-9]{64}$'),
 received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 sub uuid NOT NULL,
 role text NOT NULL CHECK(role IN ('master','client_owner','client_staff')),
 provider_id text CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 action text NOT NULL CHECK(action ~ '^[a-z][a-z_.]{2,60}$'),
 kind text NOT NULL CHECK(kind IN ('read','write')),
 operation_id uuid,
 booking_id uuid,
 sid text NOT NULL CHECK(sid ~ '^[a-f0-9]{64}$'),
 lease_id uuid,
 auth_time timestamptz,
 amr text[] CHECK(amr IS NULL OR cardinality(amr)<=5),
 outcome text CHECK(outcome ~ '^[a-z][a-z0-9_]{1,63}$'),
 finished_at timestamptz,
 CONSTRAINT plug_requests_provider CHECK((role='client_staff')=(provider_id IS NOT NULL)),
 CONSTRAINT plug_requests_finished CHECK(finished_at IS NULL OR (outcome IS NOT NULL AND finished_at>=received_at)));
CREATE INDEX plug_requests_received ON appointment_system.plug_requests(received_at);
CREATE INDEX plug_requests_kind ON appointment_system.plug_requests(kind,received_at);
CREATE INDEX plug_requests_person ON appointment_system.plug_requests(sub,received_at);

-- 1b. Leases (contract section 9): one room session (`sid`, kept as its digest) of one person acting at this website in one
-- role, with the session row the engine authorises through (a company session of the role's identity in owner scope,
-- a provider session for `prv` in provider scope). The session digest is made again from the lease's own row by the
-- website's key ring, so successive leases of one room session share it: at most one open lease per (sid, sub, role,
-- provider) and per session digest. `sst` is the room session's start the token carries (one per room session, at
-- most eight hours before the lease's end). A lease is alive while not ended, before `ends_at` and used within 30
-- minutes; one found otherwise is ended when it is next looked for.
CREATE TABLE appointment_system.plug_leases(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 sid text NOT NULL CHECK(sid ~ '^[a-f0-9]{64}$'),
 sub uuid NOT NULL,
 role text NOT NULL CHECK(role IN ('master','client_owner','client_staff')),
 provider_id text CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 scope text NOT NULL CHECK(scope IN ('owner','provider')),
 identity text,
 session_digest text NOT NULL CHECK(session_digest ~ '^[a-f0-9]{64}$'),
 sst timestamptz NOT NULL,
 sxp timestamptz NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 ends_at timestamptz NOT NULL,
 last_used_at timestamptz NOT NULL,
 fresh_until timestamptz NOT NULL,
 ended_at timestamptz,
 ended_reason text CHECK(ended_reason IN ('idle','expired','session_end','signed_out','shut','restore','engine_refused',
  'ring_changed')),
 CONSTRAINT plug_leases_provider CHECK((role='client_staff')=(provider_id IS NOT NULL)),
 CONSTRAINT plug_leases_scope CHECK((scope='provider')=(role='client_staff')),
 CONSTRAINT plug_leases_identity CHECK(identity IS NOT DISTINCT FROM CASE role WHEN 'master' THEN 'plug-team'
  WHEN 'client_owner' THEN 'plug-client' END),
 CONSTRAINT plug_leases_times CHECK(fresh_until>sst AND fresh_until<=ends_at
  AND ends_at<=least(sxp,sst+interval '8 hours')),
 CONSTRAINT plug_leases_ended CHECK((ended_at IS NULL)=(ended_reason IS NULL)));
CREATE UNIQUE INDEX plug_leases_open ON appointment_system.plug_leases(sid,sub,role,coalesce(provider_id,''))
 WHERE ended_at IS NULL;
CREATE UNIQUE INDEX plug_leases_open_digest ON appointment_system.plug_leases(session_digest) WHERE ended_at IS NULL;
CREATE INDEX plug_leases_person ON appointment_system.plug_leases(sub) WHERE ended_at IS NULL;
CREATE INDEX plug_leases_sid ON appointment_system.plug_leases(sid);

-- 1c. The sign-out mark (contract section 9.6), by the room session's digest: a signed-out room session never opens a lease
-- here again.
CREATE TABLE appointment_system.plug_sign_outs(
 sid text PRIMARY KEY CHECK(sid ~ '^[a-f0-9]{64}$'),
 signed_out_at timestamptz NOT NULL DEFAULT clock_timestamp());

-- 1d. The catalogue lane P builds (contract section 15.2, room map section 9.2), the same rows as plug_catalogue.CATALOGUE (a test
-- proves them equal); part B adds its own rows (068). `scope` none (no lease), owner, or any (owner for the master and
-- the client owner, provider for client staff); `features` the twelve values of room map section 9.1, any one of which allows
-- a client key; `old_format` the action also works while the saved settings are format 1 or 2. A row's master-only
-- status lives in its roles (CR-M1): a row a client role reaches names at least one feature (except the three named
-- below), and a row only the master reaches names none.
CREATE TABLE appointment_system.plug_actions(
 name text PRIMARY KEY CHECK(name ~ '^[a-z][a-z_.]{2,60}$'),
 kind text NOT NULL CHECK(kind IN ('read','write')),
 scope text NOT NULL CHECK(scope IN ('none','owner','any')),
 roles text[] NOT NULL CHECK(cardinality(roles) BETWEEN 1 AND 3
  AND roles<@ARRAY['master','client_owner','client_staff']),
 features text[] NOT NULL CHECK(features<@ARRAY['bookings.see','bookings.change','hours.see','hours.change','fees.see',
  'fees.change','inquiries.see','inquiries.answer','payments.see','booking.change','website.see','website.change']),
 old_format boolean NOT NULL,
 CONSTRAINT plug_actions_clients CHECK(NOT roles&&ARRAY['client_owner','client_staff'] OR cardinality(features)>0
  OR name IN ('plug.hello','plug.sign_out','site.state')),
 CONSTRAINT plug_actions_master CHECK(roles&&ARRAY['client_owner','client_staff'] OR cardinality(features)=0));
INSERT INTO appointment_system.plug_actions(name,kind,scope,roles,features,old_format) VALUES
 ('plug.hello','read','none','{master,client_owner,client_staff}','{}',true),
 ('plug.sign_out','write','none','{master,client_owner,client_staff}','{}',true),
 ('site.booking','write','owner','{master,client_owner}','{booking.change}',false),
 ('bookings.range','read','any','{master,client_owner,client_staff}','{bookings.see}',false),
 ('bookings.find','read','any','{master,client_owner,client_staff}','{bookings.see}',false),
 ('bookings.detail','read','any','{master,client_owner,client_staff}','{bookings.see}',false),
 ('bookings.move','write','any','{master,client_owner,client_staff}','{bookings.change}',false),
 ('bookings.cancel','write','any','{master,client_owner,client_staff}','{bookings.change}',false),
 ('bookings.correct_contact','write','owner','{master,client_owner}','{bookings.change}',false),
 ('bookings.close_time','write','any','{master,client_owner,client_staff}','{bookings.change}',false),
 ('bookings.open_time','write','any','{master,client_owner,client_staff}','{bookings.change}',false),
 ('hours.read','read','owner','{master,client_owner}','{hours.see}',false),
 ('hours.save','write','owner','{master,client_owner}','{hours.change}',false),
 ('fees.read','read','owner','{master,client_owner}','{fees.see}',false),
 ('fees.save','write','owner','{master,client_owner}','{fees.change}',false),
 ('payments.done','write','owner','{master}','{}',false),
 ('website.read','read','owner','{master,client_owner}','{website.see}',false),
 ('website.save','write','owner','{master,client_owner}','{website.change}',false),
 ('connections.link','write','owner','{master,client_owner}','{bookings.change}',false),
 ('connections.finish','write','owner','{master}','{}',false);

-- 1e. The engine's session tables learn the lease (re-made from their running definitions on a target migrated to
-- 061; their `created_at < fresh_until` checks stay as they are): a provider session may be made by the plug, and
-- either kind of session row may end because its lease ended.
ALTER TABLE appointment_system.provider_sessions DROP CONSTRAINT provider_sessions_method_check,
 ADD CONSTRAINT provider_sessions_method_check CHECK(method=ANY(ARRAY['code'::text,'password'::text,'invitation'::text,
  'reset'::text,'plug'::text]));
ALTER TABLE appointment_system.provider_sessions DROP CONSTRAINT provider_sessions_revoked_reason_check,
 ADD CONSTRAINT provider_sessions_revoked_reason_check CHECK(revoked_reason=ANY(ARRAY['signed_out'::text,
  'everywhere'::text,'password_changed'::text,'number_changed'::text,'disabled'::text,'archived'::text,'removed'::text,
  'restore'::text,'lease_ended'::text]));
ALTER TABLE appointment_system.control_company_sessions DROP CONSTRAINT control_company_sessions_ended_reason_check,
 ADD CONSTRAINT control_company_sessions_ended_reason_check CHECK(ended_reason=ANY(ARRAY['signed_out'::text,
  'ended_by_owner'::text,'others_ended'::text,'password_changed'::text,'second_step_changed'::text,'recovered'::text,
  'reset_by_team'::text,'restore'::text,'lease_ended'::text]));

REVOKE ALL ON TABLE appointment_system.plug_requests,appointment_system.plug_leases,appointment_system.plug_sign_outs,
 appointment_system.plug_actions FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.plug_requests,appointment_system.plug_leases,appointment_system.plug_sign_outs,
 appointment_system.plug_actions TO appointment_system_backup_access;

-- =====================================================================================================
-- 2. Ending leases (contract section 9.5) and the two company identities (section 6). Owner-only helpers unless granted below.
-- =====================================================================================================

-- 2a. Every Google link or attempt a session issued stops working when the lease behind it ends (contract section 9.5,
-- section 15.2). The session digest is made again for the next lease of the same room session, so a link must not come back
-- to life with it: an ended lease's links and attempts expire now. A later file may re-make this function to add
-- its own link table (from its running definition, with only that addition).
CREATE FUNCTION appointment_system.plug_lease_links_end(p_digest text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_now timestamptz:=clock_timestamp();
BEGIN
 UPDATE appointment_system.google_resource_owner_links SET expires_at=v_now
 WHERE parent_digest=p_digest AND expires_at>v_now;
 UPDATE appointment_system.google_resource_attempts SET expires_at=v_now
 WHERE authority='company' AND parent_digest=p_digest AND finished_at IS NULL AND expires_at>v_now;
END $function$;

-- 2b. One lease ends: the lease, its session row (`lease_ended`) and its links, in this transaction. Answers false
-- when the lease was already ended.
CREATE FUNCTION appointment_system.plug_close_lease(p_lease uuid,p_reason text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_lease appointment_system.plug_leases%ROWTYPE;v_now timestamptz:=clock_timestamp();
BEGIN
 UPDATE appointment_system.plug_leases SET ended_at=v_now,ended_reason=p_reason
 WHERE id=p_lease AND ended_at IS NULL RETURNING * INTO v_lease;
 IF NOT FOUND THEN RETURN false; END IF;
 IF v_lease.scope='owner' THEN
  UPDATE appointment_system.control_company_sessions SET revoked_at=v_now,ended_reason='lease_ended'
  WHERE token_hash=v_lease.session_digest AND revoked_at IS NULL;
 ELSE
  UPDATE appointment_system.provider_sessions SET revoked_at=v_now,revoked_reason='lease_ended'
  WHERE token_digest=v_lease.session_digest AND revoked_at IS NULL;
 END IF;
 PERFORM appointment_system.plug_lease_links_end(v_lease.session_digest);
 RETURN true;
END $function$;

-- 2c. Is this lease alive for this person in this role (contract section 9.2): not ended, before its end, used within the
-- last 30 minutes. Used by every function that takes a lease id.
CREATE FUNCTION appointment_system.plug_lease_alive(p_lease uuid,p_sub uuid,p_role text,p_provider text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT EXISTS(SELECT 1 FROM appointment_system.plug_leases l WHERE l.id=p_lease AND l.sub=p_sub AND l.role=p_role
  AND l.provider_id IS NOT DISTINCT FROM p_provider AND l.ended_at IS NULL AND l.ends_at>clock_timestamp()
  AND l.last_used_at>clock_timestamp()-interval '30 minutes')
$function$;

-- 2d. End every open lease of one room session, or every open lease when none is given (the shut and the restore
-- barrier), with their session rows and links. Answers how many ended.
CREATE FUNCTION appointment_system.plug_end_leases(p_reason text,p_sid text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_id uuid;v_count integer:=0;
BEGIN
 IF p_reason IS NULL OR p_reason NOT IN ('idle','expired','session_end','signed_out','shut','restore','engine_refused',
  'ring_changed') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid lease end'; END IF;
 FOR v_id IN SELECT id FROM appointment_system.plug_leases WHERE ended_at IS NULL AND (p_sid IS NULL OR sid=p_sid)
  ORDER BY id FOR UPDATE LOOP
  IF appointment_system.plug_close_lease(v_id,p_reason) THEN v_count:=v_count+1; END IF;
 END LOOP;
 RETURN v_count;
END $function$;

-- 2e. The two company identities (contract section 6): `plug-team` for master leases and `plug-client` for client-owner
-- leases, each enabled, with the audience `installation:<id>`, both capabilities and the installation's own team
-- address (the engine's identity check pins it). Made when missing; an existing one is left as it is. No password,
-- no credential and no set-up link belongs to either.
CREATE FUNCTION appointment_system.plug_provision_identities() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_audience text;v_email text;v_made integer;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT 'installation:'||installation_id::text INTO v_audience FROM appointment_system.installation WHERE singleton;
 v_email:=appointment_system.installation_value('owners.agency_email');
 IF v_audience IS NULL OR v_email IS NULL THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='installation is not configured'; END IF;
 INSERT INTO appointment_system.control_company_identities(subject,email,audience,capabilities,enabled)
 VALUES('plug-team',v_email,v_audience,ARRAY['service_controller','obligation_handler'],true),
       ('plug-client',v_email,v_audience,ARRAY['service_controller','obligation_handler'],true)
 ON CONFLICT(subject) DO NOTHING;
 GET DIAGNOSTICS v_made=ROW_COUNT;
 RETURN jsonb_build_object('code','ok','made',v_made);
END $function$;

-- =====================================================================================================
-- 3. Features and the member comparison (contract section 7; room map section 9.1, section 9.3), the SQL twins of
-- plug_catalogue.effective and plug_features.
-- =====================================================================================================

-- 3a. A client key's effective features: its features, sorted, once every change value is checked to come with its
-- see value (`booking.change` and `payments.see` stand alone). NULL for the master (no grants) and for grants that
-- are unknown, repeated or hold a change value without its see value (plug_open refuses those).
CREATE FUNCTION appointment_system.plug_effective(p_grants text[]) RETURNS text[]
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT CASE WHEN p_grants IS NULL THEN NULL
  WHEN EXISTS(SELECT 1 FROM unnest(p_grants) g WHERE g IS NULL OR NOT g=ANY(ARRAY['bookings.see','bookings.change',
   'hours.see','hours.change','fees.see','fees.change','inquiries.see','inquiries.answer','payments.see',
   'booking.change','website.see','website.change']))
   OR (SELECT count(DISTINCT g) FROM unnest(p_grants) g)<>cardinality(p_grants)
   OR EXISTS(SELECT 1 FROM unnest(p_grants) g JOIN (VALUES('bookings.change','bookings.see'),('hours.change','hours.see'),
    ('fees.change','fees.see'),('inquiries.answer','inquiries.see'),('website.change','website.see')) pair(change,see)
    ON pair.change=g WHERE NOT pair.see=ANY(p_grants))
  THEN NULL
  ELSE ARRAY(SELECT g FROM unnest(p_grants) g ORDER BY g COLLATE "C") END
$function$;

-- 3b. A list of objects with unique string ids, as its ids in order; NULL when the value is not one.
CREATE FUNCTION appointment_system.plug_section_ids(p_value jsonb) RETURNS text[]
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT CASE WHEN jsonb_typeof(p_value)='array'
  AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_value) e WHERE jsonb_typeof(e)<>'object'
   OR jsonb_typeof(e->'id') IS DISTINCT FROM 'string')
  AND (SELECT count(DISTINCT e->>'id')=count(*) FROM jsonb_array_elements(p_value) e)
 THEN coalesce((SELECT array_agg(x.e->>'id' ORDER BY x.o) FROM jsonb_array_elements(p_value) WITH ORDINALITY x(e,o)),
  '{}'::text[]) END
$function$;

-- 3c. The changes a new format 3 document makes to the saved one, by room map section 9.3: the distinct (save action, client
-- feature) pairs of the changed members, `{members: [[action, feature], ...]}` ordered by action then feature, with null
-- for a member only the master may change (feature) or that no save may change (action: `version`). Members compare
-- as JSON values; a shape this cannot read is `website.save`'s, master only.
CREATE FUNCTION appointment_system.plug_settings_sections(p_old jsonb,p_new jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_found text[]:='{}';v_name text;v_inner text;v_before jsonb;v_after jsonb;v_old_ids text[];v_new_ids text[];
 v_id text;v_old_item jsonb;v_new_item jsonb;
BEGIN
 -- Each changed member is noted as 'action|feature', '' standing for none.
 IF jsonb_typeof(p_old) IS DISTINCT FROM 'object' OR jsonb_typeof(p_new) IS DISTINCT FROM 'object' THEN
  v_found:=v_found||'website.save|'::text;
 ELSE
  FOR v_name IN SELECT k FROM (SELECT jsonb_object_keys(p_old) k UNION SELECT jsonb_object_keys(p_new)) s
   ORDER BY k COLLATE "C" LOOP
   v_before:=p_old->v_name;v_after:=p_new->v_name;
   CONTINUE WHEN v_before IS NOT DISTINCT FROM v_after;
   IF v_name='version' THEN
    v_found:=v_found||'|'::text;
   ELSIF v_name IN ('slot_step_minutes','notice_minutes','horizon_days','buffer_before_minutes','buffer_after_minutes',
    'location','booking_verification','required_contacts') THEN
    v_found:=v_found||'website.save|website.change'::text;
   ELSIF v_name IN ('site','messages') THEN
    IF jsonb_typeof(v_before) IS DISTINCT FROM 'object' OR jsonb_typeof(v_after) IS DISTINCT FROM 'object' THEN
     v_found:=v_found||'website.save|'::text;
    ELSE
     FOR v_inner IN SELECT k FROM (SELECT jsonb_object_keys(v_before) k UNION SELECT jsonb_object_keys(v_after)) s LOOP
      CONTINUE WHEN v_before->v_inner IS NOT DISTINCT FROM v_after->v_inner;
      IF (v_name='site' AND v_inner IN ('online_payment','offers','enquiry','booking_for_someone_else','birth_details'))
       OR (v_name='messages' AND v_inner='channels') THEN
       v_found:=v_found||'website.save|website.change'::text;
      ELSE v_found:=v_found||'website.save|'::text; END IF;
     END LOOP;
    END IF;
   ELSIF v_name IN ('providers','services') THEN
    v_old_ids:=appointment_system.plug_section_ids(v_before);v_new_ids:=appointment_system.plug_section_ids(v_after);
    IF v_old_ids IS NULL OR v_new_ids IS NULL THEN
     v_found:=v_found||'website.save|'::text;
    ELSE
     -- People or services added, removed or reordered: the master's, through fees.save.
     IF v_old_ids IS DISTINCT FROM v_new_ids THEN v_found:=v_found||'fees.save|'::text; END IF;
     FOR v_id IN SELECT unnest(v_old_ids) INTERSECT SELECT unnest(v_new_ids) LOOP
      SELECT e INTO v_old_item FROM jsonb_array_elements(v_before) e WHERE e->>'id'=v_id;
      SELECT e INTO v_new_item FROM jsonb_array_elements(v_after) e WHERE e->>'id'=v_id;
      FOR v_inner IN SELECT k FROM (SELECT jsonb_object_keys(v_old_item) k UNION SELECT jsonb_object_keys(v_new_item)) s LOOP
       CONTINUE WHEN v_old_item->v_inner IS NOT DISTINCT FROM v_new_item->v_inner;
       IF (v_name='providers' AND v_inner='shown')
        OR (v_name='services' AND v_inner IN ('enabled','duration_minutes','pricing')) THEN
        v_found:=v_found||'fees.save|fees.change'::text;
       ELSIF (v_name='providers' AND v_inner IN ('names','status','booking'))
        OR (v_name='services' AND v_inner IN ('names','provider_id','required_preparation','meetings','location')) THEN
        v_found:=v_found||'fees.save|'::text;
       ELSIF v_name='providers' AND v_inner='self_service' THEN NULL;
       ELSE v_found:=v_found||'website.save|'::text; END IF;
      END LOOP;
     END LOOP;
    END IF;
   ELSE
    v_found:=v_found||'website.save|'::text;
   END IF;
  END LOOP;
 END IF;
 RETURN appointment_system.plug_section_members(v_found);
END $function$;

-- 3d. The same for a provider profile: `hours` and `contact_hours` are hours.save's with `hours.change`; `contact` and
-- `answering_phone` website.save's with `website.change`; anything else website.save's, master only.
CREATE FUNCTION appointment_system.plug_profile_sections(p_old jsonb,p_new jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_found text[]:='{}';v_name text;
BEGIN
 IF jsonb_typeof(p_old) IS DISTINCT FROM 'object' OR jsonb_typeof(p_new) IS DISTINCT FROM 'object' THEN
  v_found:=v_found||'website.save|'::text;
 ELSE
  FOR v_name IN SELECT k FROM (SELECT jsonb_object_keys(p_old) k UNION SELECT jsonb_object_keys(p_new)) s LOOP
   CONTINUE WHEN p_old->v_name IS NOT DISTINCT FROM p_new->v_name;
   IF v_name IN ('hours','contact_hours') THEN v_found:=v_found||'hours.save|hours.change'::text;
   ELSIF v_name IN ('contact','answering_phone') THEN v_found:=v_found||'website.save|website.change'::text;
   ELSE v_found:=v_found||'website.save|'::text; END IF;
  END LOOP;
 END IF;
 RETURN appointment_system.plug_section_members(v_found);
END $function$;

-- 3e. The answer of 3c and 3d from their noted 'action|feature' pairs: distinct, ordered, '' as null.
CREATE FUNCTION appointment_system.plug_section_members(p_found text[]) RETURNS jsonb
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT jsonb_build_object('members',coalesce((SELECT jsonb_agg(jsonb_build_array(nullif(split_part(m,'|',1),''),
   nullif(split_part(m,'|',2),'')) ORDER BY split_part(m,'|',1) COLLATE "C",split_part(m,'|',2) COLLATE "C")
  FROM (SELECT DISTINCT m FROM unnest(p_found) m) d),'[]'::jsonb))
$function$;

-- 3f. Whether a save may make these changes (room map section 9.6 rule 5): every changed member is the save's own, and a
-- client key (effective features given) holds each one's feature. NULL effective features: the master.
CREATE FUNCTION appointment_system.plug_changes_allowed(p_changes jsonb,p_action text,p_effective text[]) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_changes->'members') m
  WHERE m->>0 IS DISTINCT FROM p_action OR (p_effective IS NOT NULL AND (m->>1 IS NULL OR NOT (m->>1)=ANY(p_effective))))
$function$;

-- =====================================================================================================
-- 4. Opening a request (contract section 4 step 7, section 5, section 9.1-section 9.3, section 17, section 19): plug_open and its helpers.
-- =====================================================================================================

-- 4a. A refusal: written on the request's record (unless the request was a replay, whose record is the first
-- one's), then answered as exactly its code (plus `retry_after`).
CREATE FUNCTION appointment_system.plug_open_refusal(p_jti_digest text,p_record boolean,p_code text,p_retry integer)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
BEGIN
 IF p_record THEN
  UPDATE appointment_system.plug_requests SET outcome=p_code,finished_at=clock_timestamp()
  WHERE jti_digest=p_jti_digest AND finished_at IS NULL;
 END IF;
 RETURN jsonb_build_object('code',p_code)||CASE WHEN p_retry IS NULL THEN '{}'::jsonb
  ELSE jsonb_build_object('retry_after',p_retry) END;
END $function$;

-- 4b. One limit (section 5): the requests of one kind (or every kind) within a window, counted from the record, the request
-- being checked included and requests refused by a limit left out; of everyone, of one person, or of client roles
-- only. Over the limit: the seconds until enough of the counted requests have left the window for one more to pass.
CREATE FUNCTION appointment_system.plug_limit_wait(p_kind text,p_limit integer,p_window interval,p_now timestamptz,
 p_sub uuid,p_clients boolean) RETURNS integer
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_count bigint;v_oldest timestamptz;
BEGIN
 SELECT count(*) INTO v_count FROM appointment_system.plug_requests WHERE received_at>p_now-p_window
  AND (p_kind IS NULL OR kind=p_kind) AND (p_sub IS NULL OR sub=p_sub) AND (NOT p_clients OR role<>'master')
  AND outcome IS DISTINCT FROM 'please_wait';
 IF v_count<=p_limit THEN RETURN NULL; END IF;
 SELECT received_at INTO v_oldest FROM appointment_system.plug_requests WHERE received_at>p_now-p_window
  AND (p_kind IS NULL OR kind=p_kind) AND (p_sub IS NULL OR sub=p_sub) AND (NOT p_clients OR role<>'master')
  AND outcome IS DISTINCT FROM 'please_wait'
  ORDER BY received_at OFFSET v_count-p_limit-1 LIMIT 1;
 RETURN greatest(1,ceil(extract(epoch FROM v_oldest+p_window-p_now))::integer);
END $function$;

-- 4c. The limits of one request (section 5, security review L1). Each website limit L (reads or writes a minute, requests an
-- hour) holds for everyone together. Client roles together may use only L minus a quarter of it (rounded down), which
-- stays reserved for the master, and one client person at most half of L (at least one). Answers the wait in seconds,
-- or NULL.
CREATE FUNCTION appointment_system.plug_limits(p_kind text,p_sub uuid,p_role text,p_state appointment_system.plug_state,
 p_now timestamptz) RETURNS integer
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_minute integer:=CASE p_kind WHEN 'read' THEN p_state.reads_per_minute ELSE p_state.writes_per_minute END;
 v_hour integer:=p_state.requests_per_hour;
BEGIN
 IF p_role='master' THEN
  RETURN coalesce(appointment_system.plug_limit_wait(p_kind,v_minute,interval '1 minute',p_now,NULL,false),
   appointment_system.plug_limit_wait(NULL,v_hour,interval '1 hour',p_now,NULL,false));
 END IF;
 RETURN coalesce(
  appointment_system.plug_limit_wait(p_kind,greatest(1,ceil(v_minute/2.0)::integer),interval '1 minute',p_now,p_sub,false),
  appointment_system.plug_limit_wait(p_kind,v_minute-v_minute/4,interval '1 minute',p_now,NULL,true),
  appointment_system.plug_limit_wait(NULL,greatest(1,ceil(v_hour/2.0)::integer),interval '1 hour',p_now,p_sub,false),
  appointment_system.plug_limit_wait(NULL,v_hour-v_hour/4,interval '1 hour',p_now,NULL,true));
END $function$;

-- 4d. A request refused by a limit keeps its record while fewer than 60 such refusals fell in the last minute; past
-- that, its record is not kept (security review L1: a flood writes no rows). Its `jti` is then not spent: the request
-- never ran.
CREATE FUNCTION appointment_system.plug_wait(p_jti_digest text,p_wait integer,p_now timestamptz) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
BEGIN
 IF (SELECT count(*) FROM appointment_system.plug_requests WHERE received_at>p_now-interval '1 minute'
   AND outcome='please_wait')>=60 THEN
  DELETE FROM appointment_system.plug_requests WHERE jti_digest=p_jti_digest;
  RETURN jsonb_build_object('code','please_wait','retry_after',p_wait);
 END IF;
 RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'please_wait',p_wait);
END $function$;

-- 4e. One request, in one transaction (section 9.2): the room-key thumbprints the website holds are noted first (061's
-- plug_note_kids); then the lease's advisory lock; then the request's record (single use) and, in the contract's
-- order: shut; a room session signed out, or begun at or before the last restore or shut (`sign_in_required`); a
-- replay; the limits; a staff member's provider not archived; role, features, the named resource (the agency copy, a
-- staff closure of another provider, a client owner's connection link, room map section 9.6 rules 1-3); each save's revision
-- and own members (rule 5); the settings format; then the lease (used, or opened with its session row, both carrying
-- the same times). `p_sid` is the room session's digest and `p_sst` its start, one per room session (CR-S1: a lease and
-- every later lease of the same room session carry the same `sst`); `p_kids` the website's configured room-key
-- thumbprints; `p_revision` the revision a save names. A save is compared only at the revision it names (else
-- `company_state_changed`), and a settings save as the document the engine would write: 063's plug_settings_merge
-- fills a client's document from the saved one (security review M3, as `owner_operations.merge_settings` in Python).
-- Every request accepted on a lease makes it fresh for ten minutes (P-2: the engine's own freshness checks are kept
-- satisfied; freshness is no longer a security property, the 60-second single-use token bound to the method, address
-- and body is). Answers {code:'ok', lease_id, scope, format} or {code:<refusal>, retry_after?}.
CREATE FUNCTION appointment_system.plug_open(p_jti_digest text,p_sub uuid,p_role text,p_provider text,p_grants text[],
 p_sid text,p_sst timestamptz,p_sxp timestamptz,p_auth_time timestamptz,p_amr text[],p_action text,p_operation uuid,
 p_claim uuid,p_reference uuid,p_case uuid,p_resource text,p_session_digest text,p_csrf_hash text,p_document jsonb,
 p_profile_provider text,p_kids text[],p_revision bigint) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_now timestamptz:=clock_timestamp();v_rule appointment_system.plug_actions%ROWTYPE;
 v_state appointment_system.plug_state%ROWTYPE;v_lease appointment_system.plug_leases%ROWTYPE;v_found boolean;
 v_record boolean;v_effective text[];v_format integer;v_changes jsonb;v_old jsonb;v_scope text;v_identity text;
 v_wait integer;v_ends timestamptz;v_fresh timestamptz;v_rows integer;v_generation uuid;v_document jsonb;
 v_revision bigint;v_people text[];
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO v_rule FROM appointment_system.plug_actions WHERE name=p_action;
 IF NOT FOUND OR p_action='plug.sign_out' OR p_jti_digest IS NULL OR p_jti_digest!~'^[a-f0-9]{64}$' OR p_sub IS NULL
  OR p_role IS NULL OR p_role NOT IN ('master','client_owner','client_staff')
  OR (p_role='client_staff') IS DISTINCT FROM (p_provider IS NOT NULL) OR coalesce(p_provider,'a')!~'^[a-z0-9][a-z0-9-]{0,79}$'
  OR p_sid IS NULL OR p_sid!~'^[a-f0-9]{64}$' OR p_sst IS NULL OR p_sxp IS NULL OR p_sxp<=p_sst
  OR p_sxp>p_sst+interval '8 hours'
  OR (v_rule.scope<>'none' AND (coalesce(p_session_digest,'')!~'^[a-f0-9]{64}$' OR coalesce(p_csrf_hash,'')!~'^[a-f0-9]{64}$'))
  OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR (p_amr IS NOT NULL AND cardinality(p_amr)>5)
  OR (p_action IN ('fees.save','website.save','hours.save')) IS DISTINCT FROM (p_document IS NOT NULL)
  OR (p_profile_provider IS NOT NULL AND p_action NOT IN ('website.save','hours.save'))
  OR (p_action='hours.save' AND p_profile_provider IS NULL) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid plug request'; END IF;
 PERFORM appointment_system.plug_note_kids(p_kids);
 IF v_rule.scope<>'none' THEN
  PERFORM pg_advisory_xact_lock(hashtextextended('plug-lease:'||p_sid||':'||p_sub::text||':'||p_role||':'||coalesce(p_provider,''),0));
 END IF;
 SELECT * INTO v_state FROM appointment_system.plug_state WHERE singleton;
 INSERT INTO appointment_system.plug_requests(jti_digest,received_at,sub,role,provider_id,action,kind,operation_id,
  booking_id,sid,auth_time,amr)
 VALUES(p_jti_digest,v_now,p_sub,p_role,p_provider,p_action,v_rule.kind,p_operation,
  coalesce((SELECT booking_id FROM appointment_system.slot_claims WHERE id=p_claim),
   (SELECT id FROM appointment_system.bookings WHERE request_id=p_reference),
   (SELECT booking_id FROM appointment_system.payment_cases WHERE id=p_case)),
  p_sid,p_auth_time,p_amr)
 ON CONFLICT(jti_digest) DO NOTHING;
 v_record:=FOUND;
 IF v_state.shut IS DISTINCT FROM false THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,v_record,'plug_shut',NULL); END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.plug_sign_outs WHERE sid=p_sid) OR p_sst<=v_state.restored_at
  OR p_sst<=v_state.sessions_after THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,v_record,'sign_in_required',NULL); END IF;
 IF NOT v_record THEN RETURN jsonb_build_object('code','plug_refused'); END IF;
 IF p_sst>v_now+interval '5 seconds' THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'plug_refused',NULL); END IF;
 v_wait:=appointment_system.plug_limits(v_rule.kind,p_sub,p_role,v_state,v_now);
 IF v_wait IS NOT NULL THEN RETURN appointment_system.plug_wait(p_jti_digest,v_wait,v_now); END IF;
 v_document:=appointment_system.current_business();
 v_format:=CASE WHEN jsonb_typeof(v_document->'version')='number' THEN (v_document->>'version')::integer ELSE 1 END;
 IF p_role='client_staff' AND v_format=3
  AND coalesce(appointment_system.provider_document_item(p_provider)->>'status','archived')='archived' THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 IF p_role='master' AND p_grants IS NOT NULL THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'plug_refused',NULL); END IF;
 IF p_role<>'master' THEN
  v_effective:=appointment_system.plug_effective(p_grants);
  IF v_effective IS NULL THEN RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'plug_refused',NULL); END IF;
 END IF;
 IF NOT p_role=ANY(v_rule.roles)
  OR (p_role<>'master' AND cardinality(v_rule.features)>0 AND NOT v_effective&&v_rule.features)
  OR (p_role<>'master' AND p_resource IN ('agency_sheet','agency'))
  OR (p_role='client_staff' AND p_action='bookings.close_time' AND p_resource IS DISTINCT FROM p_provider) THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 -- Room map section 9.6 rule 3 (CR-M11, RD-61): a client owner's connection link only while the website has exactly one
 -- person who is not archived, only for that person's calendar, and only while it needs approving again (computed
 -- exactly as 063's plug_providers computes `reconnect_required`).
 IF p_action='connections.link' AND p_role='client_owner' AND v_format=3 THEN
  v_people:=ARRAY(SELECT p->>'id' FROM jsonb_array_elements(CASE WHEN jsonb_typeof(v_document->'providers')='array'
   THEN v_document->'providers' ELSE '[]'::jsonb END) p WHERE coalesce(p->>'status','archived')<>'archived');
  IF cardinality(v_people)<>1 OR p_resource IS DISTINCT FROM 'calendar_'||v_people[1]
   OR NOT EXISTS(SELECT 1 FROM appointment_system.google_resources r
    JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id WHERE r.resource=p_resource
    AND (g.last_error_code='google_reconnect_required' OR g.revoked_at IS NOT NULL OR g.grant_expires_at<=v_now)) THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 END IF;
 -- Each save changes only its own members (room map section 9.6 rules 2 and 5): the settings part of fees.save and
 -- website.save, the profile part of hours.save and website.save.
 IF p_action IN ('fees.save','website.save') AND p_profile_provider IS NULL THEN
  SELECT configuration_revision INTO v_revision FROM appointment_system.intake_settings WHERE singleton;
  IF p_revision IS DISTINCT FROM v_revision THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'company_state_changed',NULL); END IF;
  v_changes:=appointment_system.plug_settings_sections(v_document,
   appointment_system.plug_settings_merge(v_document,p_document,p_role='master'));
 ELSIF p_action IN ('hours.save','website.save') THEN
  SELECT jsonb_build_object('hours',hours,'contact_hours',contact_hours,'contact',contact,'answering_phone',answering_phone),
   revision INTO v_old,v_revision FROM appointment_system.provider_profiles WHERE provider_id=p_profile_provider;
  IF FOUND AND p_revision IS DISTINCT FROM v_revision THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'company_state_changed',NULL); END IF;
  v_changes:=appointment_system.plug_profile_sections(v_old,p_document);
 END IF;
 IF v_changes IS NOT NULL AND NOT appointment_system.plug_changes_allowed(v_changes,p_action,v_effective) THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 IF NOT v_rule.old_format AND v_format<>3 THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'settings_format_old',NULL); END IF;
 IF v_rule.scope='none' THEN
  RETURN jsonb_build_object('code','ok','lease_id',NULL,'scope',NULL,'format',v_format);
 END IF;

 -- The lease: used when alive; otherwise ended (if open) and made again for this room session.
 v_scope:=CASE WHEN p_role='client_staff' THEN 'provider' ELSE 'owner' END;
 v_identity:=CASE p_role WHEN 'master' THEN 'plug-team' WHEN 'client_owner' THEN 'plug-client' END;
 SELECT * INTO v_lease FROM appointment_system.plug_leases WHERE sid=p_sid AND sub=p_sub AND role=p_role
  AND provider_id IS NOT DISTINCT FROM p_provider AND ended_at IS NULL FOR UPDATE;
 v_found:=FOUND;
 IF v_found AND v_lease.session_digest<>p_session_digest THEN
  PERFORM appointment_system.plug_close_lease(v_lease.id,'ring_changed');v_found:=false;
 ELSIF v_found AND v_lease.ends_at<=v_now THEN
  PERFORM appointment_system.plug_close_lease(v_lease.id,CASE WHEN v_lease.ends_at=v_lease.sxp THEN 'session_end' ELSE 'expired' END);
  v_found:=false;
 ELSIF v_found AND v_lease.last_used_at<=v_now-interval '30 minutes' THEN
  PERFORM appointment_system.plug_close_lease(v_lease.id,'idle');v_found:=false;
 END IF;
 IF v_found THEN
  IF p_sxp<>v_lease.sxp OR p_sst<>v_lease.sst THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'plug_refused',NULL); END IF;
  v_fresh:=least(v_now+interval '600 seconds',v_lease.ends_at);
  IF v_scope='owner' THEN
   WITH used AS (UPDATE appointment_system.plug_leases SET last_used_at=v_now,fresh_until=v_fresh WHERE id=v_lease.id
    RETURNING session_digest)
   UPDATE appointment_system.control_company_sessions s SET last_used_at=v_now,fresh_until=v_fresh FROM used
   WHERE s.token_hash=used.session_digest AND s.revoked_at IS NULL;
  ELSE
   WITH used AS (UPDATE appointment_system.plug_leases SET last_used_at=v_now,fresh_until=v_fresh WHERE id=v_lease.id
    RETURNING session_digest)
   UPDATE appointment_system.provider_sessions s SET last_used_at=v_now,fresh_until=v_fresh FROM used
   WHERE s.token_digest=used.session_digest AND s.revoked_at IS NULL;
  END IF;
  GET DIAGNOSTICS v_rows=ROW_COUNT;
  IF v_rows=0 THEN
   -- Its session row was ended some other way: the lease ends with it and is made again below.
   PERFORM appointment_system.plug_close_lease(v_lease.id,'engine_refused');v_found:=false;
  END IF;
 END IF;
 IF NOT v_found THEN
  -- One `sst` per room session (CR-S1): a room session that had a lease here keeps its start.
  IF EXISTS(SELECT 1 FROM appointment_system.plug_leases WHERE sid=p_sid AND sst<>p_sst) THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'plug_refused',NULL); END IF;
  v_ends:=least(p_sxp,p_sst+interval '8 hours');
  IF v_ends<=v_now THEN RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'sign_in_required',NULL); END IF;
  v_fresh:=least(v_now+interval '600 seconds',v_ends);
  SELECT restore_generation INTO v_generation FROM appointment_system.control_product_state WHERE singleton;
  INSERT INTO appointment_system.plug_leases(sid,sub,role,provider_id,scope,identity,session_digest,sst,sxp,
   created_at,ends_at,last_used_at,fresh_until)
  VALUES(p_sid,p_sub,p_role,p_provider,v_scope,v_identity,p_session_digest,p_sst,p_sxp,v_now,v_ends,v_now,v_fresh)
  RETURNING * INTO v_lease;
  IF v_scope='owner' THEN
   INSERT INTO appointment_system.control_company_sessions(token_hash,subject,csrf_hash,restore_generation,created_at,
    expires_at,fresh_until,credential_revision,last_used_at,device_label,source_digest)
   VALUES(p_session_digest,v_identity,p_csrf_hash,v_generation,p_sst,v_ends,v_fresh,1,v_now,'plug',
    encode(sha256(convert_to('plug-lease:'||v_lease.id::text,'UTF8')),'hex'))
   ON CONFLICT(token_hash) DO UPDATE SET subject=excluded.subject,csrf_hash=excluded.csrf_hash,
    restore_generation=excluded.restore_generation,created_at=excluded.created_at,expires_at=excluded.expires_at,
    fresh_until=excluded.fresh_until,credential_revision=1,last_used_at=excluded.last_used_at,revoked_at=NULL,
    ended_reason=NULL,device_label=excluded.device_label,source_digest=excluded.source_digest;
  ELSE
   INSERT INTO appointment_system.provider_sessions(token_digest,provider_id,csrf_hash,method,code_only,must_set_password,
    restore_generation,credential_revision,created_at,expires_at,fresh_until,last_used_at,device_label,source_digest)
   VALUES(p_session_digest,p_provider,p_csrf_hash,'plug',true,false,v_generation,1,p_sst,v_ends,v_fresh,v_now,'plug',
    encode(sha256(convert_to('plug-lease:'||v_lease.id::text,'UTF8')),'hex'))
   ON CONFLICT(token_digest) DO UPDATE SET provider_id=excluded.provider_id,csrf_hash=excluded.csrf_hash,method='plug',
    code_only=true,must_set_password=false,restore_generation=excluded.restore_generation,credential_revision=1,
    created_at=excluded.created_at,expires_at=excluded.expires_at,fresh_until=excluded.fresh_until,
    last_used_at=excluded.last_used_at,revoked_at=NULL,revoked_reason=NULL,device_label=excluded.device_label,
    source_digest=excluded.source_digest;
  END IF;
 END IF;
 UPDATE appointment_system.plug_requests SET lease_id=v_lease.id WHERE jti_digest=p_jti_digest;
 RETURN jsonb_build_object('code','ok','lease_id',v_lease.id,'scope',v_scope,'format',v_format);
END $function$;

-- 4f. The action's outcome, added to the request's record (section 4 step 9).
CREATE FUNCTION appointment_system.plug_record(p_jti_digest text,p_outcome text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_jti_digest IS NULL OR p_jti_digest!~'^[a-f0-9]{64}$' OR p_outcome IS NULL OR p_outcome!~'^[a-z][a-z0-9_]{1,63}$' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid plug request'; END IF;
 UPDATE appointment_system.plug_requests SET outcome=p_outcome,finished_at=clock_timestamp()
 WHERE jti_digest=p_jti_digest AND finished_at IS NULL;
END $function$;

-- 4g. One lease ends after the engine refused its session (section 19 `lease_ended`), or for another listed reason.
CREATE FUNCTION appointment_system.plug_end_lease(p_lease uuid,p_reason text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_lease IS NULL OR p_reason IS NULL OR p_reason NOT IN ('engine_refused','ring_changed','idle','expired','session_end') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid lease end'; END IF;
 PERFORM appointment_system.plug_close_lease(p_lease,p_reason);
END $function$;

-- =====================================================================================================
-- 5. Signing out and shutting (contract section 9.6, section 23 `shut` and `reopen`).
-- =====================================================================================================

-- 5a. `plug.sign_out`: accepted for any valid token of that room session (RD-48: the signed request is the evidence);
-- never opens a lease; always writes the sign-out mark and ends every lease of that room session; answers
-- {code:'signed_out'} also when nothing was open. Signing out is final for that `sid` (its digest). The website's
-- room-key thumbprints are noted first (061's plug_note_kids). The room also signs a key's sessions out at every
-- website when the master turns the key off, gives it a new password or ends its sessions (contract section 9.5).
CREATE FUNCTION appointment_system.plug_sign_out(p_jti_digest text,p_sub uuid,p_role text,p_provider text,p_sid text,
 p_auth_time timestamptz,p_amr text[],p_kids text[]) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_now timestamptz:=clock_timestamp();v_record boolean;v_state appointment_system.plug_state%ROWTYPE;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_jti_digest IS NULL OR p_jti_digest!~'^[a-f0-9]{64}$' OR p_sub IS NULL OR p_role IS NULL
  OR p_role NOT IN ('master','client_owner','client_staff') OR (p_role='client_staff') IS DISTINCT FROM (p_provider IS NOT NULL)
  OR coalesce(p_provider,'a')!~'^[a-z0-9][a-z0-9-]{0,79}$' OR p_sid IS NULL OR p_sid!~'^[a-f0-9]{64}$'
  OR (p_amr IS NOT NULL AND cardinality(p_amr)>5) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid plug request'; END IF;
 PERFORM appointment_system.plug_note_kids(p_kids);
 PERFORM pg_advisory_xact_lock(hashtextextended('plug-lease:'||p_sid||':'||p_sub::text||':'||p_role||':'||coalesce(p_provider,''),0));
 SELECT * INTO v_state FROM appointment_system.plug_state WHERE singleton;
 INSERT INTO appointment_system.plug_requests(jti_digest,received_at,sub,role,provider_id,action,kind,sid,auth_time,amr)
 VALUES(p_jti_digest,v_now,p_sub,p_role,p_provider,'plug.sign_out','write',p_sid,p_auth_time,p_amr)
 ON CONFLICT(jti_digest) DO NOTHING;
 v_record:=FOUND;
 IF v_state.shut IS DISTINCT FROM false THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,v_record,'plug_shut',NULL); END IF;
 IF NOT v_record THEN RETURN jsonb_build_object('code','plug_refused'); END IF;
 INSERT INTO appointment_system.plug_sign_outs(sid,signed_out_at) VALUES(p_sid,v_now) ON CONFLICT(sid) DO NOTHING;
 PERFORM appointment_system.plug_end_leases('signed_out',p_sid);
 RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'signed_out',NULL);
END $function$;

-- 5b. Shut the plug (the operator tool): every later request answers `plug_shut` and every lease ends, until the
-- operator reopens it. The shut also leaves 061's marks (security review H2, plug_shut_marks): no room session that
-- began at or before this instant opens a lease again, and a rotation of the room's signing keys falls due, without
-- which the plug cannot be reopened.
CREATE FUNCTION appointment_system.plug_shut_now(p_by text,p_reason text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_now timestamptz:=clock_timestamp();
BEGIN
 UPDATE appointment_system.plug_state SET shut=true,shut_at=v_now,shut_by=p_by,shut_reason=p_reason,changed_at=v_now
 WHERE singleton;
 PERFORM appointment_system.plug_shut_marks();
 RETURN appointment_system.plug_end_leases('shut',NULL);
END $function$;

-- 5c. The operator tool's `shut` (without the room, for a broken-into room) and `reopen` (maintenance login only).
-- Reopening keeps the last shut's record, the restore time and the session cutoff: room sessions that began before
-- either stay refused. While the rotation of the room's signing keys a shut made due is not recorded (061's
-- plug_rotation_done), reopening answers {code:'rotation_required'} and changes nothing.
CREATE FUNCTION appointment_system.plug_operator_shut(p_reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_ended integer;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_reason IS NULL OR length(btrim(p_reason)) NOT BETWEEN 1 AND 500 OR p_reason~'[[:cntrl:]]' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid plug request'; END IF;
 v_ended:=appointment_system.plug_shut_now('operator',p_reason);
 RETURN jsonb_build_object('code','shut','leases_ended',v_ended);
END $function$;

CREATE FUNCTION appointment_system.plug_reopen(p_reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE v_was boolean;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_reason IS NULL OR length(btrim(p_reason)) NOT BETWEEN 1 AND 500 OR p_reason~'[[:cntrl:]]' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid plug request'; END IF;
 SELECT shut INTO v_was FROM appointment_system.plug_state WHERE singleton FOR UPDATE;
 IF NOT appointment_system.plug_rotation_done() THEN RETURN jsonb_build_object('code','rotation_required'); END IF;
 UPDATE appointment_system.plug_state SET shut=false,changed_at=clock_timestamp() WHERE singleton;
 RETURN jsonb_build_object('code','reopened','was_shut',coalesce(v_was,false));
END $function$;

-- =====================================================================================================
-- 6. How the engine accepts a lease (contract section 9.4). Each re-made from its running definition on a target
-- migrated 001-061 (`pg_get_functiondef`), with only the named change; both keep their grants.
-- =====================================================================================================

-- 6a. control_authorize (running text: 001:1250, last re-made before 059): the password credential join is gone; the
-- session is accepted only while the plug is not shut and its lease (owner scope, of this identity) is alive. Every
-- other condition stays: identity enabled, restore generation, capability, CSRF, freshness and idle read from the
-- session row, which carries the lease's times.
CREATE OR REPLACE FUNCTION appointment_system.control_authorize(p_token text, p_capability text, p_csrf text DEFAULT NULL::text, p_fresh boolean DEFAULT false)
 RETURNS text
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE principal text;
BEGIN
 SELECT s.subject INTO principal FROM appointment_system.control_company_sessions s
 JOIN appointment_system.control_company_identities i ON i.subject=s.subject AND i.enabled
 JOIN appointment_system.plug_leases l ON l.session_digest=s.token_hash AND l.scope='owner' AND l.identity=s.subject
  AND l.ended_at IS NULL AND l.ends_at>clock_timestamp() AND l.last_used_at>clock_timestamp()-interval '30 minutes'
 JOIN appointment_system.plug_state g ON g.singleton AND NOT g.shut
 JOIN appointment_system.control_product_state p ON p.singleton AND p.restore_generation=s.restore_generation
 WHERE s.token_hash=p_token AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp()
  AND s.last_used_at>clock_timestamp()-interval '30 minutes'
  AND p_capability=ANY(i.capabilities) AND (p_csrf IS NULL OR p_csrf=s.csrf_hash)
  AND (NOT p_fresh OR s.fresh_until>clock_timestamp()) FOR SHARE OF s,i;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company session rejected'; END IF;
 RETURN principal;
END $function$;

-- 6b. provider_session_check (running text: 058): the provider-account join is gone; the session is accepted only
-- while the plug is not shut, its lease (provider scope, of this provider) is alive, and its provider is in the saved
-- settings and not archived. Every other condition stays.
CREATE OR REPLACE FUNCTION appointment_system.provider_session_check(p_session text, p_touch boolean)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE v_row appointment_system.provider_sessions%ROWTYPE; v_instant timestamptz:=clock_timestamp();
BEGIN
 IF p_session IS NULL OR p_session !~ '^[a-f0-9]{64}$' OR appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN
  RETURN NULL; END IF;
 IF coalesce(p_touch,false) THEN
  UPDATE appointment_system.provider_sessions s SET last_used_at=v_instant
  FROM appointment_system.plug_leases l,appointment_system.plug_state g,appointment_system.control_product_state p
  WHERE s.token_digest=p_session AND s.revoked_at IS NULL AND s.expires_at>v_instant AND s.last_used_at>v_instant-interval '60 minutes'
   AND NOT s.must_set_password AND l.session_digest=s.token_digest AND l.scope='provider' AND l.provider_id=s.provider_id
   AND l.ended_at IS NULL AND l.ends_at>v_instant AND l.last_used_at>v_instant-interval '30 minutes'
   AND g.singleton AND NOT g.shut
   AND p.singleton AND p.restore_generation=s.restore_generation
   AND coalesce(appointment_system.provider_document_item(s.provider_id)->>'status','archived')<>'archived'
  RETURNING s.* INTO v_row;
 ELSE
  SELECT s.* INTO v_row FROM appointment_system.provider_sessions s
  JOIN appointment_system.plug_leases l ON l.session_digest=s.token_digest AND l.scope='provider' AND l.provider_id=s.provider_id
   AND l.ended_at IS NULL AND l.ends_at>v_instant AND l.last_used_at>v_instant-interval '30 minutes'
  JOIN appointment_system.plug_state g ON g.singleton AND NOT g.shut
  JOIN appointment_system.control_product_state p ON p.singleton AND p.restore_generation=s.restore_generation
  WHERE s.token_digest=p_session AND s.revoked_at IS NULL AND s.expires_at>v_instant AND s.last_used_at>v_instant-interval '60 minutes'
   AND NOT s.must_set_password AND coalesce(appointment_system.provider_document_item(s.provider_id)->>'status','archived')<>'archived';
 END IF;
 IF v_row.token_digest IS NULL THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('provider_id',v_row.provider_id,'method',v_row.method,'code_only',v_row.code_only,
  'fresh',v_row.fresh_until>v_instant,'expires_at',v_row.expires_at);
END $function$;

-- =====================================================================================================
-- 9. Grants: every function of this file is closed to PUBLIC (re-made ones keep their grants); the company login
-- calls the plug's own entry points; the maintenance login reopens the plug and makes the identities; every other
-- function is an owner-only helper.
-- =====================================================================================================
DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('plug_lease_links_end','plug_close_lease','plug_lease_alive','plug_end_leases','plug_provision_identities',
  'plug_end_lease','plug_effective','plug_settings_sections','plug_profile_sections','plug_section_members',
  'plug_changes_allowed','plug_open','plug_record','plug_sign_out','plug_reopen','plug_operator_shut',
  'plug_open_refusal','plug_limit_wait','plug_section_ids','plug_shut_now','plug_limits','plug_wait') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
GRANT EXECUTE ON FUNCTION appointment_system.plug_provision_identities() TO appointment_system_maintenance_access;
GRANT EXECUTE ON FUNCTION appointment_system.plug_open(text,uuid,text,text,text[],text,timestamptz,timestamptz,
 timestamptz,text[],text,uuid,uuid,uuid,uuid,text,text,text,jsonb,text,text[],bigint),
 appointment_system.plug_record(text,text),
 appointment_system.plug_sign_out(text,uuid,text,text,text,timestamptz,text[],text[]),
 appointment_system.plug_end_lease(uuid,text) TO appointment_system_company_access;
GRANT EXECUTE ON FUNCTION appointment_system.plug_reopen(text),appointment_system.plug_operator_shut(text)
 TO appointment_system_maintenance_access;

-- The identities of an installation that already exists (a new one gets them from `tools/setup.py enroll-company`).
DO $block$ BEGIN
 IF EXISTS(SELECT 1 FROM appointment_system.installation WHERE singleton) THEN
  PERFORM appointment_system.plug_provision_identities();
 END IF;
END $block$;
RESET ROLE;
