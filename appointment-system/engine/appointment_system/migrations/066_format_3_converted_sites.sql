-- Format 3 for converted websites (contract `docs/format-3-gains.md` section 4, section 6, section 9; build map 09 lane
-- G2). A website moved from 1.x becomes a format 3 website through the operator's saves, keeps its legacy provider id
-- `default`, its general contact form and its payment account. In one migration:
--   1. G2, the legacy provider id `default`: the provider_profiles id check keeps the id pattern alone; the rule moves
--      into settings_provider_valid (re-made from 052:178) through settings_default_allowed: a document may list
--      `default` only while the saved document is version 1 (the one-way version 1 -> 3 save) or a format 3 document
--      that already lists it; and into the profile save (section 3), which takes `default` only while the saved
--      document lists it. Python's twin is settings_legacy.default_allowed. The version 1 and 2 paths that name `default`
--      (resource_schedule_starts 043:93, entry_available_times, entry_reserve_configured_checkout,
--      protect_booking_resource, company_save_business_settings, validate_business_v2) are version 1/2 only or judge a
--      format 3 `default` correctly: not changed;
--   2. G5, the general contact message under format 3: refuse_format_3_enquiry (041:313) refuses format 3 only while
--      `site.enquiry` is off, and entry_verify_enquiry (001:4492) queues the thank-you and the website's notice under
--      format 3 only while the document's `enquiry_received` and `enquiry_new` email lines are on, as a course
--      interest's are; versions 1 and 2 queue exactly as before. The message names no provider, so it shows only where
--      owner-scope lists show enquiries; no provider-session function reads enquiries;
--   3. G10, the conversion's operator saves: company_save_settings (running definition 064:346) and
--      save_provider_profile (041:607) split into *_body(principal, ...) as 061 split control_command
--      (control_command_body): the company functions keep their signatures, caller check and answers and call the body
--      with no principal; operator_save_settings, operator_save_profile and operator_save_pack run as the maintenance
--      login with the principal `operator`. The pack save (configure_message_pack, 053:217) checks no caller of its own,
--      so operator_save_pack calls it as it is (no split);
--   4. G8, the payment account: configure_provider_payment_account (049:135) split the same way into
--      configure_provider_payment_account_body, and operator_adopt_site_account, which records the website's 1.x
--      account (merchant, mode and version from intake_settings) as one provider's account; it never reads or writes a
--      key;
--   5. the move's stored installation: configure_installation (041:747) split into its checks
--      (configure_installation_checks) and the rest; operator_replace_installation runs the same checks as the operator;
--   6. grants: every new function closed to PUBLIC; the maintenance login calls the five operator functions.
-- Nothing here adds a table, a timer, a schedule or a due row, and nothing names who changed something (RD-49).
-- Lock order as in 061: the migration takes 83124/5 then 83124/4, exclusive; every operator function takes the caller
-- check (83124/5 shared) first, then the body's own locks.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- =====================================================================================================
-- 1. G2: the legacy provider id `default`
-- =====================================================================================================

-- 1a. The table check (041:15) keeps the id pattern alone; whether `default` may be listed is the settings rule's.
ALTER TABLE appointment_system.provider_profiles DROP CONSTRAINT provider_profiles_provider_id_check,
 ADD CONSTRAINT provider_profiles_provider_id_check CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$');

-- 1b. The rule, given the saved document (Python: settings_legacy.default_allowed, with the same shared vectors,
-- tests/fixtures/format-3-gains/default.json): a saved version 1 document (the one-way version 1 -> 3 save), or a saved
-- format 3 document that already lists `default`. No saved document, a version 2 document or a format 3 document
-- without `default`: refused, so a new website can never choose it.
CREATE FUNCTION appointment_system.settings_default_allowed(p_saved jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 -- The version is a whole number as Python reads it: 1.0, "1" or true is no version 1.
 SELECT coalesce(jsonb_typeof(p_saved)='object' AND jsonb_typeof(p_saved->'version')='number'
  AND (p_saved->>'version'='1' OR (p_saved->>'version'='3' AND jsonb_typeof(p_saved->'providers')='array'
   AND EXISTS(SELECT 1 FROM jsonb_array_elements(p_saved->'providers') item WHERE item->>'id'='default'))),false)
$function$;

-- 1c. settings_provider_valid: from its running definition (052:178, read running on a target migrated to the file
-- before this one), with only the change marked "066": `default` is refused unless the saved document allows it (1b).
-- It reads the saved document, so it is STABLE, and so is its one caller settings_providers_valid (041:202; its text is
-- unchanged). validate_business, validate_business_v3 and every caller of them were already STABLE or VOLATILE.
CREATE OR REPLACE FUNCTION appointment_system.settings_provider_valid(p_item jsonb, p_languages text[])
 RETURNS boolean
 LANGUAGE plpgsql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 -- `timing` (session 3.1, D-100/D-103) is optional: absent means all three are the website's.
 IF NOT appointment_system.exact_keys(CASE WHEN jsonb_typeof(p_item)='object' THEN p_item-'timing' ELSE p_item END,
   ARRAY['id','status','shown','names','booking','payment','cancellation','self_service','message_language','seller'])
  OR (p_item ? 'timing' AND NOT appointment_system.provider_timing_valid(p_item->'timing'))
  -- 066: `default` only while the saved document allows it (G2).
  OR NOT appointment_system.settings_id(p_item->'id')
  OR (p_item->>'id'='default' AND NOT appointment_system.settings_default_allowed(appointment_system.current_business()))
  OR jsonb_typeof(p_item->'status') IS DISTINCT FROM 'string' OR p_item->>'status' NOT IN ('draft','active','archived')
  OR jsonb_typeof(p_item->'shown') IS DISTINCT FROM 'boolean'
  OR (p_item->'shown'='true'::jsonb AND p_item->>'status'<>'active')
  OR NOT appointment_system.language_words(p_item->'names',p_languages,80)
  OR jsonb_typeof(p_item->'booking') IS DISTINCT FROM 'boolean'
  OR NOT appointment_system.exact_keys(p_item->'payment',ARRAY['online','direct_note'])
  OR jsonb_typeof(p_item#>'{payment,online}') IS DISTINCT FROM 'boolean'
  OR NOT appointment_system.language_words(p_item#>'{payment,direct_note}',p_languages,80)
  OR NOT appointment_system.cancellation_valid(p_item->'cancellation')
  OR NOT appointment_system.switches_valid(p_item->'self_service',ARRAY['hours_and_leave','contact_lines','see_enquiries'])
  OR jsonb_typeof(p_item->'message_language') IS DISTINCT FROM 'string' OR NOT p_item->>'message_language'=ANY(p_languages)
  OR NOT appointment_system.seller_valid(p_item->'seller',p_languages)
 THEN RETURN false; END IF;
 RETURN NOT EXISTS(SELECT 1 FROM jsonb_each_text(p_item#>'{payment,direct_note}') note
  WHERE note.value ~ appointment_system.direct_note_pattern());
END $function$;

ALTER FUNCTION appointment_system.settings_providers_valid(jsonb) STABLE;

-- =====================================================================================================
-- 2. G5: the general contact message under format 3
-- =====================================================================================================

-- 2a. refuse_format_3_enquiry: from its running definition (041:313, read running on a target migrated to the file
-- before this one), with only the change marked "066": format 3 is refused only while `site.enquiry` is not on. Its
-- five callers (start_enquiry, api_start_enquiry, resend_enquiry, api_resend_enquiry, verify_enquiry) are not re-made:
-- with the switch off they answer exactly as before. Still no lock (see 041's note): the committed document is enough.
CREATE OR REPLACE FUNCTION appointment_system.refuse_format_3_enquiry()
 RETURNS void
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 -- 066: a format 3 website admits the general contact message while its `site.enquiry` switch is on (G5).
 IF (SELECT p.specification->'version'='3'::jsonb AND p.specification#>'{site,enquiry}' IS DISTINCT FROM 'true'::jsonb
     FROM appointment_system.intake_settings s
     JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
END $function$;

-- 2b. entry_verify_enquiry: from its running definition (001:4492, read running on a target migrated to the file before
-- this one), with only the change marked "066": under format 3 the visitor's thank-you (`acknowledgement`) is queued
-- only while the read lists email for `enquiry_received`, and the website's notice (`practice_notice`) only while email
-- is on for the `enquiry_new` line and email is ready, exactly the rules of a course interest's thank-you and notice
-- (053's admission). Both Sheets copies as before. Versions 1 and 2 queue all four, as before.
CREATE OR REPLACE FUNCTION appointment_system.entry_verify_enquiry(p_id uuid, p_receipt text, p_generation integer, p_digest text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE e appointment_system.enquiries%ROWTYPE;
 spec jsonb; acknowledged boolean:=true; noticed boolean:=true;
BEGIN
 SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=p_id FOR UPDATE;
 IF NOT FOUND OR e.receipt_digest IS DISTINCT FROM p_receipt OR e.receipt_expires_at<=clock_timestamp() THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 -- Retrying the original enquiry's completed request never consumes another code.
 IF e.verified_at IS NOT NULL THEN RETURN appointment_system.enquiry_view(p_id,p_receipt); END IF;
 IF p_generation IS DISTINCT FROM e.generation THEN RETURN jsonb_build_object('code','verification_changed'); END IF;
 IF e.attempts>=5 THEN RETURN jsonb_build_object('code','verification_limit'); END IF;
 IF e.code_expires_at<=clock_timestamp() OR e.code_digest IS NULL THEN
   UPDATE appointment_system.enquiries SET code_digest=NULL,code_ciphertext=NULL WHERE request_id=p_id;
   UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL
     WHERE request_id=p_id AND kind='verification' AND state IN ('pending','processing','delivery_unknown','retry_wait');
   RETURN jsonb_build_object('code','verification_expired'); END IF;
 IF p_digest IS NULL OR p_digest IS DISTINCT FROM e.code_digest THEN
   UPDATE appointment_system.enquiries SET attempts=attempts+1,
     code_digest=CASE WHEN attempts>=4 THEN NULL ELSE code_digest END,
     code_ciphertext=CASE WHEN attempts>=4 THEN NULL ELSE code_ciphertext END WHERE request_id=p_id;
   IF e.attempts>=4 THEN
     UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL
       WHERE request_id=p_id AND kind='verification' AND state IN ('pending','processing','delivery_unknown','retry_wait');
   END IF;
   RETURN jsonb_build_object('code',CASE WHEN e.attempts>=4 THEN 'verification_limit' ELSE 'verification_incorrect' END);
 END IF;
 UPDATE appointment_system.enquiries SET verified_at=clock_timestamp(),code_digest=NULL,code_ciphertext=NULL WHERE request_id=p_id;
 UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL
   WHERE request_id=p_id AND kind='verification' AND state IN ('pending','processing','delivery_unknown','retry_wait');
 -- 066: under format 3 the two emails follow the document's enquiry lines (G5); versions 1 and 2 as before.
 spec:=appointment_system.current_business();
 IF spec->'version'='3'::jsonb THEN
  acknowledged:=appointment_system.public_read_channels(spec,'enquiry_received',appointment_system.public_read_email_ready(spec)) ? 'email';
  noticed:=spec#>'{messages,channels,email}'='true'::jsonb AND spec#>'{messages,grid,enquiry_new,email}'='true'::jsonb
   AND appointment_system.public_read_email_ready(spec);
 END IF;
 INSERT INTO appointment_system.enquiry_delivery_jobs(request_id,kind,generation,deadline_at)
 SELECT p_id,k,0,clock_timestamp()+interval '24 hours' FROM unnest(ARRAY['acknowledgement','practice_notice','client_sheet','agency_sheet']) k
 WHERE (k<>'acknowledgement' OR acknowledged) AND (k<>'practice_notice' OR noticed);
 RETURN appointment_system.enquiry_view(p_id,p_receipt);
END $function$;

-- =====================================================================================================
-- 3. G10: the conversion's operator saves
-- =====================================================================================================

-- 3a. company_save_settings' body: from its running definition (064:346, read running on a target migrated to the file
-- before this one), with only the changes marked "066": the principal is either the company session's identity
-- (control_authorize, both times, exactly as before) or, with no session and no CSRF value, the operator; a company
-- identity named like the operator principal is refused, so the two never share operations (as 061's
-- control_command_body). The caller check stays in the wrapper.
CREATE FUNCTION appointment_system.company_save_settings_body(p_principal text, p_session text, p_csrf text, p_operation uuid, p_expected bigint, p_spec jsonb, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor text;old appointment_system.company_configuration_actions%ROWTYPE;config appointment_system.intake_settings%ROWTYPE;
 prior jsonb;digest text;result jsonb;clean_reason text;known text[];listed text[];archived text[];ended text;
BEGIN
 -- 066: the company session (no principal) or the operator (no session, no CSRF value); nothing else.
 IF p_principal IS NOT NULL AND (p_principal<>'operator' OR p_session IS NOT NULL OR p_csrf IS NOT NULL) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid business settings'; END IF;
 IF p_spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF octet_length(p_spec::text)>131072 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings too large'; END IF;
 IF NOT appointment_system.has_shown_provider(p_spec) AND appointment_system.settings_providers_valid(p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='no provider active and shown'; END IF;
 clean_reason:=appointment_system.settings_reason(p_reason);
 -- 066: the CSRF value is required of the company session only.
 IF (p_principal IS NULL AND p_csrf IS NULL) OR p_operation IS NULL OR p_expected IS NULL OR p_expected<1 OR p_expected>=9223372036854775807
  OR NOT appointment_system.settings_reason_valid(clean_reason)
  OR appointment_system.validate_business(p_spec) IS DISTINCT FROM true THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid business settings'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 -- 066: the private calendar map names listed providers, never `default` (resource_calendar_map_valid, 065).
 IF NOT appointment_system.resource_calendar_map_valid((SELECT specification FROM appointment_system.installation WHERE singleton),p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='calendar resources must remain declared';END IF;
 -- 066: the operator, or the company session's identity (never named like the operator).
 IF p_principal IS NULL THEN
  actor:=appointment_system.control_authorize(p_session,'service_controller',p_csrf,false);
  IF actor='operator' THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company session required'; END IF;
 ELSE actor:=p_principal; END IF;
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT * INTO old FROM appointment_system.company_configuration_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.expected_revision IS DISTINCT FROM p_expected
   OR old.specification IS DISTINCT FROM p_spec OR old.reason IS DISTINCT FROM clean_reason THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='configuration operation changed'; END IF;
  RETURN old.result;
 END IF;
 -- 066: the second authorization is the company session's only.
 IF p_principal IS NULL THEN
  PERFORM appointment_system.control_authorize(p_session,'service_controller',p_csrf,true);
 END IF;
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
 -- 064: her own sign-in is gone with 058's accounts; her sessions still end with her archiving, server-side, so
 -- un-archiving her revives nothing (the first statement of 058's ending of her access, the only one left).
 UPDATE appointment_system.provider_sessions SET revoked_at=clock_timestamp(),revoked_reason='archived'
 WHERE provider_id=ANY(archived) AND revoked_at IS NULL;
 result:=jsonb_build_object('saved',true,'revision',(config.configuration_revision+1)::text,'quote_version',digest,
  'upcoming_bookings',appointment_system.upcoming_bookings_of(archived));
 INSERT INTO appointment_system.company_configuration_actions(operation_id,actor,expected_revision,
  configuration_revision,settings_digest,specification,reason,result,previous_settings_digest)
 VALUES(p_operation,actor,p_expected,config.configuration_revision+1,digest,p_spec,clean_reason,result,config.policy_version);
 -- S16, last: public_read_state after intake_settings and her rows (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN result;
END $function$;

-- 3b. company_save_settings, re-made from its running definition (064:346) as the company-session call of 3a: same
-- signature, owner, grants, caller check and answers.
CREATE OR REPLACE FUNCTION appointment_system.company_save_settings(p_session text, p_csrf text, p_operation uuid, p_expected bigint, p_spec jsonb, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 -- 066: the rest is the body (3a), with no principal.
 RETURN appointment_system.company_save_settings_body(NULL,p_session,p_csrf,p_operation,p_expected,p_spec,p_reason);
END $function$;

-- 3c. save_provider_profile's body: from its running definition (041:607, read running on a target migrated to the file
-- before this one), with only the changes marked "066": the principal as in 3a; and `default`'s row is saved only while
-- the saved document lists `default` (G2), answered as any provider the document does not list.
CREATE FUNCTION appointment_system.save_provider_profile_body(p_principal text, p_session text, p_csrf text, p_operation uuid, p_provider text, p_expected bigint, p_profile jsonb, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor text;config appointment_system.intake_settings%ROWTYPE;spec jsonb;provider jsonb;clean_reason text;
 saved appointment_system.provider_profiles%ROWTYPE;old appointment_system.provider_profile_actions%ROWTYPE;
BEGIN
 -- 066: the company session (no principal) or the operator (no session, no CSRF value); nothing else.
 IF p_principal IS NOT NULL AND (p_principal<>'operator' OR p_session IS NOT NULL OR p_csrf IS NOT NULL) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 clean_reason:=appointment_system.settings_reason(p_reason);
 -- 066: the CSRF value is required of the company session only.
 IF (p_principal IS NULL AND p_csrf IS NULL) OR p_operation IS NULL OR p_provider IS NULL OR p_expected IS NULL OR p_expected<1 OR p_expected>=9223372036854775807
  OR NOT appointment_system.settings_reason_valid(clean_reason)
  OR appointment_system.provider_profile_valid(p_profile) IS DISTINCT FROM true THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 -- 066: the operator, or the company session's identity (never named like the operator).
 IF p_principal IS NULL THEN
  actor:=appointment_system.control_authorize(p_session,'service_controller',p_csrf,false);
  IF actor='operator' THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company session required'; END IF;
 ELSE actor:=p_principal; END IF;
 -- S16's order: intake_settings, then her row. The owner's save holds intake_settings FOR
 -- UPDATE, so S7 below and the save's own S7 can never miss each other's change.
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-profile-operation:'||p_operation::text,0));
 SELECT * INTO old FROM appointment_system.provider_profile_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.provider_id IS DISTINCT FROM p_provider OR old.expected_revision IS DISTINCT FROM p_expected
   OR old.after IS DISTINCT FROM p_profile OR old.reason IS DISTINCT FROM clean_reason THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider profile operation changed'; END IF;
  RETURN jsonb_build_object('saved',true,'provider_id',old.provider_id,'revision',old.revision::text);
 END IF;
 -- 066: the second authorization is the company session's only.
 IF p_principal IS NULL THEN
  PERFORM appointment_system.control_authorize(p_session,'service_controller',p_csrf,true);
 END IF;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=config.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 SELECT * INTO saved FROM appointment_system.provider_profiles WHERE provider_id=p_provider FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='unknown provider'; END IF;
 IF saved.revision<>p_expected THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider profile changed'; END IF;
 SELECT item INTO provider FROM jsonb_array_elements(spec->'providers') item WHERE item->>'id'=p_provider;
 -- 066: `default`'s row only while the saved document lists `default` (G2).
 IF p_provider='default' AND provider IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='unknown provider'; END IF;
 IF provider->>'status'='active' AND provider->'shown'='true'::jsonb
  AND NOT appointment_system.provider_complete(spec,p_provider,p_profile->'hours',p_profile->'contact_hours',p_profile->'contact')
  AND appointment_system.provider_complete(spec,p_provider,saved.hours,saved.contact_hours,saved.contact) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='provider incomplete'; END IF;
 UPDATE appointment_system.provider_profiles SET revision=revision+1,hours=p_profile->'hours',contact_hours=p_profile->'contact_hours',
  contact=p_profile->'contact',answering_phone=(p_profile->>'answering_phone')::boolean,updated_by=actor,updated_at=clock_timestamp()
 WHERE provider_id=p_provider;
 INSERT INTO appointment_system.provider_profile_actions(operation_id,provider_id,actor,expected_revision,revision,before,after,reason)
 VALUES(p_operation,p_provider,actor,p_expected,p_expected+1,jsonb_build_object('hours',saved.hours,'contact_hours',saved.contact_hours,
  'contact',saved.contact,'answering_phone',saved.answering_phone),p_profile,clean_reason);
 -- S16, last: public_read_state after intake_settings and her row (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('saved',true,'provider_id',p_provider,'revision',(p_expected+1)::text);
END $function$;

-- 3d. save_provider_profile, re-made from its running definition (041:607) as the company-session call of 3c: same
-- signature, owner, grants, caller check and answers.
CREATE OR REPLACE FUNCTION appointment_system.save_provider_profile(p_session text, p_csrf text, p_operation uuid, p_provider text, p_expected bigint, p_profile jsonb, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 -- 066: the rest is the body (3c), with no principal.
 RETURN appointment_system.save_provider_profile_body(NULL,p_session,p_csrf,p_operation,p_provider,p_expected,p_profile,p_reason);
END $function$;

-- 3e. The operator's settings save (maintenance login only): the document against the current revision, as the
-- operator. The same operation again (same document and reason, by the operator) answers its first result, as
-- 061's operator_booking_switch does; another one with that id is refused.
CREATE FUNCTION appointment_system.operator_save_settings(p_operation uuid, p_document jsonb, p_reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE old appointment_system.company_configuration_actions%ROWTYPE; expected bigint;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'::uuid THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid business settings'; END IF;
 SELECT * INTO old FROM appointment_system.company_configuration_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor<>'operator' OR old.specification IS DISTINCT FROM p_document
   OR old.reason IS DISTINCT FROM appointment_system.settings_reason(p_reason) THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='configuration operation changed'; END IF;
  RETURN old.result;
 END IF;
 SELECT configuration_revision INTO expected FROM appointment_system.intake_settings WHERE singleton;
 RETURN appointment_system.company_save_settings_body('operator',NULL,NULL,p_operation,expected,p_document,p_reason);
END $function$;

-- 3f. The operator's profile save (maintenance login only): one provider's own row against its current revision, as
-- the operator; the same operation again answers its first result.
CREATE FUNCTION appointment_system.operator_save_profile(p_operation uuid, p_provider text, p_profile jsonb, p_reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE old appointment_system.provider_profile_actions%ROWTYPE; expected bigint;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR p_provider IS NULL THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 SELECT * INTO old FROM appointment_system.provider_profile_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor<>'operator' OR old.provider_id IS DISTINCT FROM p_provider OR old.after IS DISTINCT FROM p_profile
   OR old.reason IS DISTINCT FROM appointment_system.settings_reason(p_reason) THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider profile operation changed'; END IF;
  RETURN jsonb_build_object('saved',true,'provider_id',old.provider_id,'revision',old.revision::text);
 END IF;
 SELECT revision INTO expected FROM appointment_system.provider_profiles WHERE provider_id=p_provider;
 -- An unknown provider: the body answers `unknown provider` (an expected revision of 1 passes its argument check).
 RETURN appointment_system.save_provider_profile_body('operator',NULL,NULL,p_operation,p_provider,coalesce(expected,1),p_profile,p_reason);
END $function$;

-- 3g. The operator's pack save (maintenance login only). configure_message_pack (053:217) checks no caller of its own
-- (only the owner may call it), so it is the pack save's body as it is: no split.
CREATE FUNCTION appointment_system.operator_save_pack(p_pack jsonb, p_reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 RETURN appointment_system.configure_message_pack(p_pack,p_reason);
END $function$;

-- =====================================================================================================
-- 4. G8: the website's payment account
-- =====================================================================================================

-- 4a. configure_provider_payment_account's body: from its running definition (049:135, read running on a target
-- migrated to the file before this one), with only the changes marked "066": it is SECURITY DEFINER (owner-only, closed
-- to PUBLIC), and its caller check moves to the wrapper (4b) and to operator_adopt_site_account (4c); the principal is
-- none (the owner's setup) or the operator.
CREATE FUNCTION appointment_system.configure_provider_payment_account_body(p_principal text, p_provider text, p_merchant text, p_mode text, p_version text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE saved appointment_system.intake_settings%ROWTYPE; spec jsonb; mine appointment_system.provider_payment_accounts%ROWTYPE;
 instant timestamptz:=clock_timestamp(); code text;
BEGIN
 -- 066: the owner's setup (no principal) or the operator.
 IF p_principal IS NOT NULL AND p_principal<>'operator' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid_account'; END IF;
 IF coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' OR coalesce(p_merchant,'') !~ '^[A-Za-z0-9]{1,64}$'
  OR p_mode IS NULL OR p_mode NOT IN ('test','live') OR (p_version IS NOT NULL AND p_version !~ '^[A-Za-z0-9_-]{1,80}$') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid_account'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO saved FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=saved.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb
  OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') entry(item) WHERE entry.item->>'id'=p_provider)
  OR NOT EXISTS(SELECT 1 FROM appointment_system.provider_profiles WHERE provider_id=p_provider) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='provider_unknown'; END IF;
 IF appointment_system.installation_value('environment') IS DISTINCT FROM 'production' AND p_mode<>'test' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='mode_not_allowed'; END IF;
 PERFORM 1 FROM appointment_system.provider_payment_accounts WHERE provider_id=p_provider ORDER BY id FOR UPDATE;
 IF EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts WHERE merchant_id=p_merchant AND provider_id<>p_provider) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='merchant_taken'; END IF;
 IF p_version IS NOT NULL AND EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts WHERE provider_id=p_provider
   AND merchant_id=p_merchant AND mode=p_mode AND credential_version=p_version AND state='retired') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='version_retired'; END IF;
 SELECT * INTO mine FROM appointment_system.provider_payment_accounts WHERE provider_id=p_provider AND state IN ('waiting','active');
 IF FOUND AND p_version IS NOT NULL AND mine.state='active'
  AND (mine.merchant_id,mine.mode,mine.credential_version)=(p_merchant,p_mode,p_version) THEN
  UPDATE appointment_system.provider_payment_accounts SET problem=NULL,problem_at=NULL,next_check_at=NULL,check_attempts=0,
   checked_at=instant WHERE id=mine.id;
  code:='rechecked';
 ELSIF FOUND AND p_version IS NULL AND mine.state='waiting' AND (mine.merchant_id,mine.mode)=(p_merchant,p_mode) THEN
  code:='waiting';
 ELSE
  IF FOUND THEN
   UPDATE appointment_system.provider_payment_accounts SET state='retired',retired_at=instant,problem=NULL,problem_at=NULL,
    next_check_at=NULL WHERE id=mine.id;
  END IF;
  INSERT INTO appointment_system.provider_payment_accounts(provider_id,merchant_id,mode,credential_version,state,connected_at,checked_at)
  VALUES(p_provider,p_merchant,p_mode,p_version,CASE WHEN p_version IS NULL THEN 'waiting' ELSE 'active' END,
   CASE WHEN p_version IS NOT NULL THEN instant END,CASE WHEN p_version IS NOT NULL THEN instant END);
  code:=CASE WHEN p_version IS NULL THEN 'waiting' ELSE 'active' END;
  PERFORM appointment_system.expire_provider_unattempted_holds(p_provider,
   CASE WHEN p_version IS NOT NULL THEN p_merchant END,CASE WHEN p_version IS NOT NULL THEN p_mode END,p_version,instant);
 END IF;
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('code',code,'provider_id',p_provider,'merchant_id',p_merchant,'mode',p_mode,'credential_version',p_version);
END $function$;

-- 4b. configure_provider_payment_account, re-made from its running definition (049:135) as the owner's call of 4a:
-- same signature, owner, grants (owner only), caller check (an owner member) and answers.
CREATE OR REPLACE FUNCTION appointment_system.configure_provider_payment_account(p_provider text, p_merchant text, p_mode text, p_version text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN
  RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required'; END IF;
 -- 066: the rest is the body (4a), with no principal.
 RETURN appointment_system.configure_provider_payment_account_body(NULL,p_provider,p_merchant,p_mode,p_version);
END $function$;

-- 4c. The website's 1.x account as one provider's account (maintenance login only): the merchant, mode and version the
-- website was paid into before the move (intake_settings), recorded through 4a as the operator. Active with a version,
-- waiting without one; a website that never had an account answers `invalid_account` (the body's own refusal). Keys
-- stay outside the database: their values move to BOOKING_RAZORPAY_PROVIDER_<ID> at the move.
CREATE FUNCTION appointment_system.operator_adopt_site_account(p_provider text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE site appointment_system.intake_settings%ROWTYPE;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 SELECT * INTO site FROM appointment_system.intake_settings WHERE singleton;
 RETURN appointment_system.configure_provider_payment_account_body('operator',p_provider,site.merchant_id,site.payment_mode,
  site.credential_version);
END $function$;

-- =====================================================================================================
-- 5. G10 for the move: the stored installation (build map 09 row C-R)
-- =====================================================================================================

-- 5a. configure_installation's checks: from its running definition (041:747, read running at 064), the lines
-- from its first check to the installation id, moved here word for word; it answers the parsed installation id.
-- configure_installation (5b) and operator_replace_installation (5c) both run exactly these checks.
CREATE FUNCTION appointment_system.configure_installation_checks(p_manifest jsonb, p_business jsonb, p_enabled boolean)
 RETURNS uuid
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE contact jsonb; labels text[]:=ARRAY[]::text[]; destination record; identifier uuid;
BEGIN
 IF p_business->'version'='3'::jsonb AND NOT appointment_system.has_shown_provider(p_business)
  AND appointment_system.settings_providers_valid(p_business) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='no provider active and shown'; END IF;
 IF p_enabled IS NULL OR NOT appointment_system.exact_keys(p_manifest-ARRAY['resource_notifications','schedule_management','public_contacts','resource_calendars'],ARRAY[
  'version','installation_id','project_id','label','environment','origin','aliases','database_targets',
  'owners','sender','providers','worker','surfaces'])
  OR p_manifest->'version' IS DISTINCT FROM '1'::jsonb
  OR coalesce(p_manifest->>'project_id','') !~ '^[a-z0-9][a-z0-9-]{0,79}$'
  OR coalesce(p_manifest->>'environment','') NOT IN ('development','test','production')
  OR coalesce(p_manifest->>'origin','') !~ '^https?://[a-z0-9.-]+(:[0-9]+)?$'
  OR NOT appointment_system.validate_business(p_business)
  OR NOT appointment_system.resource_calendar_map_valid(p_manifest,p_business)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid installation settings'; END IF;
 IF p_manifest ? 'public_contacts' THEN
  IF jsonb_typeof(p_manifest->'public_contacts') IS DISTINCT FROM 'array' OR jsonb_array_length(p_manifest->'public_contacts') NOT BETWEEN 1 AND 10 THEN
   RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid public contacts'; END IF;
  FOR contact IN SELECT value FROM jsonb_array_elements(p_manifest->'public_contacts') LOOP
   IF NOT appointment_system.exact_keys(contact,ARRAY['label','phone']) OR jsonb_typeof(contact->'label') IS DISTINCT FROM 'string'
    OR length(btrim(contact->>'label')) NOT BETWEEN 1 AND 100 OR contact->>'label' ~ '[[:cntrl:]]' OR contact->>'label'=ANY(labels)
    OR jsonb_typeof(contact->'phone') IS DISTINCT FROM 'string' OR contact->>'phone' !~ '^\+[1-9][0-9]{6,14}$' THEN
    RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid public contacts'; END IF;
   labels:=array_append(labels,contact->>'label');
  END LOOP;
 END IF;
 IF p_manifest ? 'resource_notifications' THEN
  IF jsonb_typeof(p_manifest->'resource_notifications') IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_each(p_manifest->'resource_notifications'))>100 THEN
   RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid resource notifications'; END IF;
  FOR destination IN SELECT key,value FROM jsonb_each(p_manifest->'resource_notifications') LOOP
   IF destination.key !~ '^[a-z0-9][a-z0-9-]{0,79}$' OR jsonb_typeof(destination.value) IS DISTINCT FROM 'string'
    OR length(destination.value#>>'{}') NOT BETWEEN 3 AND 254
    OR destination.value#>>'{}' IS DISTINCT FROM lower(destination.value#>>'{}')
    OR destination.value#>>'{}' !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$' THEN
    RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid resource notifications'; END IF;
  END LOOP;
 END IF;
 IF p_manifest ? 'schedule_management' AND p_manifest->'schedule_management' NOT IN ('["agency"]'::jsonb,'["client"]'::jsonb,'["client","agency"]'::jsonb,'["agency","client"]'::jsonb) THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid schedule management'; END IF;
 BEGIN identifier:=(p_manifest->>'installation_id')::uuid;
 EXCEPTION WHEN invalid_text_representation THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid installation identity';
 END;
 IF identifier IS NULL OR identifier::text IS DISTINCT FROM p_manifest->>'installation_id'
  OR identifier='00000000-0000-0000-0000-000000000000'::uuid
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid installation identity'; END IF;
 RETURN identifier;
END $function$;

-- 5b. configure_installation, re-made from its running definition (041:747) with only the change marked "066": its
-- checks are 5a's (the same order, the same refusals); everything after them is the running text.
CREATE OR REPLACE FUNCTION appointment_system.configure_installation(p_manifest jsonb, p_business jsonb, p_enabled boolean)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE identifier uuid; old appointment_system.installation%ROWTYPE; digest text;
BEGIN
 -- 066: the checks (5a).
 identifier:=appointment_system.configure_installation_checks(p_manifest,p_business,p_enabled);
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO old FROM appointment_system.installation WHERE singleton FOR UPDATE;
 IF FOUND AND (old.installation_id IS DISTINCT FROM identifier
  OR old.specification IS DISTINCT FROM p_manifest)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='installation identity cannot be replaced'; END IF;
 IF p_business->'version' IS DISTINCT FROM '3'::jsonb AND appointment_system.current_business()->'version'='3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 INSERT INTO appointment_system.installation(installation_id,project_id,environment,specification)
 VALUES(identifier,p_manifest->>'project_id',p_manifest->>'environment',p_manifest)
 ON CONFLICT(singleton) DO NOTHING;
 digest:=appointment_system.settings_digest(p_business);
 INSERT INTO appointment_system.booking_policies(version,specification) VALUES(digest,p_business)
 ON CONFLICT(version) DO NOTHING;
 INSERT INTO appointment_system.intake_settings(policy_version,public_open,schedule_browsing_open)
 VALUES(digest,false,true) ON CONFLICT(singleton) DO NOTHING;
 -- Only the document that became current owns rows; a repeat run keeps what she saved.
 IF p_business->'version'='3'::jsonb AND (SELECT policy_version FROM appointment_system.intake_settings WHERE singleton)=digest THEN
  INSERT INTO appointment_system.provider_profiles(provider_id,updated_by)
  SELECT item->>'id','installation' FROM jsonb_array_elements(p_business->'providers') item
  ON CONFLICT(provider_id) DO NOTHING;
 END IF;
 -- Bootstrap respects a pre-existing switch and never reactivates a restored installation.
 INSERT INTO appointment_system.control_product_state
  (singleton,project,environment,origin,enabled,requested_enabled,restore_generation,generation_sequence,revision,activation_epoch,updated_at,provenance)
 VALUES(true,p_manifest->>'project_id',p_manifest->>'environment',p_manifest->>'origin',
  p_enabled,p_enabled,gen_random_uuid(),1,1,gen_random_uuid(),clock_timestamp(),'existing_service') ON CONFLICT(singleton) DO NOTHING;
 -- S16, last (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('installation_id',identifier,'policy_version',digest);
END $function$;

-- 5c. The move's stored installation (maintenance login only; build map 09 row C-R): the move tool's step 6 replaces the
-- installation the 1.x website stored with the converted one, as the operator, only when: `p_new` passes 5a's checks
-- against the saved settings document; the stored copy is exactly `p_old`; booking is closed; the identity (installation
-- id, origin, environment) is the same; and the private calendar map is the same (configure_resource_calendars is its
-- one writer). The same replacement again (the stored copy is already `p_new`) answers `replaced: false`. Refusals
-- reuse configure_installation's and configure_resource_calendars' (042).
CREATE FUNCTION appointment_system.operator_replace_installation(p_old jsonb, p_new jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE identifier uuid; saved appointment_system.installation%ROWTYPE; product appointment_system.control_product_state%ROWTYPE;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 identifier:=appointment_system.configure_installation_checks(p_new,appointment_system.current_business(),true);
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO saved FROM appointment_system.installation WHERE singleton FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='installation is missing';END IF;
 SELECT * INTO product FROM appointment_system.control_product_state WHERE singleton FOR UPDATE;
 IF NOT FOUND OR product.enabled OR product.requested_enabled THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='booking must be closed';END IF;
 IF saved.specification=p_new THEN
  RETURN jsonb_build_object('installation_id',saved.installation_id,'replaced',false); END IF;
 IF saved.specification IS DISTINCT FROM p_old THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='installation changed';END IF;
 IF saved.installation_id IS DISTINCT FROM identifier OR saved.specification->'origin' IS DISTINCT FROM p_new->'origin'
  OR saved.environment IS DISTINCT FROM p_new->>'environment' THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='installation identity cannot be replaced'; END IF;
 IF saved.specification->'resource_calendars' IS DISTINCT FROM p_new->'resource_calendars' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='calendar mappings must match existing resources and preserve saved owners';END IF;
 UPDATE appointment_system.installation SET specification=p_new,project_id=p_new->>'project_id' WHERE singleton;
 -- S16, last (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('installation_id',saved.installation_id,'replaced',true);
END $function$;

-- =====================================================================================================
-- 6. Grants: every new function closed to PUBLIC (re-made functions keep their own grants); the maintenance login
-- calls the four operator functions; the bodies and the rule are owner-only helpers.
-- =====================================================================================================
REVOKE ALL ON FUNCTION appointment_system.settings_default_allowed(jsonb),
 appointment_system.company_save_settings_body(text,text,text,uuid,bigint,jsonb,text),
 appointment_system.save_provider_profile_body(text,text,text,uuid,text,bigint,jsonb,text),
 appointment_system.configure_provider_payment_account_body(text,text,text,text,text),
 appointment_system.operator_save_settings(uuid,jsonb,text),
 appointment_system.operator_save_profile(uuid,text,jsonb,text),
 appointment_system.operator_save_pack(jsonb,text),
 appointment_system.operator_adopt_site_account(text),
 appointment_system.configure_installation_checks(jsonb,jsonb,boolean),
 appointment_system.operator_replace_installation(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.operator_save_settings(uuid,jsonb,text),
 appointment_system.operator_save_profile(uuid,text,jsonb,text),
 appointment_system.operator_save_pack(jsonb,text),
 appointment_system.operator_adopt_site_account(text),
 appointment_system.operator_replace_installation(jsonb,jsonb) TO appointment_system_maintenance_access;
RESET ROLE;
