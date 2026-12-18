-- Chunk 03, lane M (its plan, section 5; build
-- map 09 ruling T-R): the public read kept under 120,000 bytes on every save of the documents it is drawn from, the format 3
-- booking-policy answer carrying only the read's booking part, and booking numbers for the open 1.x bookings at the move.
-- In one migration:
--   1. json_compact_bytes: a JSON value's size as the light read sends it (`public_read.py`: compact separators, UTF-8);
--   2. public_read_largest_bytes: the largest read (with its `revision` member) that a settings document and the provider
--      rows can produce under ANY readiness: the read itself from `public_read_body` (042, the one source) with the booking
--      switch and the email readiness at their larger forms, plus the most the remaining readiness can still add (each
--      person's booking route, each service's promise and kinds, the message channels), each counted from the read itself;
--   3. public_read_size (the measure) and public_read_size_guard (the hook, build map section 7.1): the saved document and
--      the rows as they stand inside the saving transaction, refused with P0422 `read too large` (the plug's
--      `read_too_large`) above 120,000 bytes. Called by every writer of the
--      documents: company_save_settings_body (V, 072), save_provider_profile_body (S, 070), configure_installation (V,
--      072) and initialize_provider_profiles (re-made here). Every other writer of the read's inputs changes readiness
--      only (the switch, the mail connection, message connections and packs, Google grants and calendars, payment
--      accounts, the installation): it moves the read within the bound of item 2, so it cannot pass the limit;
--   4. entry_public_policy_v3 (last made in 065) answers `read` as the read's booking part: the read without exactly the
--      two members public_catalogue_members (067) adds, `site_catalogue` and `reviews` (only server-drawn pages show
--      those, from the read itself; RD-63 refined by T-R), with the whole read's `revision`;
--   5. bookings_format_3_facts (052) re-made (added NOT VALID, then validated: the lighter lock inside the move's one
--      transaction): a booking of settings version 1 or 2 may hold a booking number (only a number: its language and
--      receipt number stay NULL); booking_facts_guard (052) re-made to allow exactly one change of the
--      fixed facts: NULL to a number, by the operator's numbering below, on a version 1 or 2 booking;
--   6. operator_number_open_bookings: the move's step 6 (`tools/install/move.py`), inside its one maintenance transaction
--      after the settings save: every open 1.x booking (held, in payment review or confirmed, still to start) gets a number from
--      new_booking_number (052), once; a repeat numbers nothing twice. Nothing is sent and no job is queued.
-- Re-made functions copy their running definitions (after 068) with only the named change. No timer, schedule or
-- request-limit scope is added. Lock order (unchanged): 83124/5, the caller check, 83124/4, then the rows.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- 1. The size the light read sends: `json.dumps(..., ensure_ascii=False, separators=(',', ':'))` in UTF-8. PostgreSQL's
-- text form writes the same strings, numbers and escapes with one space after every member's colon and after every
-- separating comma, so those spaces are taken off: 2k-1 for an object of k members, n-1 for an array of n items.
CREATE FUNCTION appointment_system.json_compact_bytes(p_value jsonb) RETURNS integer
LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT octet_length(p_value::text)-coalesce((SELECT sum(CASE jsonb_typeof(v)
   WHEN 'object' THEN greatest(2*(SELECT count(*) FROM jsonb_object_keys(v))-1,0)
   WHEN 'array' THEN greatest(jsonb_array_length(v)-1,0) ELSE 0 END)
  FROM jsonb_path_query(p_value,'strict $.**') v),0)::integer
$$;

-- 2. The largest read these documents allow. `public_read_body` with the switch on and email ready, then what readiness
-- can still change, each read off that very read (bytes in the compact form):
--   - `site.booking` true may turn false (+1);
--   - a kind's `channels` can at most become its `message_channels` (the same rule without the connections' readiness);
--   - a person shown bookable may stop being so (+1 for `false`, and her cancellation may become the 28-byte "talk"
--     rule; her payment and her direct note only shrink to null); a person not shown bookable may become so (+4 for her
--     payment's word, plus her direct note for a direct route or her own cancellation rule above the 28 bytes for an
--     online route);
--   - a service without a promise may gain its 64-character digest (+62 over null); a kind shown bookable may turn false
--     (+1).
CREATE FUNCTION appointment_system.public_read_largest_bytes(p_spec jsonb,p_profiles jsonb) RETURNS integer
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 WITH r AS (SELECT appointment_system.public_read_body(p_spec,true,p_profiles,true) AS body),
 person AS (SELECT p,(SELECT item FROM jsonb_array_elements(p_spec->'providers') item WHERE item->'id'=p->'id') AS sp
  FROM r CROSS JOIN LATERAL jsonb_array_elements(r.body->'providers') p)
 SELECT appointment_system.json_compact_bytes(r.body)
  -- ,"revision":"<64 hex>": the member the light read and the policy add.
  +78
  +CASE WHEN r.body#>'{site,booking}'='true'::jsonb THEN 1 ELSE 0 END
  +(SELECT coalesce(sum(appointment_system.json_compact_bytes(r.body#>ARRAY['site','message_channels',k])
    -appointment_system.json_compact_bytes(r.body#>ARRAY['site','channels',k])),0)::integer
    FROM unnest(ARRAY['booking_confirmation','booking_changed','enquiry_received']) k)
  +coalesce((SELECT sum(CASE WHEN p->'booking'='true'::jsonb
     THEN 1+greatest(0,28-appointment_system.json_compact_bytes(p->'cancellation'))
     ELSE 4+CASE appointment_system.public_read_payment(p_spec,sp)
      WHEN 'direct' THEN greatest(0,coalesce(appointment_system.json_compact_bytes(sp#>'{payment,direct_note}'),4)-4)
      ELSE greatest(0,coalesce(appointment_system.json_compact_bytes(sp->'cancellation'),28)-28) END END
    +(SELECT coalesce(sum(CASE WHEN s->'promise'='null'::jsonb THEN 62 ELSE 0 END
       +(SELECT count(*) FROM jsonb_array_elements(CASE WHEN jsonb_typeof(s->'meetings')='array' THEN s->'meetings'
          ELSE '[]'::jsonb END) m WHERE m->'bookable'='true'::jsonb)),0)
      FROM jsonb_array_elements(p->'services') s)) FROM person),0)::integer
 FROM r
$$;

-- 3. The hook. The saved document and her rows exactly as `public_read_document` (042) gathers them, read inside the
-- caller's transaction after its writes; a document that is not format 3 has no read (NULL). public_read_size answers
-- the bound; the hook refuses above the limit and answers nothing (the interface of build map section 7.1).
CREATE FUNCTION appointment_system.public_read_size() RETURNS integer
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p.specification->'version'='3'::jsonb THEN appointment_system.public_read_largest_bytes(p.specification,
  (SELECT coalesce(jsonb_object_agg(r.provider_id,jsonb_build_object('hours',r.hours,'contact_hours',r.contact_hours,
    'contact',r.contact,'answering_phone',r.answering_phone)),'{}'::jsonb) FROM appointment_system.provider_profiles r)) END
 FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version
 WHERE s.singleton
$$;

CREATE FUNCTION appointment_system.public_read_size_guard() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF appointment_system.public_read_size()>120000 THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='read too large'; END IF;
END $$;

-- 4. Source: entry_public_policy_v3 as running after 068 (made in 065). Changed: `read` is the read without
-- `site_catalogue` and `reviews`, with the whole read's revision (the one `/api/public-read` answers).
CREATE OR REPLACE FUNCTION appointment_system.entry_public_policy_v3() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE saved appointment_system.intake_settings%ROWTYPE; spec jsonb;
BEGIN
 PERFORM appointment_system.control_admission(NULL);
 SELECT * INTO saved FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=saved.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 RETURN jsonb_build_object('settings_version',3,'server_now',clock_timestamp(),'schedule_browsing_open',saved.schedule_browsing_open,
  'booking_verification_policy_hash',appointment_system.verification_policy(spec),
  'required_contacts',spec->'required_contacts','booking_verification',spec->'booking_verification')
  ||(SELECT jsonb_build_object('read',(r.body-'site_catalogue'-'reviews')
     ||jsonb_build_object('revision',appointment_system.settings_digest(r.body)))
     FROM (SELECT appointment_system.public_read_document() AS body) r);
END $$;

-- Source: initialize_provider_profiles as running after 068 (made in 057). Changed: the hook before the read's refresh.
CREATE OR REPLACE FUNCTION appointment_system.initialize_provider_profiles(p_profiles jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE config appointment_system.intake_settings%ROWTYPE; spec jsonb; ids text[]; provider text;
 saved appointment_system.provider_profiles%ROWTYPE; present jsonb; wanted jsonb; actor text; filled integer:=0;
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER')
  OR EXISTS(SELECT 1 FROM appointment_system.caller_logins WHERE login_role=session_user) THEN
  RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required'; END IF;
 IF jsonb_typeof(p_profiles) IS DISTINCT FROM 'object' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 PERFORM pg_advisory_xact_lock(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=config.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 SELECT coalesce(array_agg(item->>'id'),ARRAY[]::text[]) INTO ids FROM jsonb_array_elements(spec->'providers') item;
 -- Exactly her ids (both sides hold unique ids): as many keys as providers, and no key that is not one.
 IF (SELECT count(*) FROM jsonb_object_keys(p_profiles))<>cardinality(ids)
  OR EXISTS(SELECT 1 FROM jsonb_object_keys(p_profiles) k WHERE NOT k=ANY(ids))
  OR EXISTS(SELECT 1 FROM jsonb_each(p_profiles) entry WHERE appointment_system.provider_profile_valid(entry.value) IS DISTINCT FROM true) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 PERFORM 1 FROM appointment_system.provider_profiles WHERE provider_id=ANY(ids) ORDER BY provider_id FOR UPDATE;
 IF (SELECT count(*) FROM appointment_system.provider_profiles WHERE provider_id=ANY(ids))<>cardinality(ids) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 -- First every row is judged, then any is written: one row saved with other content refuses them all.
 FOR provider IN SELECT x FROM unnest(ids) x ORDER BY x LOOP
  SELECT * INTO saved FROM appointment_system.provider_profiles WHERE provider_id=provider;
  present:=jsonb_build_object('hours',saved.hours,'contact_hours',saved.contact_hours,'contact',saved.contact,
   'answering_phone',saved.answering_phone);
  IF present IS DISTINCT FROM p_profiles->provider AND NOT (saved.revision=1 AND saved.updated_by='installation'
   AND NOT EXISTS(SELECT 1 FROM appointment_system.provider_profile_actions WHERE provider_id=provider)) THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider profile changed'; END IF;
 END LOOP;
 actor:='setup:'||encode(sha256(convert_to(session_user::text,'UTF8')),'hex');
 FOR provider IN SELECT x FROM unnest(ids) x ORDER BY x LOOP
  SELECT * INTO saved FROM appointment_system.provider_profiles WHERE provider_id=provider;
  present:=jsonb_build_object('hours',saved.hours,'contact_hours',saved.contact_hours,'contact',saved.contact,
   'answering_phone',saved.answering_phone);
  wanted:=p_profiles->provider;
  CONTINUE WHEN present IS NOT DISTINCT FROM wanted;
  -- Only a never-saved row reaches here (judged above). Her completeness rule of the company save (041:639-642)
  -- cannot refuse: a never-saved row is never complete (no hours, no shown line), so it is not repeated.
  UPDATE appointment_system.provider_profiles SET revision=revision+1,hours=wanted->'hours',contact_hours=wanted->'contact_hours',
   contact=wanted->'contact',answering_phone=(wanted->>'answering_phone')::boolean,updated_by=actor,updated_at=clock_timestamp()
  WHERE provider_id=provider;
  INSERT INTO appointment_system.provider_profile_actions(operation_id,provider_id,actor,expected_revision,revision,before,after,reason)
  VALUES(gen_random_uuid(),provider,actor,saved.revision,saved.revision+1,present,wanted,'initial set-up');
  filled:=filled+1;
 END LOOP;
 -- S16, last: public_read_state after intake_settings and her rows (migration 042), only when a row changed; the read's
 -- size first (069).
 IF filled>0 THEN
  PERFORM appointment_system.public_read_size_guard();
  PERFORM appointment_system.refresh_public_read();
 END IF;
 RETURN jsonb_build_object('status',CASE WHEN filled>0 THEN 'initialized' ELSE 'existing' END,'providers',cardinality(ids));
END $$;

-- 5. Source: the constraint as 052 made it. Changed: a version 1 or 2 booking may hold a number (only a number).
-- Every saved row passes (no version 1 or 2 booking has a number before this migration). Added NOT VALID, then validated
-- in its own statement, which scans the rows under a lighter lock (SHARE UPDATE EXCLUSIVE; build map section 14 item 9).
ALTER TABLE appointment_system.bookings DROP CONSTRAINT bookings_format_3_facts;
ALTER TABLE appointment_system.bookings ADD CONSTRAINT bookings_format_3_facts CHECK(
 CASE WHEN service_snapshot->'settings_version'='3'::jsonb THEN booking_number IS NOT NULL AND language IS NOT NULL
  ELSE language IS NULL AND receipt_number IS NULL END) NOT VALID;
ALTER TABLE appointment_system.bookings VALIDATE CONSTRAINT bookings_format_3_facts;

-- Source: booking_facts_guard as running after 068 (made in 052). Changed: the one allowed change of the fixed facts,
-- NULL to a number on a version 1 or 2 booking, only while operator_number_open_bookings has marked its transaction
-- and only for the maintenance login (the operator); everything else stays fixed for ever.
CREATE OR REPLACE FUNCTION appointment_system.booking_facts_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE prefix text; year text; counter integer;
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.receipt_number IS NOT NULL THEN
   RAISE EXCEPTION 'a receipt number is given only when its payment is accepted' USING ERRCODE='23514'; END IF;
  RETURN NEW;
 END IF;
 IF NEW.booking_number IS DISTINCT FROM OLD.booking_number OR NEW.language IS DISTINCT FROM OLD.language
  OR NEW.receipt_number IS DISTINCT FROM OLD.receipt_number THEN
  IF NOT (OLD.booking_number IS NULL AND NEW.booking_number IS NOT NULL
    AND NEW.language IS NOT DISTINCT FROM OLD.language AND NEW.receipt_number IS NOT DISTINCT FROM OLD.receipt_number
    AND OLD.service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb
    AND NEW.service_snapshot IS NOT DISTINCT FROM OLD.service_snapshot
    AND coalesce(current_setting('appointment_system.numbering_open_bookings',true),'')='on') THEN
   RAISE EXCEPTION 'immutable booking number, language and receipt number' USING ERRCODE='23514'; END IF;
  PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 END IF;
 IF OLD.receipt_number IS NULL AND NEW.state='confirmed' AND OLD.state IS DISTINCT FROM 'confirmed'
  AND NEW.payment_method='online' AND NEW.service_snapshot->'settings_version'='3'::jsonb THEN
  prefix:=NEW.service_snapshot#>>'{seller,receipt_prefix}';
  IF prefix ~ '^[A-Z]{1,4}$' THEN
   year:=appointment_system.receipt_financial_year(now());
   INSERT INTO appointment_system.receipt_counters AS c(provider_id,financial_year,last_number) VALUES(NEW.resource_id,year,1)
   ON CONFLICT(provider_id,financial_year) DO UPDATE SET last_number=c.last_number+1 RETURNING c.last_number INTO counter;
   NEW.receipt_number:=prefix||'/'||year||'/'||lpad(counter::text,greatest(4,length(counter::text)),'0');
  END IF;
 END IF;
 RETURN NEW;
END $$;

-- 6. The move's numbering (step 6, its last statement, in the same maintenance transaction). Open: held, in payment
-- review (it can still be confirmed) or confirmed, and still to start (build map section 14 item 8). In start order, each number drawn by new_booking_number (its candidate lock and its
-- check against every saved number). The mark lives only inside this call. Answers how many were numbered.
CREATE FUNCTION appointment_system.operator_number_open_bookings() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE item uuid; numbered integer:=0;
BEGIN
 PERFORM pg_advisory_xact_lock(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 PERFORM pg_advisory_xact_lock(83124,4);
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='settings not converted'; END IF;
 PERFORM set_config('appointment_system.numbering_open_bookings','on',true);
 FOR item IN SELECT id FROM appointment_system.bookings
  WHERE booking_number IS NULL AND service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb
   AND state IN ('held','payment_review','confirmed') AND starts_at>clock_timestamp()
  ORDER BY starts_at,id FOR UPDATE LOOP
  UPDATE appointment_system.bookings SET booking_number=appointment_system.new_booking_number() WHERE id=item;
  numbered:=numbered+1;
 END LOOP;
 PERFORM set_config('appointment_system.numbering_open_bookings','',true);
 RETURN jsonb_build_object('numbered',numbered);
END $$;

-- Reach: the numbering is the maintenance login's (the operator's) only; the helpers and the hook are called by the
-- owner's own functions and reach no login.
REVOKE ALL ON FUNCTION appointment_system.json_compact_bytes(jsonb),appointment_system.public_read_largest_bytes(jsonb,jsonb),
 appointment_system.public_read_size(),appointment_system.public_read_size_guard(),appointment_system.operator_number_open_bookings() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.operator_number_open_bookings() TO appointment_system_maintenance_access;
RESET ROLE;
