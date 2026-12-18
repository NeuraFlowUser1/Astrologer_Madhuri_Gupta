-- Her booking follows her own payment route under format 3 (specification 04, S13, S14, S16, S18;
-- plan §13 E3 and E6; session 3.2, the end of part P3). Her readiness now asks, beside "can her Meet
-- be made?", whether her route can be taken: online needs her own Razorpay account ready (049's
-- provider_payment_accounts), direct needs the direct route ready. Checkout follows the route of the
-- recomputed promise: online holds the booking on her own account, with its order on her merchant;
-- direct confirms it at once with no order. This file holds the latest copies of
-- public_read_provider_ready (from 042) and entry_reserve_checkout_v3 (from 043); nobody edits them
-- there any more. Earlier migrations and saved records stay unchanged; functions of 001-049 change
-- only by CREATE OR REPLACE, each body copied from its latest migration with only the changes named
-- above it, keeping its signature, owner, grants and attributes. v1 and v2 answers are unchanged.
-- Lock order (S16): checkout takes her account row FOR SHARE right after her provider_profiles row;
-- a direct checkout takes the lock on the visitor's number just before the capacity window.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- The direct route's readiness (plan §4.12, §4.17; call C21). It answers false because the visitor's
-- phone-code lane (plan E3) is built in the messages session, which drops this function, and its arm
-- in public_read_provider_ready, in the same migration that adds the code check at checkout. From
-- then on the direct route is ready by the code lane's existence alone. This is the order of
-- building, never a gate on an outside company: the SMS connection, the approval of the code message
-- and the Turnstile keys are never its inputs (plan §4.17). Created first: the SQL function below
-- that calls it is checked against it when it is created.
CREATE FUNCTION appointment_system.public_read_direct_ready(p_spec jsonb) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT false
$$;

-- S13, her readiness (body of 042:56-62, with her route added; plan §4.3, §4.12; calls C2, C22): can
-- her booking be kept? Her Meet can be made (P2's test, unchanged: true when the meeting is not a
-- Google Meet; otherwise only while her calendar resource `calendar_<id>` holds a current grant that
-- is not revoked and whose last outcome is none or a passing network failure, `google_request_failed`;
-- an expired grant counts until the maintenance lane marks it, 047) AND her route can be taken. Her
-- route is public_read_payment of her entry in the document, found by id (no entry: not ready):
--   online  her account is ready: an `active` row with a credential version, no problem, and a mode
--           that fits the installation (a non-production installation: `test` only, as 049's writer;
--           the database sees neither the build nor BOOKING_PAYMENT_MODE, so the host's ready list,
--           checked at checkout, does the rest);
--   direct  the direct route is ready (public_read_direct_ready, above); her account plays no part;
--   other   not ready. public_read_payment answers online or null in 042 and online or direct from
--           051, so a provider paid directly reads closed with either copy until the code lane.
-- She is never moved to direct by herself (E6): her route comes from the switches only. Nothing about
-- calendars, grants, accounts, merchants, modes or problems enters the read (S14); only her
-- `booking` follows it. STABLE: it reads her grant, her account row and the installation.
CREATE OR REPLACE FUNCTION appointment_system.public_read_provider_ready(p_spec jsonb,p_provider text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT (p_spec->>'meeting' IS DISTINCT FROM 'google_meet' OR EXISTS(SELECT 1 FROM appointment_system.google_resources r
  JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
  WHERE r.resource='calendar_'||p_provider AND g.revoked_at IS NULL
   AND (g.last_error_code IS NULL OR g.last_error_code='google_request_failed')))
  AND coalesce((SELECT CASE appointment_system.public_read_payment(p_spec,entry.item)
    WHEN 'online' THEN EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts a
     WHERE a.provider_id=p_provider AND a.state='active' AND a.credential_version IS NOT NULL AND a.problem IS NULL
      AND (a.mode='test' OR appointment_system.installation_value('environment')='production'))
    WHEN 'direct' THEN appointment_system.public_read_direct_ready(p_spec)
    ELSE false END
   FROM jsonb_array_elements(p_spec->'providers') entry(item) WHERE entry.item->>'id'=p_provider),false)
$$;

-- Checkout under format 3 (body of 043:216-393; plan §4.4, §4.13, §4.15; calls C5, C20, C23, C24, C29).
-- Changed from 043, and nothing else: (4) her account row is taken FOR SHARE after her row; (6) the
-- payment step becomes her route, taken from the recomputed promise, never from the request; (12) a
-- direct checkout takes the lock on the visitor's number before the capacity window and is refused
-- with `direct_limit_reached` when that number already has two open direct bookings; (13) an online
-- booking is held with its order on her own merchant, mode and version, and a direct booking is
-- confirmed at once with no hold and no order, her note frozen in its terms, and the jobs a paid
-- booking gets when its payment is accepted (036:490-496) queued at once.
-- `p_expected` for format 3 is the host's ready list, a JSON array (SQL null and anything that is not
-- an array count as []): [{"provider_id","merchant_id","mode","credential_version"}, ...]. Only the
-- online route reads it; `public_open` and the installation's merchant are no longer read here.
-- Lock order (S16): the advisory pair, intake_settings FOR SHARE, the context, her row FOR SHARE, her
-- account row FOR SHARE, then (direct only) her visitor's number, then the capacity window, as 038.
CREATE OR REPLACE FUNCTION appointment_system.entry_reserve_checkout_v3(p_context uuid,p_request uuid,p_receipt text,p_fingerprint text,p_input jsonb,p_expected jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE ctx appointment_system.checkout_contexts%ROWTYPE; admission appointment_system.checkout_admissions%ROWTYPE;
 settings appointment_system.intake_settings%ROWTYPE; spec jsonb; service jsonb; provider text; promised jsonb; terms jsonb;
 instant timestamptz:=clock_timestamp(); starts timestamptz; local_day date; offer record; identifier uuid; existing_id uuid;
 reason text; answer jsonb; quantity integer; whom text; preparation jsonb;
 grant_row appointment_system.booking_verification_grants%ROWTYPE;
 her_account appointment_system.provider_payment_accounts%ROWTYPE; her_route text; her_note jsonb; visitor_phone text; listed boolean;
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
  OR appointment_system.settings_digest(p_input) IS DISTINCT FROM p_fingerprint
 THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
 IF admission.outcome='committed' THEN
  SELECT id INTO existing_id FROM appointment_system.bookings WHERE request_id=p_request;
  RETURN jsonb_build_object('code','existing','booking_id',existing_id);
 END IF;
 IF admission.outcome<>'pending' THEN RETURN jsonb_build_object('code','request_rejected'); END IF;
 -- 3. The request's shape: a page from before the move to format 3 is told to refresh.
 IF p_input ? 'quote_version' OR p_input ? 'payment_method' THEN reason:='upgrade_required';
 ELSIF jsonb_typeof(p_input->'promise') IS DISTINCT FROM 'string' OR p_input->>'promise' !~ '^[a-f0-9]{64}$'
  OR jsonb_typeof(p_input->'booking_for') IS DISTINCT FROM 'string' OR p_input->>'booking_for' NOT IN ('self','other')
  OR NOT appointment_system.bounded_integer(p_input->'normalization_version',3,3) THEN reason:='invalid_details';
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
   SELECT * INTO her_account FROM appointment_system.provider_payment_accounts
   WHERE provider_id=provider AND state IN ('waiting','active') FOR SHARE;
  END IF;
 END IF;
 -- 5. The promise (S18). NULL covers every switch: hers, the site's payment, the service, her hours.
 IF reason IS NULL THEN
  promised:=appointment_system.booking_promise(provider,service->>'id');
  IF promised IS NULL THEN reason:='service_unavailable';
  ELSIF appointment_system.settings_digest(promised) IS DISTINCT FROM p_input->>'promise' THEN
   reason:='promise_changed';
   answer:=jsonb_build_object('code',reason,'promise',promised,'promise_digest',appointment_system.settings_digest(promised));
  END IF;
 END IF;
 -- 6. Her route (session 3.2), from the recomputed promise only: the visitor never chooses it (step 3).
 -- Online: her account must be ready (as public_read_provider_ready, 050) and listed in the host's
 -- ready list, matched on all four fields, so a key missing on the host never becomes an order on
 -- another account. The refusal names her, and names her account when it is active and unmarked but
 -- not listed (the web marks it host_keys_missing once the host confirms it has no usable record).
 -- Direct: no account and no ready list; the visitor's phone is required (E3 sends her code to it).
 IF reason IS NULL THEN
  her_route:=promised->>'payment';
  IF her_route='online' THEN
   listed:=EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(p_expected)='array' THEN p_expected ELSE '[]'::jsonb END) ready(item)
    WHERE ready.item=jsonb_build_object('provider_id',provider,'merchant_id',her_account.merchant_id,'mode',her_account.mode,
     'credential_version',her_account.credential_version));
   IF her_account.state IS DISTINCT FROM 'active' OR her_account.credential_version IS NULL OR her_account.problem IS NOT NULL
    OR NOT coalesce(her_account.mode='test' OR appointment_system.installation_value('environment')='production',false) OR NOT listed THEN
    reason:='payment_not_configured';
    answer:=jsonb_build_object('code',reason,'provider_id',provider)||CASE WHEN her_account.state='active' AND her_account.problem IS NULL AND NOT listed
     THEN jsonb_build_object('account',jsonb_build_object('merchant_id',her_account.merchant_id,'mode',her_account.mode,
      'credential_version',her_account.credential_version)) ELSE '{}'::jsonb END;
   END IF;
  ELSIF her_route='direct' THEN
   visitor_phone:=nullif(p_input->>'phone','');
   IF visitor_phone IS NULL THEN reason:='invalid_details'; END IF;
   -- Her note (S5), copied unchanged into the booking's terms at step 13 (C23).
   her_note:=(SELECT entry.item#>'{payment,direct_note}' FROM jsonb_array_elements(spec->'providers') entry(item) WHERE entry.item->>'id'=provider);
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
  END IF;
 END IF;
 -- 8. The terms. The guard comes before any cast, so a bad value never raises past the admission.
 IF reason IS NULL THEN
  IF NOT appointment_system.bounded_integer(coalesce(p_input->'questions','1'::jsonb),1,10) THEN reason:='invalid_details';
  ELSE
   quantity:=coalesce((p_input->>'questions')::integer,1);
   terms:=appointment_system.booking_terms_v3(spec,service,quantity,promised);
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
 -- 10. The visitor's details, against what this service requires now.
 IF reason IS NULL THEN
  reason:=appointment_system.checkout_details_reason(spec,p_input,terms->'required_preparation',instant);
  preparation:=jsonb_build_object('birth_date',p_input->'birth_date','birth_time',p_input->'birth_time',
   'birth_place',p_input->'birth_place','notes',p_input->'notes');
 END IF;
 -- 11. Email verification, as 038 (generic; off for Project 005).
 IF reason IS NULL AND spec#>'{booking_verification,email}'='true'::jsonb THEN
  SELECT * INTO grant_row FROM appointment_system.booking_verification_grants
  WHERE digest=p_input->>'verification_grant' AND context_id=p_context AND email=p_input->>'email'
   AND purpose='booking' AND policy_digest=appointment_system.verification_policy(spec)
   AND expires_at>instant AND consumed_request IS NULL AND revoked_at IS NULL;
  IF NOT FOUND THEN reason:='verification_required'; END IF;
 END IF;
 IF reason IS NOT NULL THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN coalesce(answer,jsonb_build_object('code',reason));
 END IF;
 -- 12. Capacity, as 038, on her own claims. A direct checkout first takes the lock on the visitor's
 -- number (E3, C24), taken by direct checkouts only and always just before the capacity window, so
 -- two requests for one number queue and the second counts the first's booking.
 IF her_route='direct' THEN PERFORM pg_advisory_xact_lock(hashtextextended('direct-phone:'||visitor_phone,0)); END IF;
 PERFORM appointment_system.lock_capacity_window(offer.occupied_start,offer.occupied_end);
 instant:=clock_timestamp();
 -- Her own notice (session 3.1, D-100): the same effective value the offer above was found with.
 IF offer.starts_at<instant+make_interval(mins=>(appointment_system.provider_timing(spec,provider)->>'notice_minutes')::integer) THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
 END IF;
 -- At most two open direct bookings per number (E3), with any providers: confirmed and not yet ended.
 -- A cancelled or ended booking no longer counts, and online bookings never do.
 IF her_route='direct' AND (SELECT count(*) FROM appointment_system.bookings WHERE phone=visitor_phone
  AND payment_method='direct' AND state='confirmed' AND ends_at>instant)>=2 THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','direct_limit_reached');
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
 identifier:=gen_random_uuid();
 BEGIN
  INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,
   amount_paise,currency,starts_at,ends_at,practice_timezone,full_name,email,phone,preparation,
   hold_expires_at,receipt_expires_at,created_at,original_starts_at,activation_epoch,receipt_format,receipt_key_id,
   resource_id,payment_method,booking_for)
  VALUES(identifier,p_request,p_context,CASE WHEN her_route='direct' THEN 'confirmed' ELSE 'held' END,service->>'id',settings.policy_version,
   CASE WHEN her_route='direct' THEN terms||jsonb_build_object('direct_note',her_note) ELSE terms END,
   (terms->>'amount_paise')::bigint,'INR',offer.starts_at,offer.ends_at,spec->>'timezone',
   p_input->>'full_name',p_input->>'email',nullif(p_input->>'phone',''),preparation,
   CASE WHEN her_route='online' THEN least(offer.starts_at,instant+interval '10 minutes') END,offer.ends_at+interval '24 hours',instant,
   offer.starts_at,ctx.activation_epoch,'v1',p_input#>>'{_receipt,key_id}',provider,her_route,whom);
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
  IF her_route='online' THEN UPDATE appointment_system.checkout_contexts SET active_checkout_id=identifier WHERE id=p_context; END IF;
  UPDATE appointment_system.checkout_admissions SET outcome='committed' WHERE request_id=p_request;
 EXCEPTION WHEN exclusion_violation THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
 END;
 RETURN jsonb_build_object('code','reserved','booking_id',identifier);
END $_$;

-- As 042's list: every function of the read and its readiness is revoked from PUBLIC (a re-made one
-- keeps its grants through CREATE OR REPLACE; it is listed again so this file states it too).
DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('public_read_direct_ready','public_read_provider_ready','entry_reserve_checkout_v3') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;

-- S16: her readiness itself changed, so the read is recomputed last (an online provider without a
-- ready account of her own now reads closed). Without a saved format 3 document nothing is stored.
SELECT appointment_system.refresh_public_read();
RESET ROLE;
