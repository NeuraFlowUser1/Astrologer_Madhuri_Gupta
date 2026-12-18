-- The public read and the promise (specification 04, S13-S20). Format 3 and its saving are 041.
-- Earlier migrations and saved records stay unchanged; functions of 001-040 change here only by
-- CREATE OR REPLACE, each keeping its signature, owner, grants and lock order.

-- The read's only capability (S19). A login is declared as database_targets.public_read and
-- registered by provision_login like every other purpose; this group role holds the one grant.
DO $role$ DECLARE existing record; BEGIN
 SELECT * INTO existing FROM pg_roles WHERE rolname='appointment_system_public_read_access';
 IF NOT FOUND THEN
  CREATE ROLE appointment_system_public_read_access NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
 ELSIF existing.rolcanlogin OR existing.rolsuper OR existing.rolcreatedb OR existing.rolcreaterole OR existing.rolreplication OR existing.rolbypassrls THEN
  RAISE EXCEPTION 'canonical non-login role is privileged';
 END IF;
END $role$;

SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

GRANT USAGE ON SCHEMA appointment_system TO appointment_system_public_read_access;
ALTER TABLE appointment_system.caller_logins DROP CONSTRAINT caller_logins_purpose_check;
ALTER TABLE appointment_system.caller_logins ADD CONSTRAINT caller_logins_purpose_check
 CHECK(purpose IN ('web','staff','worker','company','backup','maintenance','journal','public_read'));

-- S16: the lock and change detector. `revision` is the read's own revision as of the newest
-- committed facts, NULL while there is no read (not installed, or a saved document before format 3).
CREATE TABLE appointment_system.public_read_state(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 revision text CHECK(revision ~ '^[a-f0-9]{64}$'),
 changed_at timestamptz NOT NULL DEFAULT clock_timestamp());
REVOKE ALL ON TABLE appointment_system.public_read_state FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.public_read_state TO appointment_system_backup_access;

-- Her payment route, from the site's and her own switch only; here online or null. Latest copy:
-- 051 (session 3.2), where every other case is 'direct'. Whether either route can be taken is her
-- readiness (public_read_provider_ready, latest copy 050); she is never moved to direct (E6).
CREATE FUNCTION appointment_system.public_read_payment(p_spec jsonb,p_provider jsonb) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_spec#>'{site,online_payment}'='true'::jsonb AND p_provider#>'{payment,online}'='true'::jsonb THEN 'online' END
$$;

-- D-65: while she is paid directly (online off for her or the site) her rule reads "talk";
-- the saved rule stays in the document for when she is paid online again.
CREATE FUNCTION appointment_system.public_read_cancellation(p_spec jsonb,p_provider jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN appointment_system.public_read_payment(p_spec,p_provider)='online' THEN p_provider->'cancellation'
  ELSE '{"rule":"talk","hours":null}'::jsonb END
$$;

-- S13, her readiness (P2, chunk 04 part B, D10): can her booking be kept? Today one question: can
-- her Meet be made? True when the meeting is not a Google Meet; otherwise only while her calendar
-- resource `calendar_<id>` holds a current grant that is not revoked and whose last outcome is none
-- or a passing network failure (`google_request_failed`). It reads no clock: an expired grant counts
-- until the maintenance lane marks it (047). Latest copy: 050 (session 3.2 adds her route, E6).
-- Nothing about calendars, owners or grants enters the read (S14); only her `booking` follows it.
CREATE FUNCTION appointment_system.public_read_provider_ready(p_spec jsonb,p_provider text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT p_spec->>'meeting' IS DISTINCT FROM 'google_meet' OR EXISTS(SELECT 1 FROM appointment_system.google_resources r
  JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
  WHERE r.resource='calendar_'||p_provider AND g.revoked_at IS NULL
   AND (g.last_error_code IS NULL OR g.last_error_code='google_request_failed'))
$$;

-- S13's effective booking: the big switch, her switch, an enabled service, a ready payment route,
-- her conversation hours, which the first format 3 document may leave empty (S7), and her
-- readiness (her Meet can be made). Fails closed. STABLE because her readiness reads her grant.
CREATE FUNCTION appointment_system.public_read_bookable(p_spec jsonb,p_switch boolean,p_provider jsonb,p_hours jsonb) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(p_switch AND p_provider->>'status'='active' AND p_provider->'shown'='true'::jsonb
  AND p_provider->'booking'='true'::jsonb AND appointment_system.has_enabled_service(p_spec,p_provider->>'id')
  AND appointment_system.public_read_payment(p_spec,p_provider) IS NOT NULL
  AND jsonb_typeof(p_hours)='array' AND jsonb_array_length(p_hours)>0
  AND appointment_system.public_read_provider_ready(p_spec,p_provider->>'id'),false)
$$;

-- S18: what booking this service promises, with the effective payment and rule; NULL while her
-- booking is off or the service is not hers and enabled.
CREATE FUNCTION appointment_system.public_read_promise(p_spec jsonb,p_switch boolean,p_provider jsonb,p_hours jsonb,p_service jsonb) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN appointment_system.public_read_bookable(p_spec,p_switch,p_provider,p_hours)
   AND p_service->'provider_id'=p_provider->'id' AND p_service->'enabled'='true'::jsonb THEN
  jsonb_build_object('provider_id',p_provider->'id','service_id',p_service->'id',
   'payment',appointment_system.public_read_payment(p_spec,p_provider),
   'amount_paise',p_service#>'{pricing,amount_paise}','maximum_questions',p_service#>'{pricing,maximum_questions}',
   'pricing_kind',p_service#>'{pricing,kind}','duration_minutes',p_service->'duration_minutes',
   'cancellation',appointment_system.public_read_cancellation(p_spec,p_provider)) END
$$;

-- S13: a visitor-facing kind lists a channel only while its switch and grid cell are on and its
-- connector is implemented and ready. Email is the only one until P4 adds WhatsApp and SMS.
CREATE FUNCTION appointment_system.public_read_channels(p_spec jsonb,p_kind text,p_email boolean) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_email AND p_spec#>'{messages,channels,email}'='true'::jsonb
   AND p_spec#>ARRAY['messages','grid',p_kind,'email']='true'::jsonb THEN '["email"]'::jsonb ELSE '[]'::jsonb END
$$;

-- Email is ready when the delivery allowance (reserve_delivery_budget, 015) would let a visitor
-- message through with nothing sent yet: a mail connection, and a share left on both the daily and
-- the rolling allowance after the part kept back for security codes. Same arithmetic as there:
-- total = least(owner budget, connection allowance), codes = least(code budget, total), visitor
-- messages get total - codes. Today's usage stays out, so the read never depends on the clock (S13).
CREATE FUNCTION appointment_system.public_read_email_ready(p_spec jsonb) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT EXISTS(SELECT 1 FROM appointment_system.mail_connection c
  CROSS JOIN LATERAL (SELECT least((p_spec#>>'{email_budget,daily}')::integer,c.daily_allowance) AS daily,
   least((p_spec#>>'{email_budget,rolling}')::integer,c.rolling_allowance) AS rolling) total
  WHERE c.singleton AND total.daily-least((p_spec#>>'{email_budget,verification_daily}')::integer,total.daily)>0
   AND total.rolling-least((p_spec#>>'{email_budget,verification_rolling}')::integer,total.rolling)>0)
$$;

-- S3 `birth_details`: what a service asks the visitor to prepare, in document order, without the
-- three birth fields while the site does not ask for them. The read shows it and checkout (043)
-- requires exactly it, so both follow this one rule.
CREATE FUNCTION appointment_system.public_read_preparation(p_spec jsonb,p_service jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_spec#>'{site,birth_details}'='true'::jsonb THEN p_service->'required_preparation'
  ELSE coalesce((SELECT jsonb_agg(field ORDER BY k) FROM jsonb_array_elements(p_service->'required_preparation') WITH ORDINALITY c(field,k)
   WHERE field#>>'{}' NOT IN ('birth_date','birth_time','birth_place')),'[]'::jsonb) END
$$;

-- One listed provider (S13), from her saved entry and her own row. While her booking is off for any
-- reason, `payment` is null (her contact route shows) and her rule reads "talk": the website follows
-- one rule. Only shown contact lines carry a value; her second phone number (`phone_2`) only while
-- her phone line is shown, under its one switch. `timing` is her effective notice and window
-- (provider_timing, 041: her own where set, else the website's; the window as she set it, N days).
-- `hours` are her consultation windows as visitors read them (session 3.1): weekday (0 = Monday),
-- start and the time she stops, sorted by weekday then start. Her gap (buffers), the grace minutes,
-- extra starts, payment details and self-service switches never appear (S14).
CREATE FUNCTION appointment_system.public_read_provider(p_spec jsonb,p_switch boolean,p_provider jsonb,p_profile jsonb,p_offers jsonb) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('id',p_provider->'id','names',p_provider->'names',
  'booking',route.bookable,
  'timing',jsonb_build_object('notice_minutes',route.timing->'notice_minutes','horizon_days',route.timing->'horizon_days'),
  'hours',coalesce((SELECT jsonb_agg(jsonb_build_object('weekday',w->'weekday','start',w->'start','end',w->'end')
    ORDER BY w->'weekday',w->>'start',w->>'end') FROM jsonb_array_elements(p_profile->'hours') w),'[]'::jsonb),
  'payment',route.payment,'direct_note',CASE WHEN route.payment='direct' THEN p_provider#>'{payment,direct_note}' END,
  'cancellation',CASE WHEN route.bookable THEN appointment_system.public_read_cancellation(p_spec,p_provider)
   ELSE '{"rule":"talk","hours":null}'::jsonb END,
  'services',coalesce((SELECT jsonb_agg(jsonb_build_object('id',service->'id','names',service->'names',
     'duration_minutes',service->'duration_minutes','pricing',service->'pricing',
     'preparation',appointment_system.public_read_preparation(p_spec,service),
     'promise',CASE WHEN promise IS NOT NULL THEN appointment_system.settings_digest(promise) END) ORDER BY m)
    FROM jsonb_array_elements(p_spec->'services') WITH ORDINALITY b(service,m)
    CROSS JOIN LATERAL (SELECT appointment_system.public_read_promise(p_spec,p_switch,p_provider,p_profile->'hours',service) AS promise) terms
    WHERE service->'provider_id'=p_provider->'id' AND service->'enabled'='true'::jsonb),'[]'::jsonb),
  'contact',jsonb_build_object(
   'whatsapp',CASE WHEN p_profile#>'{contact,whatsapp,shown}'='true'::jsonb THEN p_profile#>'{contact,whatsapp,value}' END,
   'phone',CASE WHEN p_profile#>'{contact,phone,shown}'='true'::jsonb THEN p_profile#>'{contact,phone,value}' END,
   'phone_2',CASE WHEN p_profile#>'{contact,phone,shown}'='true'::jsonb AND jsonb_typeof(p_profile#>'{contact,phone,value}')='string'
    THEN p_profile#>'{contact,phone,second}' END,
   'email',CASE WHEN p_profile#>'{contact,email,shown}'='true'::jsonb THEN p_profile#>'{contact,email,value}' END,
   'map',CASE WHEN p_profile#>'{contact,map,shown}'='true'::jsonb THEN jsonb_build_object('kind',p_profile#>'{contact,map,kind}',
    'label',p_profile#>'{contact,map,label}','url',p_profile#>'{contact,map,url}') END),
  'contact_hours',coalesce(p_profile->'contact_hours','[]'::jsonb),
  'answering_phone',coalesce(p_profile->'answering_phone','false'::jsonb),
  'offers',p_offers)
 FROM (SELECT bookable,CASE WHEN bookable THEN appointment_system.public_read_payment(p_spec,p_provider) END AS payment,
   appointment_system.provider_timing(p_spec,p_provider->>'id') AS timing
  FROM (SELECT appointment_system.public_read_bookable(p_spec,p_switch,p_provider,p_profile->'hours') AS bookable) effective) route
$$;

-- S8, the one rule for "this teacher is listed for this course" (P2, chunk 03 part B, D14): the site
-- lists courses, the course is on, her teacher entry is on, and she is active and shown. The read's
-- offers follow it, and course interest admission (045) judges by the very same function.
CREATE FUNCTION appointment_system.public_read_teacher_listed(p_spec jsonb,p_offer jsonb,p_teacher jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(p_spec#>'{site,offers}'='true'::jsonb AND p_offer->'enabled'='true'::jsonb AND p_teacher->'enabled'='true'::jsonb
  AND EXISTS(SELECT 1 FROM jsonb_array_elements(p_spec->'providers') item
   WHERE item->'id'=p_teacher->'provider_id' AND item->>'status'='active' AND item->'shown'='true'::jsonb),false)
$$;

-- The whole answer without its revision (S13). Lists keep document order. Only active and shown
-- providers; offers only while the site lists them, switched on, with an enabled teacher who is
-- listed; hidden teachers left out (S8, S14). Free times never enter it. `location` is the saved
-- place, null unless the meeting is in person (S1). STABLE: each provider's readiness reads her grant.
CREATE FUNCTION appointment_system.public_read_body(p_spec jsonb,p_switch boolean,p_profiles jsonb,p_email boolean) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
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
   'channels',jsonb_build_object('booking_confirmation',appointment_system.public_read_channels(p_spec,'booking_confirmation',p_email),
    'booking_changed',appointment_system.public_read_channels(p_spec,'booking_changed',p_email),
    'enquiry_received',appointment_system.public_read_channels(p_spec,'enquiry_received',p_email))),
  'providers',coalesce((SELECT jsonb_agg(appointment_system.public_read_provider(p_spec,p_switch,listed.provider,listed.profile,
    (SELECT coalesce(jsonb_agg(offered.offer->'id' ORDER BY offered.n),'[]'::jsonb) FROM offered
     WHERE offered.teachers @> jsonb_build_array(listed.provider->'id'))) ORDER BY listed.n) FROM listed),'[]'::jsonb),
  'offers',coalesce((SELECT jsonb_agg(jsonb_build_object('id',offer->'id','names',offer->'names','teachers',teachers) ORDER BY n)
    FROM offered WHERE teachers<>'[]'::jsonb),'[]'::jsonb))
$$;

-- From saved facts only (S14): it takes no argument, so nothing a request sends can enter it.
-- NULL when there is no read: not installed, or the saved document is not format 3.
CREATE FUNCTION appointment_system.public_read_document() RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p.specification->'version'='3'::jsonb THEN appointment_system.public_read_body(p.specification,c.enabled,
   (SELECT coalesce(jsonb_object_agg(r.provider_id,jsonb_build_object('hours',r.hours,'contact_hours',r.contact_hours,
     'contact',r.contact,'answering_phone',r.answering_phone)),'{}'::jsonb) FROM appointment_system.provider_profiles r),
   appointment_system.public_read_email_ready(p.specification)) END
 FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version
 CROSS JOIN appointment_system.control_product_state c WHERE s.singleton AND c.singleton
$$;

-- S19: the body and the revision of that very body, from one snapshot, for the public read login
-- only. A saved document that is not format 3 fails closed; the entry answers 503. Its only lock is
-- the caller check's shared maintenance barrier (83124/5): writers never make it wait, maintenance
-- does. Not fenced during recovery or handover on purpose (contained-setup.md, "Public read login").
-- VOLATILE on purpose: the body is built with a fresh snapshot taken after that wait, so a read that
-- queued behind maintenance (the restore barrier closes booking) answers what maintenance left, not
-- the facts from before it. The revision is hashed from the same variable, so both still agree.
CREATE FUNCTION appointment_system.public_read() RETURNS jsonb
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE body jsonb;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['public_read']);
 body:=appointment_system.public_read_document();
 IF body IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 RETURN jsonb_build_object('body',body,'revision',appointment_system.settings_digest(body));
END $$;

-- S18 for one service, as checkout will recompute it in P2 under intake_settings FOR SHARE.
-- The read's `promise` is settings_digest() of exactly this object.
CREATE FUNCTION appointment_system.booking_promise(p_provider text,p_service text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT appointment_system.public_read_promise(p.specification,c.enabled,provider.item,r.hours,service.item)
 FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version
 CROSS JOIN appointment_system.control_product_state c
 JOIN LATERAL (SELECT entry.item FROM jsonb_array_elements(CASE WHEN p.specification->'version'='3'::jsonb THEN p.specification->'providers'
  ELSE '[]'::jsonb END) entry(item) WHERE entry.item->>'id'=p_provider) provider ON true
 JOIN LATERAL (SELECT entry.item FROM jsonb_array_elements(p.specification->'services') entry(item) WHERE entry.item->>'id'=p_service) service ON true
 LEFT JOIN appointment_system.provider_profiles r ON r.provider_id=p_provider
 WHERE s.singleton AND c.singleton
$$;

-- S16: the last step of every transaction that writes what the read is built from. Locked last
-- (after intake_settings and her row), so writers queue here and the statement after the lock
-- reads with a fresh snapshot: the stored revision always belongs to the newest committed facts.
-- A change is also left in this transaction's setting `appointment_system.public_read_revision`
-- for the request's after-commit clear call (wired with the website at F4).
CREATE FUNCTION appointment_system.refresh_public_read() RETURNS boolean
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE body jsonb; next text;
BEGIN
 PERFORM 1 FROM appointment_system.public_read_state WHERE singleton FOR UPDATE;
 -- Without its row there is neither the queue nor a place for the revision: refuse the write.
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='public read state missing'; END IF;
 body:=appointment_system.public_read_document();
 next:=CASE WHEN body IS NOT NULL THEN appointment_system.settings_digest(body) END;
 UPDATE appointment_system.public_read_state SET revision=next,changed_at=clock_timestamp()
 WHERE singleton AND revision IS DISTINCT FROM next;
 IF NOT FOUND THEN RETURN false; END IF;
 PERFORM set_config('appointment_system.public_read_revision',coalesce(next,''),true);
 RETURN true;
END $$;

INSERT INTO appointment_system.public_read_state(singleton) VALUES(true);
SELECT appointment_system.refresh_public_read();

-- S16, by name: the control command (OFF takes effect here), the publication acknowledgement (ON),
-- the restore barrier and its publication. Each refreshes last, after its own locks.
CREATE OR REPLACE FUNCTION appointment_system.control_command(p_token text, p_csrf text, p_operation uuid, p_generation uuid, p_revision bigint, p_enabled boolean, p_reason text, p_hash text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE result jsonb;
BEGIN PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 result:=appointment_system.entry_control_command(p_token, p_csrf, p_operation, p_generation, p_revision, p_enabled, p_reason, p_hash);
 PERFORM appointment_system.refresh_public_read();
 RETURN result;
END $function$;

CREATE OR REPLACE FUNCTION appointment_system.control_finish_publication(p_operation uuid, p_lease uuid, p_ack jsonb, p_error text DEFAULT NULL::text)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE result boolean;
BEGIN PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker','company']);
 result:=appointment_system.entry_control_finish_publication(p_operation, p_lease, p_ack, p_error);
 PERFORM appointment_system.refresh_public_read();
 RETURN result;
END $function$;

CREATE OR REPLACE FUNCTION appointment_system.restore_finish_publication(p_operation uuid, p_lease uuid, p_ack jsonb, p_error text DEFAULT NULL::text)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE result boolean;
BEGIN PERFORM appointment_system.restore_publication_allowed(p_operation);
 result:=appointment_system.entry_control_finish_publication(p_operation,p_lease,p_ack,p_error);
 PERFORM appointment_system.refresh_public_read();
 RETURN result;
END $function$;

CREATE OR REPLACE FUNCTION appointment_system.control_restore_barrier(p_operation uuid, p_external jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE previous appointment_system.control_restore_operations%ROWTYPE;current appointment_system.control_product_state%ROWTYPE;
 external_sequence bigint;result jsonb;archived jsonb;instant timestamptz:=clock_timestamp();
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

-- Owner set-up. The calendar map is not in the read (her readiness comes from her grant, whose
-- writers refresh in 047), but the rule covers every writer of what it reads.
CREATE OR REPLACE FUNCTION appointment_system.configure_resource_calendars(p_expected text, p_calendars jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE saved appointment_system.installation%ROWTYPE; product appointment_system.control_product_state%ROWTYPE;
 next_spec jsonb; old_calendars jsonb; digest text;
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required';END IF;
 IF p_expected IS NULL OR p_expected !~ '^[a-f0-9]{64}$' THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='expected installation digest required';END IF;
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO saved FROM appointment_system.installation WHERE singleton FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='installation is missing';END IF;
 SELECT * INTO product FROM appointment_system.control_product_state WHERE singleton FOR UPDATE;
 IF NOT FOUND OR product.enabled OR product.requested_enabled THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='booking must be closed';END IF;
 IF appointment_system.settings_digest(saved.specification) IS DISTINCT FROM p_expected THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='installation changed';END IF;
 next_spec:=saved.specification||jsonb_build_object('resource_calendars',p_calendars);
 old_calendars:=coalesce(saved.specification->'resource_calendars','{}'::jsonb);
 IF NOT appointment_system.resource_calendar_map_valid(next_spec,appointment_system.current_business())
  OR EXISTS(SELECT 1 FROM jsonb_each(old_calendars) old WHERE old.value IS DISTINCT FROM p_calendars->old.key) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='calendar mappings must match existing resources and preserve saved owners';END IF;
 UPDATE appointment_system.installation SET specification=next_spec WHERE singleton;
 -- Seed the existing durable lane for confirmed records when a map is first added.
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
 SELECT gen_random_uuid(),b.id,'booking_calendar','calendar',b.revision,appointment_system.booking_snapshot(b.id)
 FROM appointment_system.bookings b WHERE b.state='confirmed' AND b.service_snapshot->>'meeting'='in_person'
  AND p_calendars ? b.resource_id
 ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
 digest:=appointment_system.settings_digest(next_spec);
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('installation_id',saved.installation_id,'profile_digest',digest,'resource_calendars',p_calendars);
END $function$;

-- Email readiness (S13 channels) is a readiness row of today: its writer refreshes too.
CREATE OR REPLACE FUNCTION appointment_system.configure_mail_connection(p_spec jsonb, p_daily integer, p_rolling integer)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE keys text[];key text;identity jsonb;
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN RAISE EXCEPTION 'Owner setup required'; END IF;
 IF NOT appointment_system.exact_keys(p_spec,ARRAY['account_id','active_key_id','retained_keys','legacy_identities'])
  OR p_spec->>'account_id' !~ '^[A-Za-z0-9_-]{1,80}$' OR p_spec->>'active_key_id' !~ '^[A-Za-z0-9_-]{1,80}$'
  OR jsonb_typeof(p_spec->'retained_keys') IS DISTINCT FROM 'array'
  OR jsonb_array_length(p_spec->'retained_keys') NOT BETWEEN 1 AND 8
  OR jsonb_typeof(p_spec->'legacy_identities') IS DISTINCT FROM 'array'
  OR jsonb_array_length(p_spec->'legacy_identities')>2
  OR p_daily IS NULL OR p_daily NOT BETWEEN 0 AND 100 OR p_rolling IS NULL OR p_rolling NOT BETWEEN 0 AND 3000
 THEN RAISE EXCEPTION 'Invalid mail configuration'; END IF;
 SELECT array_agg(value#>>'{}') INTO keys FROM jsonb_array_elements(p_spec->'retained_keys');
 IF EXISTS(SELECT 1 FROM jsonb_array_elements(p_spec->'retained_keys') a WHERE jsonb_typeof(a)<>'string' OR a#>>'{}' !~ '^[A-Za-z0-9_-]{1,80}$')
  OR cardinality(keys)<>(SELECT count(DISTINCT k) FROM unnest(keys) k)
  OR NOT p_spec->>'active_key_id'=ANY(keys) THEN RAISE EXCEPTION 'Invalid mail credential registry'; END IF;
 FOR identity IN SELECT value FROM jsonb_array_elements(p_spec->'legacy_identities') LOOP
  IF NOT appointment_system.exact_keys(identity,ARRAY['format','project','sender','address','reply_to','event_account_id'])
   OR identity->>'format' NOT IN ('resend-legacy-job-v1','resend-legacy-verification-v1','resend-legacy-flat-job-v1','resend-legacy-untagged-job-v1')
   OR identity->>'project' !~ '^[A-Za-z0-9_-]{1,75}$'
   OR EXISTS(SELECT 1 FROM jsonb_each(identity) a WHERE jsonb_typeof(a.value)<>'string' OR length(a.value#>>'{}') NOT BETWEEN 1 AND 320 OR a.value#>>'{}' ~ '[[:cntrl:]]')
  THEN RAISE EXCEPTION 'Invalid retained mail reader'; END IF;
 END LOOP;
 IF (SELECT count(DISTINCT value->>'format') FROM jsonb_array_elements(p_spec->'legacy_identities'))<>jsonb_array_length(p_spec->'legacy_identities') THEN RAISE EXCEPTION 'Duplicate retained reader'; END IF;
 PERFORM pg_advisory_xact_lock(4004003);
 IF EXISTS(SELECT 1 FROM appointment_system.mail_connection WHERE account_id<>p_spec->>'account_id') THEN RAISE EXCEPTION 'An account replacement requires an explicit data conversion'; END IF;
 INSERT INTO appointment_system.mail_connection(singleton,account_id,active_key_id,retained_keys,legacy_identities,daily_allowance,rolling_allowance)
 VALUES(true,p_spec->>'account_id',p_spec->>'active_key_id',keys,p_spec->'legacy_identities',p_daily,p_rolling)
 ON CONFLICT(singleton) DO UPDATE SET active_key_id=excluded.active_key_id,retained_keys=excluded.retained_keys,
  legacy_identities=excluded.legacy_identities,daily_allowance=excluded.daily_allowance,rolling_allowance=excluded.rolling_allowance;
 PERFORM appointment_system.refresh_public_read();
 RETURN true;
END $function$;

-- The public read login registers like every other purpose (S19).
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
 IF p_purpose NOT IN ('web','staff','worker','company','backup','maintenance','journal','public_read')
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

-- Not refreshed, because the read cannot change there (S16): company_save_business_settings moves
-- only between documents before format 3, whose read is always absent, and configure_payment_account
-- (latest copy 049) refuses under format 3; her own account's writers (049) refresh the read.

DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('public_read_payment','public_read_cancellation','public_read_provider_ready','public_read_bookable','public_read_promise','public_read_channels',
  'public_read_email_ready','public_read_preparation','public_read_teacher_listed','public_read_provider','public_read_body','public_read_document','public_read',
  'booking_promise','refresh_public_read') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
GRANT EXECUTE ON FUNCTION appointment_system.public_read() TO appointment_system_public_read_access;
RESET ROLE;
