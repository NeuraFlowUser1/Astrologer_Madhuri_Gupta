-- Chunk 03, lane S (its plan, section 6;
-- build map 10 section 7.4; contract `docs/room-plug.md` sections 8
-- and 15.4): a team member's key (`client_staff`, the provider session of a plug lease) reaches four things more, only
-- for its own provider, each checked in the database with no Python and no `plug_open` in front of it:
--   1. its own hours: save_provider_profile_body (066) re-made with a third principal, the provider session
--      (`staff_scope` authorizes it, the provider is forced to hers, the record names her session, never the
--      operator); for every principal a `contact` or `answering_phone` left out of the profile is taken from the
--      locked saved row, and the provider session may send one only equal to the saved value; every save calls
--      public_read_size_guard (069) just before the read is refreshed (build map request M-2). New: staff_own_profile
--      (her person, her profile and her calendar's state) and staff_own_profile_save (the save in one sub-block, so a
--      refusal leaves nothing written and answers a code, never an error: build map section 7.4, review M2);
--   2. finding its own bookings: studio_booking_lookup (wrapper) takes the provider login, and entry_studio_booking_lookup
--      (060) answers `payments: []` and no `unresolved_payments` in provider scope (review S7; security review 03 S-2);
--      plug_booking_search (068) runs in provider scope with the provider filter before its limit of 50;
--      staff_booking_facts (063) leaves the receipt's payment facts out in provider scope (security review 03 S-7);
--      studio_site_state (068) bounds its failed booking messages to the scope before their limit (editor pass 03 F-1);
--   3. correcting a contact on its own bookings: studio_support_change (wrapper) takes the provider login, and
--      entry_studio_support_change (065) decides its caller by `staff_scope` with the provider filter before any lock
--      or count (review S1); in provider scope the per-phone limit counts her own provider's open direct bookings only
--      (security review 03 S-1); the proof rule, the caps and the frozen read of the booking's own policy are unchanged;
--   4. a link for its own stopped calendar: staff_resource_connect_link (new; build map section 11 leaves S the choice
--      between a new function and a re-make of issue_resource_connect_link, and a new provider-scope function was
--      chosen so the owner's function stays byte for byte), issued with her lease's provider session as the link's
--      parent; resource_parent (064) accepts that parent for her own calendar only, so the approval page, Google's
--      answer and the install run unchanged through the company login; plug_attempt_lease (063) finds a provider lease
--      too, so her approval is installed at once with her own session (contract section 15.2);
--   5. plug_open (065) re-made with the staff rules of build map section 7.4: her own profile only, the contact lines
--      left out taken from the saved row before the members are compared (for every role, review M1), the correction's
--      booking hers (review S2), the link her calendar's while it needs approving again and without a booking, and a
--      person not yet live (`draft`) refused every write as an archived one is (review S3);
--   6. the catalogue rows of `bookings.correct_contact`, `hours.read`, `hours.save` and `connections.link` reach
--      every role in its own scope (`plug_catalogue.CATALOGUE`, the same rows), and the grants.
-- Re-made functions copy their running definitions (read with pg_get_functiondef on a database migrated to 069) with
-- only the changes marked "070". Lock order (unchanged): 83124/5, the caller check, 83124/4, then the rows. No timer,
-- schedule or request-limit scope is added. Nothing here says who changed or cancelled anything (RD-49).
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);

-- =====================================================================================================
-- 1. Her own hours
-- =====================================================================================================

-- 070 (review M1): a profile's `contact` or `answering_phone` that the body leaves out, taken from the saved profile
-- `p_old`; every member sent stays as sent. The twin of `plug_features.filled_profile` (shared vectors in
-- `tests/fixtures/plug/sections.json`, `filled`). Owner-only, as `plug_profile_sections`.
CREATE FUNCTION appointment_system.plug_profile_filled(p_old jsonb,p_new jsonb) RETURNS jsonb
 LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path TO 'pg_catalog','appointment_system','pg_temp'
AS $function$
 SELECT CASE WHEN jsonb_typeof(p_old)='object' AND jsonb_typeof(p_new)='object'
  THEN coalesce((SELECT jsonb_object_agg(k,p_old->k) FROM unnest(ARRAY['answering_phone','contact']) k
   WHERE p_old ? k AND NOT p_new ? k),'{}'::jsonb)||p_new
  ELSE p_new END
$function$;
REVOKE ALL ON FUNCTION appointment_system.plug_profile_filled(jsonb,jsonb) FROM PUBLIC;

-- From its running definition (066:278). Changes, marked "070": the provider session as a third principal; the
-- contact lines a profile leaves out taken from the saved row (checked again on the locked row); a provider session's
-- sent contact lines equal to the saved ones; her person live; the guard before the read is refreshed.
CREATE OR REPLACE FUNCTION appointment_system.save_provider_profile_body(p_principal text, p_session text, p_csrf text, p_operation uuid, p_provider text, p_expected bigint, p_profile jsonb, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor text;config appointment_system.intake_settings%ROWTYPE;spec jsonb;provider jsonb;clean_reason text;
 saved appointment_system.provider_profiles%ROWTYPE;old appointment_system.provider_profile_actions%ROWTYPE;
 scope jsonb;partial boolean;filled jsonb;
BEGIN
 -- 066: the company session (no principal) or the operator (no session, no CSRF value); 070: or the provider
 -- session (a session, no CSRF value); nothing else.
 IF p_principal IS NOT NULL AND ((p_principal<>'operator' AND p_principal<>'provider') OR p_csrf IS NOT NULL
  OR (p_principal='operator' AND p_session IS NOT NULL) OR (p_principal='provider' AND p_session IS NULL)) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 -- 070: a profile may leave out `contact` and `answering_phone` (each is then kept as saved); one that leaves either
 -- out is checked whole below, on the locked row, once they are filled in.
 partial:=coalesce(jsonb_typeof(p_profile)='object' AND p_profile ? 'hours' AND p_profile ? 'contact_hours'
  AND NOT (p_profile ? 'contact' AND p_profile ? 'answering_phone')
  AND NOT EXISTS(SELECT 1 FROM jsonb_object_keys(p_profile) k WHERE k NOT IN ('hours','contact_hours','contact','answering_phone')),false);
 clean_reason:=appointment_system.settings_reason(p_reason);
 -- 066: the CSRF value is required of the company session only.
 IF (p_principal IS NULL AND p_csrf IS NULL) OR p_operation IS NULL OR p_provider IS NULL OR p_expected IS NULL OR p_expected<1 OR p_expected>=9223372036854775807
  OR NOT appointment_system.settings_reason_valid(clean_reason)
  OR (NOT partial AND appointment_system.provider_profile_valid(p_profile) IS DISTINCT FROM true) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 -- 066: the operator, or the company session's identity (never named like the operator); 070: or the provider
 -- session's own actor, as 060's staff functions record it (`provider:<id>`), through the provider login only.
 IF p_principal IS NULL THEN
  actor:=appointment_system.control_authorize(p_session,'service_controller',p_csrf,false);
  IF actor='operator' THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company session required'; END IF;
 ELSIF p_principal='provider' THEN
  scope:=appointment_system.staff_scope(p_session,'provider',appointment_system.installation_value('origin')||'/studio');
  IF scope IS NULL OR scope->>'kind' IS DISTINCT FROM 'provider' OR coalesce(scope->>'provider_id','')='' THEN
   RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='provider session rejected'; END IF;
  actor:=scope->>'actor';
 ELSE actor:=p_principal; END IF;
 -- S16's order: intake_settings, then her row. The owner's save holds intake_settings FOR
 -- UPDATE, so S7 below and the save's own S7 can never miss each other's change.
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-profile-operation:'||p_operation::text,0));
 SELECT * INTO old FROM appointment_system.provider_profile_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.provider_id IS DISTINCT FROM p_provider OR old.expected_revision IS DISTINCT FROM p_expected
   -- 070: a contact line left out is the one this operation saved.
   OR old.after IS DISTINCT FROM appointment_system.plug_profile_filled(old.after,p_profile)
   OR old.reason IS DISTINCT FROM clean_reason THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider profile operation changed'; END IF;
  RETURN jsonb_build_object('saved',true,'provider_id',old.provider_id,'revision',old.revision::text);
 END IF;
 -- 066: the second authorization is the company session's only.
 IF p_principal IS NULL THEN
  PERFORM appointment_system.control_authorize(p_session,'service_controller',p_csrf,true);
 ELSIF p_principal='provider' AND scope->'fresh' IS DISTINCT FROM 'true'::jsonb THEN
  -- 070: the provider session's second check, as the company session's (plug_open makes every request fresh).
  RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='provider session rejected';
 END IF;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=config.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 -- 070: the provider session's own row only; another provider's answers exactly as a missing one.
 SELECT * INTO saved FROM appointment_system.provider_profiles WHERE provider_id=p_provider
  AND (p_principal IS DISTINCT FROM 'provider' OR provider_id=scope->>'provider_id') FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='unknown provider'; END IF;
 IF saved.revision<>p_expected THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider profile changed'; END IF;
 SELECT item INTO provider FROM jsonb_array_elements(spec->'providers') item WHERE item->>'id'=p_provider;
 -- 066: `default`'s row only while the saved document lists `default` (G2).
 IF p_provider='default' AND provider IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='unknown provider'; END IF;
 -- 070: the contact lines left out, from the locked row; the whole profile checked once they are in.
 filled:=appointment_system.plug_profile_filled(jsonb_build_object('contact',saved.contact,'answering_phone',
  saved.answering_phone),p_profile);
 IF partial AND appointment_system.provider_profile_valid(filled) IS DISTINCT FROM true THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 -- 070: the provider session changes only `hours` and `contact_hours` (contract section 7), for a person who is live
 -- (review S3): a contact line it sends must be the saved one.
 IF p_principal='provider' AND (provider->>'status' IS DISTINCT FROM 'active'
  OR filled->'contact' IS DISTINCT FROM saved.contact
  OR filled->'answering_phone' IS DISTINCT FROM to_jsonb(saved.answering_phone)) THEN
  RAISE EXCEPTION USING ERRCODE='P0403',MESSAGE='provider profile member not allowed'; END IF;
 IF provider->>'status'='active' AND provider->'shown'='true'::jsonb
  AND NOT appointment_system.provider_complete(spec,p_provider,filled->'hours',filled->'contact_hours',filled->'contact')
  AND appointment_system.provider_complete(spec,p_provider,saved.hours,saved.contact_hours,saved.contact) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='provider incomplete'; END IF;
 UPDATE appointment_system.provider_profiles SET revision=revision+1,hours=filled->'hours',contact_hours=filled->'contact_hours',
  contact=filled->'contact',answering_phone=(filled->>'answering_phone')::boolean,updated_by=actor,updated_at=clock_timestamp()
 WHERE provider_id=p_provider;
 INSERT INTO appointment_system.provider_profile_actions(operation_id,provider_id,actor,expected_revision,revision,before,after,reason)
 VALUES(p_operation,p_provider,actor,p_expected,p_expected+1,jsonb_build_object('hours',saved.hours,'contact_hours',saved.contact_hours,
  'contact',saved.contact,'answering_phone',saved.answering_phone),filled,clean_reason);
 -- 070 (build map request M-2): the read's size limit, inside this transaction (069).
 PERFORM appointment_system.public_read_size_guard();
 -- S16, last: public_read_state after intake_settings and her row (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('saved',true,'provider_id',p_provider,'revision',(p_expected+1)::text);
END $function$;

-- New: her person (from the saved document), her profile (with its revision) and her calendar's state (as
-- plug_providers, 063, computes it), for `hours.read` and for the handlers of `hours.save` and `connections.link`
-- (build map section 7.4). Provider login only; the plug answers the room only `hours` and `contact_hours`.
CREATE FUNCTION appointment_system.staff_own_profile(p_session text,p_client text,p_origin text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE scope jsonb;person jsonb;saved appointment_system.provider_profiles%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind' IS DISTINCT FROM 'provider' THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 person:=appointment_system.provider_document_item(scope->>'provider_id');
 SELECT * INTO saved FROM appointment_system.provider_profiles WHERE provider_id=scope->>'provider_id';
 RETURN jsonb_build_object('code','ok','provider',jsonb_build_object('id',scope->>'provider_id','names',person->'names',
   'status',person->>'status'),
  'profile',CASE WHEN saved.provider_id IS NOT NULL THEN jsonb_build_object('revision',saved.revision::text,'hours',saved.hours,
   'contact_hours',saved.contact_hours,'contact',saved.contact,'answering_phone',saved.answering_phone) END,
  'calendar',(SELECT jsonb_build_object('resource',r.resource,'connected',g.id IS NOT NULL AND g.revoked_at IS NULL,
    'reconnect_required',coalesce(g.last_error_code='google_reconnect_required' OR g.revoked_at IS NOT NULL
     OR g.grant_expires_at<=clock_timestamp(),false))
   FROM appointment_system.google_resources r LEFT JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
   WHERE r.resource=appointment_system.provider_calendar_resource(scope->>'provider_id')));
END $$;

-- New: `hours.save` in provider scope. The body runs in one sub-block (a savepoint): a refusal leaves nothing written
-- (the guard's included) and answers the code an owner key gets for the same case (build map section 7.4, review M2;
-- `service_control.REFUSALS`), matched on SQLSTATE and message together; anything else is raised as it is.
CREATE FUNCTION appointment_system.staff_own_profile_save(p_session text,p_client text,p_origin text,p_operation uuid,
 p_provider text,p_expected bigint,p_profile jsonb,p_reason text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE scope jsonb;saved jsonb;failed_state text;failed_message text;code text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind' IS DISTINCT FROM 'provider' THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 BEGIN
  saved:=appointment_system.save_provider_profile_body('provider',p_session,NULL,p_operation,p_provider,p_expected,p_profile,p_reason);
 EXCEPTION WHEN SQLSTATE 'P0401' OR SQLSTATE 'P0403' OR SQLSTATE 'P0409' OR SQLSTATE 'P0422' THEN
  GET STACKED DIAGNOSTICS failed_state=RETURNED_SQLSTATE,failed_message=MESSAGE_TEXT;
  code:=CASE failed_state||':'||failed_message
   WHEN 'P0401:provider session rejected' THEN 'access_unavailable'
   WHEN 'P0403:provider profile member not allowed' THEN 'not_allowed'
   WHEN 'P0409:provider profile changed' THEN 'company_state_changed'
   WHEN 'P0409:provider profile operation changed' THEN 'company_state_changed'
   WHEN 'P0422:invalid provider profile' THEN 'invalid_provider_profile'
   WHEN 'P0422:provider incomplete' THEN 'provider_incomplete'
   WHEN 'P0422:unknown provider' THEN 'unknown_provider'
   WHEN 'P0422:read too large' THEN 'read_too_large' END;
  IF code IS NULL THEN RAISE; END IF;
  RETURN jsonb_build_object('code',code);
 END;
 RETURN jsonb_build_object('code','saved')||saved;
END $$;

-- =====================================================================================================
-- 2. Finding her own bookings
-- =====================================================================================================

-- From its running definition (wrapper, 001:6042). Only change (070): the provider login may call it.
CREATE OR REPLACE FUNCTION appointment_system.studio_booking_lookup(p_session text, p_client text, p_origin text, p_reference uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']); RETURN appointment_system.entry_studio_booking_lookup(p_session, p_client, p_origin, p_reference); END $function$;

-- From its running definition (060:805). Only change (070, review S7 and security review 03 S-2): in provider scope the
-- payment observations are an empty list and the count of open payment cases is left out (a team member's key never
-- holds `payments.see`), so the rule holds in the database as well.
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
 'payments',CASE WHEN scope->>'kind'='provider' THEN '[]'::jsonb ELSE coalesce((SELECT jsonb_agg(x ORDER BY x.observed_at DESC,x.id DESC) FROM (SELECT id,payment_id,status,amount_paise,refunded_paise,currency,captured,observed_at FROM appointment_system.payment_observations WHERE booking_id=b.id ORDER BY observed_at DESC,id DESC LIMIT 20)x),'[]'::jsonb) END) INTO result;
 -- 070 (security review 03 S-2): no count of open payment cases in provider scope either.
 IF scope->>'kind'='provider' THEN result:=result-'unresolved_payments'; END IF;
 PERFORM appointment_system.record_staff_access(scope,'looked_up',b.id,NULL,NULL,NULL);
 RETURN result||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object(
  'facts_version',2,'resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name',
  'payment_method',b.payment_method,'amount_due_paise',CASE WHEN appointment_system.paid_outside(b.payment_method) AND b.state='confirmed' THEN b.amount_paise ELSE 0 END,
  'location',b.service_snapshot->'location','display_duration',b.service_snapshot->'display_duration') ELSE '{}'::jsonb END;
END $function$;

-- From its running definition (068:373). Changes (070): the provider login may call it, in provider scope; the
-- provider filter (staff_sees, 060) applies before the limit of 50, so her 50 are her own.
CREATE OR REPLACE FUNCTION appointment_system.plug_booking_search(p_session text, p_client text, p_origin text, p_mobile text, p_email text, p_name text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE scope jsonb;spec jsonb;instant timestamptz:=clock_timestamp();first_day date;last_day date;words text;found_rows jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind' NOT IN ('owner','provider') THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF (p_mobile IS NOT NULL)::integer+(p_email IS NOT NULL)::integer+(p_name IS NOT NULL)::integer<>1
  OR (p_mobile IS NOT NULL AND p_mobile !~ '^\+[1-9][0-9]{6,14}$')
  OR (p_email IS NOT NULL AND (length(p_email) NOT BETWEEN 3 AND 254 OR p_email !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+$'))
  OR (p_name IS NOT NULL AND (length(p_name)>100 OR p_name ~ '[[:cntrl:]]'
   OR length(regexp_replace(p_name,'[^[:alpha:]]','','g'))<3)) THEN
  RETURN jsonb_build_object('code','invalid_request'); END IF;
 spec:=appointment_system.current_business();
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 first_day:=(instant AT TIME ZONE (spec->>'timezone'))::date-366;
 last_day:=(instant AT TIME ZONE (spec->>'timezone'))::date+366;
 words:='%'||replace(replace(replace(appointment_system.plug_search_text(btrim(p_name)),'\','\\'),'%','\%'),'_','\_')||'%';
 SELECT coalesce(jsonb_agg(jsonb_build_object('claim_id',x.claim_id,'reference',x.request_id,'number',x.booking_number,
   'name',x.full_name,'mobile',x.phone,'email',x.email,'service',x.service_snapshot->>'name','provider_id',x.resource_id,
   'starts_at',x.starts_at,'ends_at',x.ends_at,'state',x.state,
   'did_not_take_place',coalesce(x.state='cancelled' AND x.cancelled_at>=x.starts_at,false))
   ORDER BY x.starts_at DESC,x.id),'[]'::jsonb) INTO found_rows
 FROM (SELECT b.*,c.id claim_id FROM appointment_system.bookings b JOIN appointment_system.slot_claims c ON c.booking_id=b.id
  WHERE b.state<>'expired' AND appointment_system.staff_sees(scope,b.resource_id)
   AND b.starts_at>=(first_day::timestamp AT TIME ZONE (spec->>'timezone'))
   AND b.starts_at<((last_day+1)::timestamp AT TIME ZONE (spec->>'timezone'))
   AND CASE WHEN p_mobile IS NOT NULL THEN b.phone=p_mobile
    WHEN p_email IS NOT NULL THEN lower(b.email)=lower(btrim(p_email))
    ELSE appointment_system.plug_search_text(b.full_name) LIKE words END
  ORDER BY b.starts_at DESC,b.id LIMIT 50) x;
 PERFORM appointment_system.record_staff_access(scope,'searched',NULL,first_day,last_day,jsonb_array_length(found_rows));
 RETURN jsonb_build_object('code','ok','items',found_rows);
END $function$;

-- From its running definition (063:1071). Only change, marked "070" (security review 03 S-7, the main agent's decision):
-- in provider scope the receipt leaves out its payment facts (`payment_state`, which shows an open payment case as
-- `needs_attention`, the amounts, the check time, the payment order (`order_state`, `attempted_at`, `provider_order_id`,
-- `resolution`, `resolved_at`), `paid_at` and `payment_reference`), with no exceptions, as
-- `entry_studio_booking_lookup` leaves out its payments (S-2); `p_scope` is read again for this. Its one caller,
-- staff_appointment_answer (071), serves `bookings.detail` and `bookings.find` by number. Every other scope, and
-- booking_receipt_facts itself (the visitor's own receipt, 065), are unchanged. `plug_filters` leaves out the same
-- members for every key without `payments.see`.
CREATE OR REPLACE FUNCTION appointment_system.staff_booking_facts(p_booking appointment_system.bookings, p_scope jsonb, p_at timestamp with time zone)
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT jsonb_build_object(
  -- 070 (security review 03 S-7): in provider scope, the receipt without its payment facts (a team member's key never
  -- holds `payments.see`); the way of paying (`payment_method`), the amount to collect and the direct note stay.
  'receipt',appointment_system.booking_receipt_facts(p_booking,p_at)
   -CASE WHEN p_scope->>'kind'='provider' THEN ARRAY['payment_state','captured_paise','refunded_paise',
    'payment_checked_at','order_state','attempted_at','provider_order_id','resolution','resolved_at','paid_at',
    'payment_reference'] ELSE ARRAY[]::text[] END,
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
  'did_not_take_place',coalesce(b.state='cancelled' AND b.cancelled_at>=b.starts_at,false))
 FROM (SELECT (p_booking).*) b
$function$;

-- From its running definition (068:161, read with pg_get_functiondef). Only change, marked "070" (editor pass 03
-- F-1, the main agent's decision): the `booking_message` list of failed WhatsApp and SMS messages applies
-- `staff_sees` (through the message's booking) before its limit of 200, as studio_calendar_range,
-- entry_studio_calendar_list, plug_booking_search and entry_studio_booking_lookup already do; the outer filter
-- stays. Owner scope (staff_sees true for every booking) reads the same 200 as before.
CREATE OR REPLACE FUNCTION appointment_system.studio_site_state(p_session text, p_client text, p_origin text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE scope jsonb;spec jsonb;zone text;today date;master boolean;owner boolean;instant timestamptz:=clock_timestamp();
 items jsonb:='[]'::jsonb;counts jsonb;single text;money jsonb;waiting integer:=0;result jsonb;granted text[];
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind' NOT IN ('owner','provider') THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 spec:=appointment_system.current_business();
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 master:=appointment_system.plug_master_scope(scope);
 owner:=scope->>'kind'='owner';
 IF NOT master THEN
  SELECT l.features INTO granted FROM appointment_system.plug_leases l WHERE l.session_digest=p_session AND l.ended_at IS NULL;
  granted:=coalesce(granted,ARRAY[]::text[]);
 END IF;
 zone:=spec->>'timezone';
 today:=(instant AT TIME ZONE zone)::date;
 SELECT jsonb_agg(jsonb_build_object('day',d.day,'bookings',(SELECT count(*) FROM appointment_system.bookings b
   WHERE b.state='confirmed' AND appointment_system.staff_sees(scope,b.resource_id)
    AND b.starts_at>=(d.day::timestamp AT TIME ZONE zone) AND b.starts_at<((d.day+1)::timestamp AT TIME ZONE zone)))
  ORDER BY d.day) INTO counts
 FROM (SELECT (today+n) AS day FROM generate_series(0,7) n) d;

 IF master THEN
  money:=appointment_system.plug_money_to_do();
  items:=items||coalesce((SELECT jsonb_agg(r||jsonb_build_object('kind','refund_to_make')) FROM jsonb_array_elements(money->'refunds') r),'[]'::jsonb)
   ||coalesce((SELECT jsonb_agg(c||jsonb_build_object('kind','payment_case','key','payment:'||(c->>'case_id')))
    FROM jsonb_array_elements(money->'cases') c),'[]'::jsonb);
 END IF;
 -- Google connections needing approval again: every one for the master; a client owner's one person's calendar
 -- (section 9.6 rule 3); a staff member's own calendar.
 IF owner AND NOT master THEN
  SELECT CASE WHEN count(*)=1 THEN min(p->>'id') END INTO single FROM jsonb_array_elements(CASE WHEN
   jsonb_typeof(spec->'providers')='array' THEN spec->'providers' ELSE '[]'::jsonb END) p
  WHERE coalesce(p->>'status','archived')<>'archived';
 END IF;
 IF master OR 'bookings.change'=ANY(granted) THEN
 items:=items||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','google','resource',r.resource,'provider_id',
   (SELECT p->>'id' FROM jsonb_array_elements(CASE WHEN jsonb_typeof(spec->'providers')='array' THEN spec->'providers'
     ELSE '[]'::jsonb END) p WHERE appointment_system.provider_calendar_resource(p->>'id')=r.resource),'since',
   coalesce(g.revoked_at,CASE WHEN g.grant_expires_at<=instant THEN g.grant_expires_at END,r.updated_at)) ORDER BY r.resource)
  FROM appointment_system.google_resources r JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
  WHERE (g.last_error_code='google_reconnect_required' OR g.revoked_at IS NOT NULL OR g.grant_expires_at<=instant)
   AND (master OR (owner AND single IS NOT NULL AND r.resource=appointment_system.provider_calendar_resource(single))
    OR (NOT owner AND r.resource=appointment_system.provider_calendar_resource(scope->>'provider_id')))),'[]'::jsonb);
 END IF;
 IF master THEN
  items:=items
   ||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','approval','attempt_id',a.id,'resource',a.resource,
     'expires_at',a.expires_at) ORDER BY a.created_at,a.id) FROM appointment_system.google_resource_attempts a
    WHERE a.authority='company' AND a.parent_digest=p_session AND a.result='pending' AND a.expires_at>instant),'[]'::jsonb)
   ||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','record','key','record:'||r.role||':'||r.record_kind||':'||r.record_id
     ||':'||r.sequence,'role',r.role,'reference',coalesce(b.request_id,e.request_id),'last_error_code',r.last_error_code,
     'attention',r.attention,'due_at',r.due_at) ORDER BY r.attention DESC,r.due_at,r.role,r.record_kind,r.record_id)
    FROM (SELECT * FROM appointment_system.sheet_current_records WHERE attention OR last_error_code IS NOT NULL
     OR due_at<instant-interval '30 minutes' ORDER BY attention DESC,due_at,role,record_kind,record_id LIMIT 50) r
    LEFT JOIN appointment_system.bookings b ON b.id=r.booking_id LEFT JOIN appointment_system.enquiries e ON e.request_id=r.enquiry_id),'[]'::jsonb)
   ||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','record_delivery','key',i.item_key,'role',i.category,
     'reference',i.reference,'state',i.state,'last_error_code',i.reason,'revision',coalesce((SELECT max(v.revision)
      FROM appointment_system.staff_reviews v WHERE v.item_key=i.item_key),0)) ORDER BY i.created_at,i.item_key)
    FROM (SELECT * FROM appointment_system.staff_items('client') WHERE category IN ('client_records','agency_records')
     ORDER BY created_at,item_key LIMIT 50) i),'[]'::jsonb)
   ||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','payment_account','provider_id',a.provider_id,'state',a.state,
     'mode',a.mode,'problem',a.problem,'next_check_at',a.next_check_at) ORDER BY a.provider_id)
    FROM appointment_system.provider_payment_accounts a WHERE a.state='waiting' OR (a.state='active' AND a.problem IS NOT NULL)),'[]'::jsonb)
   ||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','team_message','key','message:'||j.id,'provider_id',j.provider_id,
     'at',j.created_at,'last_error_code',j.last_error_code,'revision',coalesce((SELECT max(v.revision)
      FROM appointment_system.staff_reviews v WHERE v.item_key='message:'||j.id),0)) ORDER BY j.created_at,j.id)
    FROM (SELECT * FROM appointment_system.message_jobs WHERE subject='team' AND (state='failed' OR delivery='failed')
     ORDER BY created_at DESC,id LIMIT 50) j WHERE appointment_system.plug_message_failed(j.id,instant)),'[]'::jsonb);
 END IF;
 -- People to call: bookings that have not started, inside a live closure of their own provider (063: `providers`
 -- covers it and `reopened_providers` does not), holds and payment reviews included as 063's closure_booked lists them.
 IF master OR 'bookings.see'=ANY(granted) THEN
 items:=items||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','inside_closed_time','claim_id',x.claim_id,
   'reference',x.request_id,'provider_id',x.resource_id,'starts_at',x.starts_at,'ends_at',x.ends_at,'name',x.full_name,
   'mobile',x.phone,'state',x.state,'revision',x.revision) ORDER BY x.starts_at,x.id)
  FROM (SELECT b.*,c.id claim_id FROM appointment_system.bookings b JOIN appointment_system.slot_claims c ON c.booking_id=b.id
   AND c.released_at IS NULL WHERE b.state IN ('held','payment_review','confirmed') AND b.starts_at>instant
    AND appointment_system.staff_sees(scope,b.resource_id)
    AND EXISTS(SELECT 1 FROM appointment_system.resource_closure_actions a WHERE a.providers@>ARRAY[b.resource_id]
     AND NOT a.reopened_providers@>ARRAY[b.resource_id] AND a.starts_at<b.ends_at AND a.ends_at>b.starts_at)
   ORDER BY b.starts_at,b.id LIMIT 50) x),'[]'::jsonb);
 -- A booking's email or calendar update that did not go (the inbox's items, 001) and its WhatsApp or SMS that failed
 -- (053), in scope; for a client, never the team's copy (`agency`) or the agency copy (M1).
 items:=items||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','booking_message','key',i.item_key,'channel',
   CASE i.category WHEN 'meeting' THEN 'calendar' ELSE 'email' END,'recipient',j.recipient_role,'reference',b.request_id,
   'claim_id',(SELECT c.id FROM appointment_system.slot_claims c WHERE c.booking_id=b.id),'name',b.full_name,
   'email',b.email,'booking_revision',b.revision,'state',i.state,'last_error_code',i.reason,
   'revision',coalesce((SELECT max(v.revision) FROM appointment_system.staff_reviews v WHERE v.item_key=i.item_key),0))
   ORDER BY i.created_at,i.item_key)
  FROM (SELECT * FROM appointment_system.staff_items('client') WHERE item_key LIKE 'delivery:%'
   AND category IN ('booking_email','meeting')) i
  JOIN appointment_system.delivery_jobs j ON j.id=split_part(i.item_key,':',2)::uuid
  JOIN appointment_system.bookings b ON b.id=j.booking_id WHERE appointment_system.staff_sees(scope,b.resource_id)
   AND (master OR j.recipient_role NOT IN ('agency','agency_sheet'))),'[]'::jsonb)
  ||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','booking_message','key','message:'||j.id,'channel',j.channel,
   'recipient',j.recipient,'reference',b.request_id,'claim_id',(SELECT c.id FROM appointment_system.slot_claims c
    WHERE c.booking_id=b.id),'name',b.full_name,'mobile',b.phone,'booking_revision',b.revision,'state',j.state,
   'last_error_code',j.last_error_code,'revision',coalesce((SELECT max(v.revision) FROM appointment_system.staff_reviews v
    WHERE v.item_key='message:'||j.id),0)) ORDER BY j.created_at,j.id)
  -- 070 (editor pass 03 F-1, ledger P5 section 3.2): the scope's bound inside the limit, so another provider's newer
  -- failed messages never push hers out of the 200.
  FROM (SELECT m.* FROM appointment_system.message_jobs m JOIN appointment_system.bookings mb ON mb.id=m.booking_id
   WHERE m.subject='booking' AND m.lane='messages' AND (m.state='failed' OR m.delivery='failed')
    AND appointment_system.staff_sees(scope,mb.resource_id) ORDER BY m.created_at DESC,m.id LIMIT 200) j
  JOIN appointment_system.bookings b ON b.id=j.booking_id
  WHERE appointment_system.staff_sees(scope,b.resource_id) AND appointment_system.plug_message_failed(j.id,instant)),'[]'::jsonb);
 END IF;
 -- Inquiries (owner scope only): how many wait for an answer, and an inquiry's thank-you or notice that did not go.
 IF owner AND (master OR 'inquiries.see'=ANY(granted)) THEN
  SELECT count(*) INTO waiting FROM appointment_system.enquiries e WHERE e.verified_at IS NOT NULL
   AND NOT EXISTS(SELECT 1 FROM appointment_system.staff_reviews r WHERE r.item_key='enquiry:'||e.request_id);
  IF waiting>0 THEN items:=items||jsonb_build_array(jsonb_build_object('kind','inquiries','waiting',waiting)); END IF;
  items:=items||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','inquiry_message','key',i.item_key,'reference',i.reference,
    'state',i.state,'last_error_code',i.reason,'revision',coalesce((SELECT max(v.revision) FROM appointment_system.staff_reviews v
     WHERE v.item_key=i.item_key),0)) ORDER BY i.created_at,i.item_key)
   FROM appointment_system.staff_items('client') i WHERE i.item_key LIKE 'enquiry-delivery:%' AND i.category='enquiry_email'),'[]'::jsonb);
 END IF;
 result:=jsonb_build_object('code','ok','booking',jsonb_build_object('enabled',(SELECT enabled FROM
   appointment_system.control_product_state WHERE singleton)),'timezone',zone,'today',today,
  'providers',coalesce((SELECT jsonb_agg(jsonb_build_object('id',p->>'id','names',p->'names','status',p->>'status',
    'shown',p->'shown') ORDER BY o) FROM jsonb_array_elements(spec->'providers') WITH ORDINALITY x(p,o)
   WHERE appointment_system.staff_sees(scope,p->>'id')),'[]'::jsonb),
  'counts',counts,'items',items);
 IF NOT (master OR 'bookings.see'=ANY(granted)) THEN result:=result-'counts'; END IF;
 IF master THEN
  result:=result||jsonb_build_object('figures',jsonb_build_object('bookings_today',(counts->0->>'bookings')::integer,
   'money',appointment_system.plug_payment_figures(instant),'inquiries_waiting',waiting));
 END IF;
 RETURN result;
END $function$;

-- =====================================================================================================
-- 3. Correcting a contact on her own bookings
-- =====================================================================================================

-- From its running definition (wrapper, 037:267). Only change (070, review S1): the provider login may call it.
CREATE OR REPLACE FUNCTION appointment_system.studio_support_change(p_session text, p_client text, p_origin text, p_operation uuid, p_reference uuid, p_revision integer, p_action text, p_reason text, p_payment text, p_email text, p_phone text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 IF p_operation IS NULL THEN RETURN jsonb_build_object('code','invalid_change'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('support-operation:'||p_operation::text,0));
 RETURN appointment_system.entry_studio_support_change(p_session,p_client,p_origin,p_operation,p_reference,p_revision,
  p_action,p_reason,p_payment,p_email,p_phone);
END $function$;

-- From its running definition (065:754). Changes (070, review S1): the caller comes from staff_scope (060), whose owner
-- answer is exactly the old actor's, so the owner's corrections answer byte for byte as before; another provider's
-- booking answers as a missing one before any lock or count; in provider scope her person must be live (review S3);
-- in provider scope the per-phone limit counts her own provider's open direct bookings only, so another provider's
-- bookings stay invisible (security review 03 S-1; the owner's and the studio's count is unchanged). The proof rule,
-- the caps and the frozen read of the booking's own policy are unchanged.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_support_change(p_session text, p_client text, p_origin text, p_operation uuid, p_reference uuid, p_revision integer, p_action text, p_reason text, p_payment text, p_email text, p_phone text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor text;prior appointment_system.receipt_recoveries%ROWTYPE;b appointment_system.bookings%ROWTYPE;context uuid;instant timestamptz;old_snapshot jsonb;snapshot jsonb;new_revision integer; frozen_email_required boolean;
 scope jsonb;resource text;
BEGIN
 -- 070: staff_scope instead of studio_calendar_actor.
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 actor:=scope->>'actor';
 IF actor IS NULL OR actor LIKE 'agency:%' THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 IF scope->>'kind'='provider' AND appointment_system.provider_document_item(scope->>'provider_id')->>'status' IS DISTINCT FROM 'active' THEN
  RETURN jsonb_build_object('code','not_allowed'); END IF;
 IF p_operation IS NULL OR p_reference IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR p_action IS NULL OR p_action<>'contact_correction' OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]'
 OR (p_payment IS NOT NULL AND p_payment !~ '^pay_[A-Za-z0-9]{1,64}$')
 OR (p_action='contact_correction' AND((p_email IS NOT NULL AND (length(p_email) NOT BETWEEN 3 AND 254 OR p_email ~ '[[:cntrl:]]' OR p_email !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$')) OR p_phone IS NULL OR p_phone !~ '^\+[1-9][0-9]{6,14}$')) THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 SELECT context_id,resource_id INTO context,resource FROM appointment_system.bookings WHERE request_id=p_reference;
 -- 070: another provider's booking is a missing one, before any lock or count.
 IF NOT FOUND OR NOT appointment_system.staff_sees(scope,resource) THEN RETURN jsonb_build_object('code','booking_unavailable');END IF;
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 SELECT * INTO b FROM appointment_system.bookings WHERE request_id=p_reference FOR UPDATE;
 -- 070: the caller again by staff_scope, and the locked booking hers.
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 IF NOT appointment_system.staff_sees(scope,b.resource_id) THEN RETURN jsonb_build_object('code','booking_unavailable');END IF;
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
 -- E3 (C31): the new number of a direct booking keeps at most direct_open_limit open direct bookings, as at checkout.
 IF p_action='contact_correction' AND b.payment_method='direct' AND b.phone IS DISTINCT FROM p_phone THEN
  PERFORM pg_advisory_xact_lock(hashtextextended('direct-phone:'||p_phone,0));
  -- 070 (security review 03 S-1): in provider scope, her own provider's bookings only (staff_sees is true for the rest).
  IF (SELECT count(*) FROM appointment_system.bookings WHERE phone=p_phone AND payment_method='direct' AND state='confirmed'
   AND ends_at>clock_timestamp() AND id<>b.id AND appointment_system.staff_sees(scope,resource_id))
   >=appointment_system.direct_open_limit(appointment_system.current_business())
   THEN RETURN jsonb_build_object('code','direct_limit_reached'); END IF;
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
END $function$;

-- =====================================================================================================
-- 4. A link for her own stopped calendar
-- =====================================================================================================

-- New (build map section 11, S's choice, recorded in its notes): issue_resource_connect_link (063) for a provider-scope
-- lease, for exactly one resource, her own calendar (never a Sheet, never the agency copy), only while its
-- connection needs approving again (as plug_providers computes `reconnect_required`), for a person who is live and a
-- session that is fresh. The link's parent is her lease's provider session, so it lives ten minutes, once, and ends
-- with her lease (plug_lease_links_end, 063). The same id with the same session, body and access answers the saved
-- link; anything else is a changed operation (`company_state_changed`, the owner's code for the same case). Bad input
-- and another resource (another provider's calendar included) answer `google_consent_unavailable`, as the owner's
-- unmade link does; her own calendar while it is connected answers `not_allowed`, as a client owner's does.
CREATE FUNCTION appointment_system.staff_resource_connect_link(p_session text,p_client text,p_origin text,p_id uuid,
 p_resource text,p_reason text,p_access text,p_hash text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE scope jsonb;old appointment_system.google_resource_connect_links%ROWTYPE;g appointment_system.google_resources%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind' IS DISTINCT FROM 'provider' OR scope->'fresh' IS DISTINCT FROM 'true'::jsonb THEN
  RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_id IS NULL OR p_id='00000000-0000-0000-0000-000000000000' OR p_resource IS NULL
  OR p_access IS NULL OR p_access!~'^[a-f0-9]{64}$' OR p_hash IS NULL OR p_hash!~'^[a-f0-9]{64}$'
  OR p_reason IS NULL OR length(btrim(p_reason)) NOT BETWEEN 5 AND 300 OR p_reason ~ '[[:cntrl:]]' THEN
  RETURN jsonb_build_object('code','google_consent_unavailable'); END IF;
 IF appointment_system.provider_document_item(scope->>'provider_id')->>'status' IS DISTINCT FROM 'active' THEN
  RETURN jsonb_build_object('code','not_allowed'); END IF;
 -- The lock resource_parent takes for this parent: her links are made one at a time.
 PERFORM pg_advisory_xact_lock(hashtextextended('google-resource-parent:'||p_session,0));
 SELECT * INTO g FROM appointment_system.google_resources
 WHERE resource=p_resource AND resource=appointment_system.provider_calendar_resource(scope->>'provider_id') FOR UPDATE;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','google_consent_unavailable'); END IF;
 SELECT * INTO old FROM appointment_system.google_resource_connect_links WHERE id=p_id FOR UPDATE;
 IF FOUND THEN
  IF old.parent_digest<>p_session OR old.body_hash<>p_hash OR old.access_digest<>p_access OR old.resource<>p_resource THEN
   RETURN jsonb_build_object('code','company_state_changed'); END IF;
  RETURN jsonb_build_object('code','ok','id',old.id,'expires_at',old.expires_at);
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.google_resource_owner_links WHERE id=p_id) THEN
  RETURN jsonb_build_object('code','company_state_changed'); END IF;
 IF NOT EXISTS(SELECT 1 FROM appointment_system.google_resource_grants r WHERE r.id=g.grant_id
  AND (r.last_error_code='google_reconnect_required' OR r.revoked_at IS NOT NULL OR r.grant_expires_at<=clock_timestamp())) THEN
  RETURN jsonb_build_object('code','not_allowed'); END IF;
 INSERT INTO appointment_system.google_resource_connect_links(id,parent_digest,resource,resource_revision,reason,access_digest,body_hash)
 VALUES(p_id,p_session,p_resource,g.revision,btrim(p_reason),p_access,p_hash) RETURNING * INTO old;
 RETURN jsonb_build_object('code','ok','id',old.id,'expires_at',old.expires_at);
END $$;

-- From its running definition (064:315). Only change (070): a provider session of a live provider-scope plug lease
-- (never a company session's digest) is the parent of a link or an attempt for her own calendar only, for a person
-- who is live, with that session's CSRF value when one is given and its freshness when asked, as control_authorize
-- checks a company session; its revision is the session's credential revision. So the approval page
-- (connect_resource_link_context), the attempt (start_resource_consent, resource_consent_current), Google's answer
-- and the install (finish_resource_consent) run unchanged through the company login for her link. Anything else
-- answers as before.
CREATE OR REPLACE FUNCTION appointment_system.resource_parent(p_authority text, p_parent text, p_csrf text, p_signin_client text, p_resource text, p_fresh boolean)
 RETURNS bigint
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor jsonb;parent_revision bigint;checked jsonb;
BEGIN
 IF p_parent IS NULL OR p_parent!~'^[a-f0-9]{64}$' THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='resource parent rejected'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('google-resource-parent:'||p_parent,0));
 IF p_authority='company' THEN
  PERFORM appointment_system.require_registered_caller(ARRAY['company']);
  -- 070: her lease's provider session, for her own calendar only.
  IF NOT EXISTS(SELECT 1 FROM appointment_system.control_company_sessions WHERE token_hash=p_parent)
   AND EXISTS(SELECT 1 FROM appointment_system.provider_sessions WHERE token_digest=p_parent) THEN
   checked:=appointment_system.provider_session_check(p_parent,false);
   SELECT s.credential_revision INTO parent_revision FROM appointment_system.provider_sessions s
   WHERE s.token_digest=p_parent AND s.provider_id=checked->>'provider_id'
    AND p_resource=appointment_system.provider_calendar_resource(s.provider_id)
    AND appointment_system.provider_document_item(s.provider_id)->>'status'='active'
    AND (p_csrf IS NULL OR p_csrf=s.csrf_hash) AND (NOT p_fresh OR s.fresh_until>clock_timestamp());
   IF parent_revision IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='resource parent rejected'; END IF;
   RETURN parent_revision;
  END IF;
  PERFORM appointment_system.control_authorize(p_parent,'service_controller',p_csrf,p_fresh);
  SELECT credential_revision INTO parent_revision FROM appointment_system.control_company_sessions WHERE token_hash=p_parent;
 ELSE RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='resource authority denied'; END IF;
 RETURN parent_revision;
END $function$;

-- From its running definition (063). Only change (070): the issuing lease may be a provider-scope one (her calendar's
-- link), so her approval is installed at once with her own session, made again from her lease's row
-- (`plug_leases.lease_secrets_for`).
CREATE OR REPLACE FUNCTION appointment_system.plug_attempt_lease(p_attempt uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 RETURN (SELECT jsonb_build_object('sid',l.sid,'sub',l.sub::text,'role',l.role,'provider_id',l.provider_id,'scope',l.scope,
   'session_digest',l.session_digest)
  FROM appointment_system.google_resource_attempts a JOIN appointment_system.plug_leases l ON l.session_digest=a.parent_digest
  WHERE a.id=p_attempt AND a.authority='company' AND a.consumed_at IS NOT NULL AND a.result='pending' AND a.finished_at IS NULL
   AND l.scope IN ('owner','provider') AND l.ended_at IS NULL AND l.ends_at>clock_timestamp());
END $function$;

-- =====================================================================================================
-- 5. plug_open
-- =====================================================================================================

-- From its running definition (065:1164). Changes, marked "070" (build map section 7.4, review M1, S2, S3).
CREATE OR REPLACE FUNCTION appointment_system.plug_open(p_jti_digest text, p_sub uuid, p_role text, p_provider text, p_grants text[], p_sid text, p_sst timestamp with time zone, p_sxp timestamp with time zone, p_auth_time timestamp with time zone, p_amr text[], p_action text, p_operation uuid, p_claim uuid, p_reference uuid, p_case uuid, p_resource text, p_session_digest text, p_csrf_hash text, p_document jsonb, p_profile_provider text, p_kids text[], p_revision bigint)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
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
 -- 070 (review S3): a person not yet live (`draft`) is refused every write of the catalogue (signing out stays), as an
 -- archived one is refused everything.
 IF p_role='client_staff' AND v_format=3
  AND (coalesce(appointment_system.provider_document_item(p_provider)->>'status','archived')='archived'
   OR (v_rule.kind='write' AND v_rule.scope<>'none'
    AND appointment_system.provider_document_item(p_provider)->>'status' IS DISTINCT FROM 'active')) THEN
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
 -- Room map section 9.6 rule 4 (CR-S8; lane B's request B1): site.retry's item key, which Python passes as the resource,
 -- decides its feature: `delivery:` and `message:` need bookings.change, `enquiry-delivery:` inquiries.answer (owner
 -- scope only), `record:` and `payment:` the master; any other item is refused.
 IF p_action='site.retry' AND (coalesce(p_resource,'')!~('^(delivery|message|enquiry-delivery|payment):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
   ||'|^record:(client|agency):(booking|enquiry):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:[1-9][0-9]{0,18}$')
  OR (p_role<>'master' AND (p_resource~'^(record|payment):'
   OR (p_resource~'^(delivery|message):' AND NOT v_effective&&ARRAY['bookings.change'])
   OR (p_resource~'^enquiry-delivery:' AND (p_role<>'client_owner' OR NOT v_effective&&ARRAY['inquiries.answer']))))) THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 -- Room map section 9.6 rule 3 (CR-M11, RD-61): a client owner's connection link only while the website has exactly one
 -- person who is not archived, only for that person's calendar, and only while it needs approving again (computed
 -- exactly as 063's plug_providers computes `reconnect_required`).
 IF p_action='connections.link' AND p_role='client_owner' AND v_format=3 THEN
  v_people:=ARRAY(SELECT p->>'id' FROM jsonb_array_elements(CASE WHEN jsonb_typeof(v_document->'providers')='array'
   THEN v_document->'providers' ELSE '[]'::jsonb END) p WHERE coalesce(p->>'status','archived')<>'archived');
  IF cardinality(v_people)<>1 OR p_resource IS DISTINCT FROM appointment_system.provider_calendar_resource(v_people[1])
   OR NOT EXISTS(SELECT 1 FROM appointment_system.google_resources r
    JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id WHERE r.resource=p_resource
    AND (g.last_error_code='google_reconnect_required' OR g.revoked_at IS NOT NULL OR g.grant_expires_at<=v_now)) THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 END IF;
 -- 070 (build map section 7.4): a team member's key saves its own person's hours only; corrects a contact only on a
 -- booking of its own provider (review S2: any other reference, or none, is refused as a missing one); and asks a link
 -- only without a booking, for its own calendar, while that calendar's connection needs approving again.
 IF p_role='client_staff' AND ((p_action='hours.save' AND p_profile_provider IS DISTINCT FROM p_provider)
  OR (p_action='bookings.correct_contact' AND NOT EXISTS(SELECT 1 FROM appointment_system.bookings
   WHERE request_id=p_reference AND resource_id=p_provider))
  OR (p_action='connections.link' AND (p_reference IS NOT NULL
   OR p_resource IS DISTINCT FROM appointment_system.provider_calendar_resource(p_provider)
   OR NOT EXISTS(SELECT 1 FROM appointment_system.google_resources r
    JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id WHERE r.resource=p_resource
    AND (g.last_error_code='google_reconnect_required' OR g.revoked_at IS NOT NULL OR g.grant_expires_at<=v_now))))) THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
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
  -- 070 (review M1): a `contact` or `answering_phone` the profile leaves out is kept as saved, so it is no change.
  v_changes:=appointment_system.plug_profile_sections(v_old,appointment_system.plug_profile_filled(v_old,p_document));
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
   WITH used AS (UPDATE appointment_system.plug_leases SET last_used_at=v_now,fresh_until=v_fresh,features=v_effective
    WHERE id=v_lease.id
    RETURNING session_digest)
   UPDATE appointment_system.control_company_sessions s SET last_used_at=v_now,fresh_until=v_fresh FROM used
   WHERE s.token_hash=used.session_digest AND s.revoked_at IS NULL;
  ELSE
   WITH used AS (UPDATE appointment_system.plug_leases SET last_used_at=v_now,fresh_until=v_fresh,features=v_effective
    WHERE id=v_lease.id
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
   created_at,ends_at,last_used_at,fresh_until,features)
  VALUES(p_sid,p_sub,p_role,p_provider,v_scope,v_identity,p_session_digest,p_sst,p_sxp,v_now,v_ends,v_now,v_fresh,v_effective)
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

-- =====================================================================================================
-- 6. The catalogue rows and the grants
-- =====================================================================================================

-- Contract section 15.2 and 15.4 (`plug_catalogue.CATALOGUE`, the same rows; a test proves the two equal): every role
-- in its own scope.
UPDATE appointment_system.plug_actions SET scope='any',roles=ARRAY['master','client_owner','client_staff']
WHERE name IN ('bookings.correct_contact','hours.read','hours.save','connections.link');

-- The provider login reaches the new and widened functions; nothing else changes (V regenerates the reach list in 073).
REVOKE ALL ON FUNCTION appointment_system.staff_own_profile(text,text,text),
 appointment_system.staff_own_profile_save(text,text,text,uuid,text,bigint,jsonb,text),
 appointment_system.staff_resource_connect_link(text,text,text,uuid,text,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.staff_own_profile(text,text,text),
 appointment_system.staff_own_profile_save(text,text,text,uuid,text,bigint,jsonb,text),
 appointment_system.staff_resource_connect_link(text,text,text,uuid,text,text,text,text),
 appointment_system.studio_booking_lookup(text,text,text,uuid),
 appointment_system.plug_booking_search(text,text,text,text,text,text),
 appointment_system.studio_support_change(text,text,text,uuid,uuid,integer,text,text,text,text,text)
 TO appointment_system_provider_access;
RESET ROLE;
