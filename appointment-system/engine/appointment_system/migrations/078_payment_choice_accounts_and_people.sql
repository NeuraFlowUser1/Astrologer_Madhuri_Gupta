-- Chunk 04, lane P (plan `chunk-04-every-websites-needs.md` sections 4 A1-A3 and 8 B4; build map 11 sections 5 and 8,
-- exact; decisions RD-88, RD-89, RD-90 and RD-79): paying and booking requests.
--
--   1. The visitor's choice of route (A1, RD-88). A person who offers both routes (077's `public_read_routes`) is booked
--      on the route the request names (`payment`); with one route offered nothing is asked and the request may name
--      none. A named route that is not offered is refused (`option_unavailable`), none named while two are offered is
--      `payment_choice_required`, and the promise checked is the chosen route's (077's `booking_promise_route`), so a
--      direct choice is guarded by the phone code or Turnstile exactly as every direct booking.
--   2. No per-number limit on pay-at-the-visit bookings (A2, RD-89): the count, the lock on the visitor's number and the
--      answer `direct_limit_reached` leave the checkout and the staff contact correction; `direct_open_limit` is dropped.
--   3. One payment account for several people of a website (A3, RD-90): every account function that takes a person's id
--      also takes `*`, the website's account (076's `holder`); the checkout uses the account that serves her (her own,
--      or the website's), and the payment re-check finds a marked website account while a person on it is paid online.
--      Receipt numbers per receipt prefix are 076's (booking_facts_guard, S-1).
--   4. The booker's name, the relation, the patient's age and the guardian (B4, RD-79): checked and stored by the
--      checkout; never in a Google Sheets row (the D-104 guard extended).
--   5. A contact correction raises the booking's `link_epoch` (for lane K's private link, RD-92).
--
-- Every function is re-made from its running definition with only the changes named in its comments ("078"). No new
-- function and no new grant: re-made functions keep their owner and grants (CREATE OR REPLACE). Lock order unchanged,
-- less one lock (the visitor's number). No timer, schedule or request-limit scope is added.
SET LOCAL ROLE appointment_system_owner;

-- 1. The format 3 checkout: A1 (the route), A2 (no count), A3 (her account by holder) and B4 (the booker).
-- Re-made from its running definition (065_format_3_meeting_kinds.sql).
CREATE OR REPLACE FUNCTION appointment_system.entry_reserve_checkout_v3(p_context uuid, p_request uuid, p_receipt text, p_fingerprint text, p_input jsonb, p_expected jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE ctx appointment_system.checkout_contexts%ROWTYPE; admission appointment_system.checkout_admissions%ROWTYPE;
 settings appointment_system.intake_settings%ROWTYPE; spec jsonb; service jsonb; provider text; promised jsonb; terms jsonb;
 instant timestamptz:=clock_timestamp(); starts timestamptz; local_day date; offer record; identifier uuid; existing_id uuid;
 reason text; answer jsonb; quantity integer; whom text; preparation jsonb;
 grant_row appointment_system.booking_verification_grants%ROWTYPE;
 her_account appointment_system.provider_payment_accounts%ROWTYPE; her_route text; her_note jsonb; visitor_phone text; listed boolean;
 phone_check text; phone_row appointment_system.phone_code_grants%ROWTYPE; number text; kinds jsonb; chosen text;
 her_item jsonb; her_holder text; routes text[]; minor boolean:=false;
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
 -- 078: the members 078 reads (the route and the booker's) count only when they hold a value.
 p_input:=p_input-ARRAY(SELECT e.key FROM jsonb_each(p_input) e WHERE e.value='null'::jsonb
  AND e.key IN ('payment','booker_name','relation','age_years','guardian'));
 -- 3. The request's shape: a page from before the move to format 3 is told to refresh. The page's
 -- language (session 3.4) is one of the document's.
 IF p_input ? 'quote_version' OR p_input ? 'payment_method' THEN reason:='upgrade_required';
 ELSIF jsonb_typeof(p_input->'promise') IS DISTINCT FROM 'string' OR p_input->>'promise' !~ '^[a-f0-9]{64}$'
  OR jsonb_typeof(p_input->'booking_for') IS DISTINCT FROM 'string' OR p_input->>'booking_for' NOT IN ('self','other')
  OR NOT appointment_system.bounded_integer(p_input->'normalization_version',3,3)
  OR appointment_system.booking_language(spec,p_input) IS NULL
 THEN reason:='invalid_details';
 ELSIF p_input ? 'meeting' AND (jsonb_typeof(p_input->'meeting') IS DISTINCT FROM 'string'
  OR p_input->>'meeting' NOT IN ('google_meet','phone','in_person')) THEN reason:='invalid_request';
 -- 078 (A1): the visitor's route, when named, is one of the two words.
 ELSIF p_input ? 'payment' AND (jsonb_typeof(p_input->'payment') IS DISTINCT FROM 'string'
  OR p_input->>'payment' NOT IN ('online','direct')) THEN reason:='invalid_request';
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
   -- 078 (A3): the account that serves her: her own, or the website's (holder '*', 076).
   her_item:=(SELECT entry.item FROM jsonb_array_elements(spec->'providers') entry(item) WHERE entry.item->>'id'=provider);
   her_holder:=coalesce(appointment_system.payment_holder(her_item),provider);
   SELECT * INTO her_account FROM appointment_system.provider_payment_accounts
   WHERE holder=her_holder AND state IN ('waiting','active') FOR SHARE;
  END IF;
 END IF;
 -- 5. The promise (S18). NULL covers every switch: hers, the site's payment, the service, her hours.
 -- A direct promise carries the owner's code switch (054), so a flip answers promise_changed here.
 -- 078 (A1): the route. The offered routes are the read's (077); a named route must be offered (option_unavailable),
 -- none named needs exactly one offered (two: payment_choice_required), and the promise is the chosen route's.
 IF reason IS NULL THEN
  routes:=coalesce(appointment_system.public_read_routes(spec,her_item),ARRAY[]::text[]);
  IF p_input ? 'payment' THEN
   her_route:=p_input->>'payment';
   IF cardinality(routes)>0 AND NOT her_route=ANY(routes) THEN reason:='option_unavailable'; END IF;
  ELSIF cardinality(routes)>1 THEN reason:='payment_choice_required';
  ELSE her_route:=routes[1];
  END IF;
 END IF;
 IF reason IS NULL THEN
  promised:=CASE WHEN her_route IS NOT NULL THEN appointment_system.booking_promise_route(provider,service->>'id',her_route) END;
  IF promised IS NULL THEN reason:='service_unavailable';
  ELSIF appointment_system.settings_digest(promised) IS DISTINCT FROM p_input->>'promise' THEN
   reason:='promise_changed';
   answer:=jsonb_build_object('code',reason,'promise',promised,'promise_digest',appointment_system.settings_digest(promised));
  END IF;
 END IF;
 -- 5b. The meeting kind (G1): the service's kinds (its `meetings`, else the website's meeting). Several: the body
 -- names one of them; one: the body names none. The chosen kind must be bookable now (her calendar for a Meet).
 IF reason IS NULL THEN
  kinds:=appointment_system.service_meetings(spec,service);
  IF jsonb_array_length(kinds)>1 AND NOT p_input ? 'meeting' THEN reason:='meeting_required';
  ELSIF p_input ? 'meeting' AND (jsonb_array_length(kinds)=1 OR NOT kinds @> jsonb_build_array(p_input->'meeting')) THEN
   reason:='invalid_request';
  ELSE
   chosen:=coalesce(p_input->>'meeting',kinds->>0);
   IF NOT appointment_system.meeting_ready(provider,chosen) THEN reason:='meeting_unavailable'; END IF;
  END IF;
 END IF;
 -- 6. Her route (session 3.2), from the recomputed promise: since 078 the route the visitor chose, or the one offered.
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
    WHERE ready.item=jsonb_build_object('provider_id',her_holder,'merchant_id',her_account.merchant_id,'mode',her_account.mode,
     'credential_version',her_account.credential_version));
   IF her_account.state IS DISTINCT FROM 'active' OR her_account.credential_version IS NULL OR her_account.problem IS NOT NULL
    OR NOT coalesce(her_account.mode='test' OR appointment_system.installation_value('environment')='production',false) OR NOT listed THEN
    reason:='payment_not_configured';
    answer:=jsonb_build_object('code',reason,'provider_id',her_holder)||CASE WHEN her_account.state='active' AND her_account.problem IS NULL AND NOT listed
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
  -- 078 (B4): the booker's name and relation only for someone else; the age only while the website asks it. Under
  -- `ages.adult_from` the booking is for someone else, by a named booker who agrees as the parent or guardian.
  ELSIF (p_input ? 'booker_name' AND (whom<>'other' OR jsonb_typeof(p_input->'booker_name') IS DISTINCT FROM 'string'
    OR coalesce(length(btrim(p_input->>'booker_name')),0) NOT BETWEEN 2 AND 100
    OR p_input->>'booker_name' ~ '[\u0001-\u001F\u007F-\u009F]'))
   OR (p_input ? 'relation' AND (whom<>'other' OR jsonb_typeof(p_input->'relation') IS DISTINCT FROM 'string'
    OR p_input->>'relation' NOT IN ('parent','child','spouse','sibling','other_family','friend','ward')))
   OR (p_input ? 'guardian' AND p_input->'guardian' IS DISTINCT FROM 'true'::jsonb) THEN reason:='invalid_details';
  ELSIF (p_input ? 'age_years' OR p_input ? 'guardian') AND spec#>'{ages,asked}' IS DISTINCT FROM 'true'::jsonb THEN
   reason:='option_unavailable';
  ELSIF spec#>'{ages,asked}'='true'::jsonb AND NOT appointment_system.bounded_integer(p_input->'age_years',0,120) THEN
   reason:='invalid_details';
   answer:=jsonb_build_object('code',reason,'fields',jsonb_build_array('age_years'));
  ELSE
   minor:=spec#>'{ages,asked}'='true'::jsonb AND (p_input->>'age_years')::integer<(spec#>>'{ages,adult_from}')::integer;
   IF minor AND (whom<>'other' OR p_input->'guardian' IS DISTINCT FROM 'true'::jsonb OR NOT p_input ? 'booker_name') THEN
    reason:='guardian_required';
   ELSIF p_input ? 'guardian' AND whom<>'other' THEN reason:='invalid_details';
   END IF;
  END IF;
 END IF;
 -- 8. The terms. The guard comes before any cast, so a bad value never raises past the admission.
 IF reason IS NULL THEN
  IF NOT appointment_system.bounded_integer(coalesce(p_input->'questions','1'::jsonb),1,10) THEN reason:='invalid_details';
  ELSE
   quantity:=coalesce((p_input->>'questions')::integer,1);
   terms:=appointment_system.booking_terms_v3(spec,service,quantity,promised)||appointment_system.service_meeting_terms(spec,service,chosen);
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
 -- 11. Email verification, as 038 (only while the website's settings switch it on).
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
 -- 12. Capacity, as 038, on her own claims. 078 (A2): no lock on the visitor's number; nothing counts its bookings.
 PERFORM appointment_system.lock_capacity_window(offer.occupied_start,offer.occupied_end);
 instant:=clock_timestamp();
 -- Her own notice (session 3.1, D-100): the same effective value the offer above was found with.
 IF offer.starts_at<instant+make_interval(mins=>(appointment_system.provider_timing(spec,provider)->>'notice_minutes')::integer) THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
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
 -- 078 (B4): the booker's name, the relation, the age, and for a child the instant the guardian agreed.
 identifier:=gen_random_uuid();
 number:=appointment_system.new_booking_number();
 BEGIN
  INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,
   amount_paise,currency,starts_at,ends_at,practice_timezone,full_name,email,phone,preparation,
   hold_expires_at,receipt_expires_at,created_at,original_starts_at,activation_epoch,receipt_format,receipt_key_id,
   resource_id,payment_method,booking_for,booking_number,language,booker_name,relation,age_years,guardian_at)
  VALUES(identifier,p_request,p_context,CASE WHEN her_route='direct' THEN 'confirmed' ELSE 'held' END,service->>'id',settings.policy_version,
   CASE WHEN her_route='direct' THEN terms||jsonb_build_object('direct_note',her_note) ELSE terms END,
   (terms->>'amount_paise')::bigint,'INR',offer.starts_at,offer.ends_at,spec->>'timezone',
   p_input->>'full_name',p_input->>'email',nullif(p_input->>'phone',''),preparation,
   CASE WHEN her_route='online' THEN least(offer.starts_at,instant+interval '10 minutes') END,offer.ends_at+interval '24 hours',instant,
   offer.starts_at,ctx.activation_epoch,'v1',p_input#>>'{_receipt,key_id}',provider,her_route,whom,number,
   appointment_system.booking_language(spec,p_input),btrim(p_input->>'booker_name'),p_input->>'relation',
   (p_input->>'age_years')::integer,CASE WHEN minor THEN instant END);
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
END $function$;

-- 2. The staff contact correction: no count of the new number (A2); a correction ends the older private links (B3).
-- Re-made from its running definition (070_staff_own.sql).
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
 -- 078 (A2): the new number's bookings are not counted and the number is not locked.
 new_revision:=b.revision+CASE WHEN p_action='contact_correction' THEN 1 ELSE 0 END;
 UPDATE appointment_system.receipt_recoveries SET superseded_at=instant WHERE request_id=b.request_id AND superseded_at IS NULL;
 INSERT INTO appointment_system.receipt_recoveries(operation_id,request_id,action,actor,reason,verified_payment_id,previous_revision,revision,previous_email,previous_phone,new_email,new_phone,verification_method)
 VALUES(p_operation,b.request_id,p_action,actor,p_reason,p_payment,b.revision,new_revision,CASE WHEN p_action='contact_correction' THEN b.email END,CASE WHEN p_action='contact_correction' THEN b.phone END,p_email,p_phone,CASE WHEN b.payment_method='at_clinic' THEN 'staff_confirmed_clinic_booking' WHEN b.payment_method='direct' THEN 'staff_confirmed_direct_booking' ELSE 'existing_phone_callback' END) RETURNING * INTO prior;
 -- Contact correction revokes the old receipt; lookup reads the corrected phone.
 -- No replacement receipt secret or customer code is issued.
 UPDATE appointment_system.bookings SET receipt_revoked_at=instant WHERE id=b.id;
 IF p_action='contact_correction' THEN
  old_snapshot:=appointment_system.booking_snapshot(b.id);
  -- 078 (B3, lane K): the corrected contact ends every private link made before it.
  UPDATE appointment_system.bookings SET email=p_email,phone=p_phone,revision=new_revision,link_epoch=link_epoch+1 WHERE id=b.id;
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

-- 3. The website account (A3): `*` wherever a person's id names an account; the re-check finds a marked website account.
-- Re-made from its running definition (049_format_3_provider_payments.sql).
CREATE OR REPLACE FUNCTION appointment_system.provider_payment_route_online(p_provider text)
 RETURNS boolean
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 -- 078 (A3): NULL (or '*') is the website's account: due while a listed person it serves has the online switch route;
 -- a person's id is her own account, which serves her only while her `payment.account` is not `website`.
 SELECT coalesce((SELECT bool_or(appointment_system.public_read_payment(p.specification,entry.item)='online')
  FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version
  CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN p.specification->'version'='3'::jsonb THEN p.specification->'providers'
   ELSE '[]'::jsonb END) entry(item)
  WHERE s.singleton AND appointment_system.payment_holder(entry.item)=coalesce(p_provider,'*')
   AND entry.item->>'status' IS DISTINCT FROM 'archived'),false)
$function$;

-- Re-made from its running definition (049_format_3_provider_payments.sql).
CREATE OR REPLACE FUNCTION appointment_system.expire_provider_unattempted_holds(p_provider text, p_merchant text, p_mode text, p_version text, p_instant timestamp with time zone)
 RETURNS integer
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE affected uuid[];
BEGIN
 SELECT coalesce(array_agg(b.id ORDER BY b.id),'{}'::uuid[]) INTO affected
 FROM appointment_system.bookings b JOIN appointment_system.payment_orders p ON p.booking_id=b.id
 -- 078 (A3): for the website's account ('*'), the holds whose order is on one of its merchants.
 WHERE (b.resource_id=p_provider OR (p_provider='*' AND EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts a
   WHERE a.holder='*' AND a.merchant_id=p.merchant_id AND a.mode=p.mode))) AND b.state IN ('held','expired') AND p.state='not_attempted' AND p.attempted_at IS NULL
  AND p.provider_order_id IS NULL AND p.resolved_at IS NULL
  AND (p.merchant_id IS DISTINCT FROM p_merchant OR p.mode IS DISTINCT FROM p_mode OR p.credential_version IS DISTINCT FROM p_version)
  AND NOT EXISTS(SELECT 1 FROM appointment_system.payment_observations o WHERE o.booking_id=b.id);
 PERFORM 1 FROM appointment_system.checkout_contexts c WHERE c.id IN
  (SELECT b.context_id FROM appointment_system.bookings b WHERE b.id=ANY(affected)) ORDER BY c.id FOR UPDATE;
 PERFORM 1 FROM appointment_system.bookings WHERE id=ANY(affected) ORDER BY id FOR UPDATE;
 PERFORM 1 FROM appointment_system.slot_claims WHERE booking_id=ANY(affected) ORDER BY id FOR UPDATE;
 PERFORM 1 FROM appointment_system.payment_orders WHERE booking_id=ANY(affected) ORDER BY booking_id FOR UPDATE;
 UPDATE appointment_system.bookings SET state='expired' WHERE id=ANY(affected);
 UPDATE appointment_system.slot_claims SET released_at=p_instant WHERE booking_id=ANY(affected) AND released_at IS NULL;
 UPDATE appointment_system.payment_orders SET resolution='never_attempted_abandoned',resolved_at=p_instant,
  lease_token=NULL,lease_expires_at=NULL,recovery_followup=false WHERE booking_id=ANY(affected);
 UPDATE appointment_system.checkout_contexts SET active_checkout_id=NULL WHERE active_checkout_id=ANY(affected);
 RETURN cardinality(affected);
END $function$;

-- Re-made from its running definition (066_format_3_converted_sites.sql).
CREATE OR REPLACE FUNCTION appointment_system.configure_provider_payment_account_body(p_principal text, p_provider text, p_merchant text, p_mode text, p_version text)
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
 -- 078 (A3): '*' is the website's account (a row without a provider, holder '*').
 IF (coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' AND p_provider IS DISTINCT FROM '*') OR coalesce(p_merchant,'') !~ '^[A-Za-z0-9]{1,64}$'
  OR p_mode IS NULL OR p_mode NOT IN ('test','live') OR (p_version IS NOT NULL AND p_version !~ '^[A-Za-z0-9_-]{1,80}$') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid_account'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO saved FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=saved.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb OR (p_provider<>'*' AND (
  NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') entry(item) WHERE entry.item->>'id'=p_provider)
  OR NOT EXISTS(SELECT 1 FROM appointment_system.provider_profiles WHERE provider_id=p_provider))) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='provider_unknown'; END IF;
 IF appointment_system.installation_value('environment') IS DISTINCT FROM 'production' AND p_mode<>'test' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='mode_not_allowed'; END IF;
 PERFORM 1 FROM appointment_system.provider_payment_accounts WHERE holder=p_provider ORDER BY id FOR UPDATE;
 IF EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts WHERE merchant_id=p_merchant AND holder<>p_provider) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='merchant_taken'; END IF;
 IF p_version IS NOT NULL AND EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts WHERE holder=p_provider
   AND merchant_id=p_merchant AND mode=p_mode AND credential_version=p_version AND state='retired') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='version_retired'; END IF;
 SELECT * INTO mine FROM appointment_system.provider_payment_accounts WHERE holder=p_provider AND state IN ('waiting','active');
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
  VALUES(nullif(p_provider,'*'),p_merchant,p_mode,p_version,CASE WHEN p_version IS NULL THEN 'waiting' ELSE 'active' END,
   CASE WHEN p_version IS NOT NULL THEN instant END,CASE WHEN p_version IS NOT NULL THEN instant END);
  code:=CASE WHEN p_version IS NULL THEN 'waiting' ELSE 'active' END;
  PERFORM appointment_system.expire_provider_unattempted_holds(p_provider,
   CASE WHEN p_version IS NOT NULL THEN p_merchant END,CASE WHEN p_version IS NOT NULL THEN p_mode END,p_version,instant);
 END IF;
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('code',code,'provider_id',p_provider,'merchant_id',p_merchant,'mode',p_mode,'credential_version',p_version);
END $function$;

-- Re-made from its running definition (049_format_3_provider_payments.sql).
CREATE OR REPLACE FUNCTION appointment_system.retire_provider_payment_account(p_provider text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE mine appointment_system.provider_payment_accounts%ROWTYPE; instant timestamptz:=clock_timestamp(); code text:='none';
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN
  RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required'; END IF;
 -- 078 (A3): '*' is the website's account.
 IF coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' AND p_provider IS DISTINCT FROM '*' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid_account'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 PERFORM 1 FROM appointment_system.provider_payment_accounts WHERE holder=p_provider ORDER BY id FOR UPDATE;
 SELECT * INTO mine FROM appointment_system.provider_payment_accounts WHERE holder=p_provider AND state IN ('waiting','active');
 IF FOUND THEN
  UPDATE appointment_system.provider_payment_accounts SET state='retired',retired_at=instant,problem=NULL,problem_at=NULL,
   next_check_at=NULL WHERE id=mine.id;
  PERFORM appointment_system.expire_provider_unattempted_holds(p_provider,NULL,NULL,NULL,instant);
  code:='retired';
 END IF;
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('code',code);
END $function$;

-- Re-made from its running definition (049_format_3_provider_payments.sql).
CREATE OR REPLACE FUNCTION appointment_system.provider_payment_account_state(p_provider text)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN
  RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required'; END IF;
 RETURN coalesce((SELECT jsonb_agg(jsonb_build_object('merchant_id',a.merchant_id,'mode',a.mode,'credential_version',a.credential_version,
   'state',a.state,'problem',a.problem,'problem_at',a.problem_at,'next_check_at',a.next_check_at,'check_attempts',a.check_attempts,
   'connected_at',a.connected_at,'checked_at',a.checked_at,'retired_at',a.retired_at) ORDER BY a.created_at DESC,a.id DESC)
  -- 078 (A3): '*' reads the website's account.
  FROM appointment_system.provider_payment_accounts a WHERE a.holder=p_provider),'[]'::jsonb);
END $function$;

-- Re-made from its running definition (049_format_3_provider_payments.sql).
CREATE OR REPLACE FUNCTION appointment_system.api_active_provider_payment_accounts()
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 -- 078 (A3): the website's account is named '*' (its holder), as the worker's account calls name it back.
 RETURN coalesce((SELECT jsonb_agg(jsonb_build_object('provider_id',a.holder,'merchant_id',a.merchant_id,'mode',a.mode,
   'credential_version',a.credential_version,'problem',a.problem) ORDER BY a.holder)
  FROM appointment_system.provider_payment_accounts a WHERE a.state='active'),'[]'::jsonb);
END $function$;

-- Re-made from its running definition (049_format_3_provider_payments.sql).
CREATE OR REPLACE FUNCTION appointment_system.entry_note_provider_payment_problem(p_provider text, p_merchant text, p_mode text, p_version text, p_problem text)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE target uuid;
BEGIN
 IF p_problem IS NULL OR p_problem NOT IN ('credentials_refused','host_keys_missing')
  OR (coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' AND p_provider IS DISTINCT FROM '*') OR coalesce(p_merchant,'') !~ '^[A-Za-z0-9]{1,64}$'
  OR p_mode IS NULL OR p_mode NOT IN ('test','live') OR coalesce(p_version,'') !~ '^[A-Za-z0-9_-]{1,80}$' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid payment account mark'; END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 -- 078 (A3): '*' marks the website's account.
 SELECT id INTO target FROM appointment_system.provider_payment_accounts WHERE holder=p_provider AND merchant_id=p_merchant
  AND mode=p_mode AND credential_version=p_version AND state='active' FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 UPDATE appointment_system.provider_payment_accounts SET problem=p_problem,problem_at=clock_timestamp(),
  next_check_at=clock_timestamp()+interval '15 minutes',check_attempts=0 WHERE id=target AND problem IS NULL;
 IF NOT FOUND THEN RETURN false; END IF;
 PERFORM appointment_system.refresh_public_read();
 RETURN true;
END $function$;

-- Re-made from its running definition (049_format_3_provider_payments.sql).
CREATE OR REPLACE FUNCTION appointment_system.api_claim_provider_payment_check()
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE chosen appointment_system.provider_payment_accounts%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT * INTO chosen FROM appointment_system.provider_payment_accounts a
 WHERE a.state='active' AND a.problem IN ('credentials_refused','host_keys_missing') AND a.next_check_at<=clock_timestamp()
  AND appointment_system.provider_payment_route_online(a.provider_id)
 -- 078 (A3): provider_payment_route_online(NULL) is the website's account; the claim names it '*'.
 ORDER BY a.next_check_at,a.holder LIMIT 1 FOR UPDATE SKIP LOCKED;
 IF NOT FOUND THEN RETURN NULL; END IF;
 UPDATE appointment_system.provider_payment_accounts SET next_check_at=clock_timestamp()+interval '10 minutes' WHERE id=chosen.id;
 RETURN jsonb_build_object('provider_id',chosen.holder,'merchant_id',chosen.merchant_id,'mode',chosen.mode,
  'credential_version',chosen.credential_version,'problem',chosen.problem,'check_attempts',chosen.check_attempts);
END $function$;

-- Re-made from its running definition (049_format_3_provider_payments.sql).
CREATE OR REPLACE FUNCTION appointment_system.entry_finish_provider_payment_check(p_provider text, p_merchant text, p_mode text, p_version text, p_passed boolean)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE chosen appointment_system.provider_payment_accounts%ROWTYPE;
BEGIN
 IF p_passed IS NULL OR (coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' AND p_provider IS DISTINCT FROM '*') OR coalesce(p_merchant,'') !~ '^[A-Za-z0-9]{1,64}$'
  OR p_mode IS NULL OR p_mode NOT IN ('test','live') OR coalesce(p_version,'') !~ '^[A-Za-z0-9_-]{1,80}$' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid payment account check'; END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 -- 078 (A3): '*' finishes the website's account's check.
 SELECT * INTO chosen FROM appointment_system.provider_payment_accounts WHERE holder=p_provider AND merchant_id=p_merchant
  AND mode=p_mode AND credential_version=p_version AND state='active' AND problem IN ('credentials_refused','host_keys_missing') FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 IF p_passed THEN
  UPDATE appointment_system.provider_payment_accounts SET problem=NULL,problem_at=NULL,next_check_at=NULL,check_attempts=0,
   checked_at=clock_timestamp() WHERE id=chosen.id;
  PERFORM appointment_system.refresh_public_read();
 ELSE
  UPDATE appointment_system.provider_payment_accounts SET check_attempts=chosen.check_attempts+1,checked_at=clock_timestamp(),
   next_check_at=clock_timestamp()+CASE chosen.check_attempts+1 WHEN 1 THEN interval '15 minutes' WHEN 2 THEN interval '1 hour'
    WHEN 3 THEN interval '6 hours' ELSE interval '24 hours' END WHERE id=chosen.id;
 END IF;
 RETURN true;
END $function$;

-- 4. The Google Sheets copies never hold the booker's name (B4; the D-104 guard of 047, re-made in 052).
-- Re-made from its running definition (052_format_3_booking_facts.sql).
CREATE OR REPLACE FUNCTION appointment_system.approve_sheet_projection(p_role text, p_kind text, p_record uuid, p_lease uuid, p_sequence bigint, p_values jsonb, p_digest text, p_observed text)
 RETURNS text
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE chosen appointment_system.sheet_current_records%ROWTYPE; v3 boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 SELECT * INTO chosen FROM appointment_system.sheet_current_records WHERE role=p_role AND record_kind=p_kind AND record_id=p_record
  AND lease=p_lease AND lease_until>clock_timestamp() AND sequence=p_sequence AND lease_sequence=p_sequence
  AND claim_generation=(SELECT restore_generation FROM appointment_system.control_product_state WHERE singleton)
  AND claim_release=(SELECT release_digest FROM appointment_system.worker_release WHERE singleton) FOR UPDATE;
 IF NOT FOUND THEN RETURN 'changed';END IF;
 v3:=p_kind='booking' AND coalesce(chosen.snapshot#>'{service_snapshot,settings_version}'='3'::jsonb
  OR EXISTS(SELECT 1 FROM appointment_system.bookings b JOIN appointment_system.booking_policies p ON p.version=b.policy_version
   WHERE b.id=chosen.booking_id AND p.specification->'version'='3'::jsonb),false);
 IF p_digest IS NULL OR p_digest !~ '^[a-f0-9]{64}$' OR jsonb_typeof(p_values) IS DISTINCT FROM 'array'
  OR jsonb_array_length(p_values)<>(CASE WHEN p_kind='booking' THEN CASE WHEN v3 THEN 22 ELSE 21 END ELSE 14 END)
  OR p_values->>0 IS DISTINCT FROM chosen.snapshot->>'request_id'
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(p_values)v WHERE jsonb_typeof(v)<>'string' OR length(v#>>'{}')>4000)
  OR (p_kind='booking' AND p_values->>20 IS DISTINCT FROM chosen.snapshot->>'revision')
  OR (v3 AND p_values->>21 IS DISTINCT FROM (SELECT b.booking_number FROM appointment_system.bookings b WHERE b.id=chosen.booking_id))
 THEN RETURN 'invalid';END IF;
 IF p_kind='booking' AND (p_values->>13<>'' OR p_values->>14<>'' OR p_values->>15<>'')
  AND (chosen.snapshot#>'{service_snapshot,settings_version}'='3'::jsonb
   OR EXISTS(SELECT 1 FROM appointment_system.bookings b JOIN appointment_system.booking_policies p ON p.version=b.policy_version
    WHERE b.id=chosen.booking_id AND p.specification->'version'='3'::jsonb)) THEN RETURN 'invalid';END IF;
 IF p_kind='booking' AND (appointment_system.sheet_row_has_person2_birth(p_values,chosen.snapshot#>'{preparation,person2}',ARRAY[10,11])
  OR appointment_system.sheet_row_has_person2_birth(p_values,
   (SELECT b.preparation->'person2' FROM appointment_system.bookings b WHERE b.id=chosen.booking_id),ARRAY[10,11])) THEN RETURN 'invalid';END IF;
 -- 078 (B4): no cell holds the booker's name; the patient's own name cell (index 3) may equal it.
 IF v3 AND EXISTS(SELECT 1 FROM appointment_system.bookings b CROSS JOIN LATERAL jsonb_array_elements(p_values) WITH ORDINALITY cell(value,n)
  WHERE b.id=chosen.booking_id AND coalesce(length(btrim(b.booker_name)),0)>0 AND cell.n<>4
   AND jsonb_typeof(cell.value)='string' AND btrim(cell.value#>>'{}')=btrim(b.booker_name)) THEN RETURN 'invalid';END IF;
 IF p_digest IS DISTINCT FROM encode(sha256(convert_to('['||(SELECT string_agg(v::text,',' ORDER BY n)
  FROM jsonb_array_elements(p_values) WITH ORDINALITY x(v,n))||']','UTF8')),'hex') THEN RETURN 'invalid';END IF;
 IF chosen.approved_digest IS NOT NULL AND chosen.approved_digest<>p_digest THEN RETURN 'invalid';END IF;
 -- Check occupied content against an earlier *committed* attempted digest,
 -- before recording today's intention. Foreign occupied cells are not ours.
 IF p_observed IS NOT NULL AND NOT EXISTS(SELECT 1 FROM appointment_system.sheet_current_digests
  WHERE role=p_role AND record_kind=p_kind AND record_id=p_record AND digest=p_observed) THEN RETURN 'conflict';END IF;
 INSERT INTO appointment_system.sheet_current_digests(role,record_kind,record_id,digest)
  VALUES(p_role,p_kind,p_record,p_digest) ON CONFLICT DO NOTHING;
 UPDATE appointment_system.sheet_current_records SET approved_digest=p_digest WHERE role=p_role AND record_kind=p_kind AND record_id=p_record;
 RETURN 'ok';
END $function$;

-- 5. A2 (RD-89): the per-number limit's hook (065) leaves once both of its callers above stop calling it.
DROP FUNCTION appointment_system.direct_open_limit(jsonb);
