-- Chunk 04, lane R (plan `chunk-04-every-websites-needs.md` sections 4 A1, 10 B6 and 11 C1; build map 11 section 4): the
-- public read offers each person's payment routes, shows leave and closed days, and carries the effective phone code.
--
--   1. Routes (A1, RD-88): a person's routes are `online` while the site's and her online switches are on AND the account
--      that holds her payments (`payment_holder`, 076: hers, or the website's for `payment.account: "website"`) is ready
--      (today's readiness test, on `holder`), then `direct` while her `payment.direct` (absent: not `payment.online`)
--      allows it or online is not her switch route. `public_read_payment` (051) keeps its meaning, the switch route: the
--      payment re-check's due row depends on it (build map 11 section 4.1). One route offered: the read is exactly
--      today's, byte for byte. Both: `payment` is the default (online), `payments` lists both, her direct note is shown,
--      her cancellation is the default route's, and each promised service gains `promises` (route -> digest) beside
--      `promise` (the default route's). Neither: not bookable, as today.
--   2. Leave and closed days (B6): a closure saved with a public part (076's `public_kind`, `public_names`; written by
--      081) is read as a person's `away` entry (dates only) or the site's `closed` entry (dates and names). Each list is
--      present only when not empty, holds at most 100 entries, earliest first, and only entries that end after the read's
--      refresh instant; a `closed` day that some covered person has reopened is shown as `away` for each covered person
--      who has not. Instants are UTC text. The closure's reason never reaches the read.
--   3. The refresh instant (request R-1, approved by the main agent): `refresh_public_read` fixes its instant before it
--      builds the read, leaves it in the transaction's setting `appointment_system.public_read_instant` for the closures,
--      and stores that same instant as `changed_at`; every later read uses `changed_at`. So the stored revision and every
--      read built from the stored state agree, and the read stays clock-free apart from that instant.
--   4. The effective phone code (C1, RD-91): `site.phone_code` and a direct promise's `phone_code` are
--      `phone_code_effective` (076: the owner's switch, the SMS connection row `ready`, the code template registered in
--      every language), never a send result. A flip moves the direct promise, so checkout answers `promise_changed`.
--   5. The lookup and the age fields (076's `lookup` and `ages`): `site.lookup` and `site.ages` are the settings' own
--      values, present only when the settings carry them, so a page follows the room's switches and a website without
--      them reads exactly as before.
--   6. The size bound: `public_read_largest_bytes` also counts what a second route, the effective phone code and the
--      closures can still add, so the 120,000-byte guard (069) keeps refusing a save whose read could pass it.
--
-- New: public_read_instant, public_read_closure_entry, public_read_closure_entries, public_read_away, public_read_closed,
-- public_read_route_choices, public_read_routes, public_read_route_cancellation, public_read_promise_route,
-- booking_promise_route. Re-made from their running definitions (pg_get_functiondef on a target migrated to 076), each
-- with only the change its comment names: refresh_public_read (042), public_read_provider_ready (065),
-- public_read_promise (065), public_read_provider (065), public_read_body (065), public_read_largest_bytes (069).
-- Dropped: public_read_cancellation (042), whose two callers now take the route's rule. Not re-made, because they follow
-- through the functions above unchanged: public_read_bookable (042; readiness enters through public_read_provider_ready),
-- booking_promise (042; it calls public_read_promise, now the default route's promise), public_read_document (042) and
-- public_read_size (069). Every new function is the owner's, closed to PUBLIC and granted to no login; the re-made ones
-- keep their owner, volatility and grants.
SET LOCAL ROLE appointment_system_owner;

-- 3. The read's refresh instant: the one the running refresh left in this transaction, else the stored one.
CREATE FUNCTION appointment_system.public_read_instant() RETURNS timestamp with time zone
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(nullif(current_setting('appointment_system.public_read_instant',true),'')::timestamptz,
  (SELECT changed_at FROM appointment_system.public_read_state WHERE singleton))
$$;

-- refresh_public_read, made in 042 and never re-made (running definition). Changed (R-1): the instant is fixed once,
-- right after the read's row is locked (so a refresh that waited never stores an instant older than the one before
-- it), left in `appointment_system.public_read_instant` before the read is built, and stored as `changed_at`.
CREATE OR REPLACE FUNCTION appointment_system.refresh_public_read()
 RETURNS boolean
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE body jsonb; next text; instant timestamptz;
BEGIN
 PERFORM 1 FROM appointment_system.public_read_state WHERE singleton FOR UPDATE;
 -- Without its row there is neither the queue nor a place for the revision: refuse the write.
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='public read state missing'; END IF;
 -- 077 (R-1): the closures are read as at this instant, the one stored with the revision it gives.
 instant:=clock_timestamp();
 PERFORM set_config('appointment_system.public_read_instant',to_char(instant AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),true);
 body:=appointment_system.public_read_document();
 next:=CASE WHEN body IS NOT NULL THEN appointment_system.settings_digest(body) END;
 UPDATE appointment_system.public_read_state SET revision=next,changed_at=instant
 WHERE singleton AND revision IS DISTINCT FROM next;
 IF NOT FOUND THEN RETURN false; END IF;
 PERFORM set_config('appointment_system.public_read_revision',coalesce(next,''),true);
 RETURN true;
END $function$;

-- 2. One closure entry as the read shows it: UTC instants to the second, and the names of a closed day.
CREATE FUNCTION appointment_system.public_read_closure_entry(p_starts timestamp with time zone,p_ends timestamp with time zone,p_names jsonb)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('starts_at',to_char(p_starts AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"'),
  'ends_at',to_char(p_ends AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"'))
  ||CASE WHEN p_names IS NOT NULL THEN jsonb_build_object('names',p_names) ELSE '{}'::jsonb END
$$;

-- Every public closure that ends after `p_instant`, one row per place it can appear: `provider` names the person whose
-- `away` it is (NULL: the site's `closed`); `shown` says whether it appears now. A `closed` day nobody has reopened is
-- shown as the site's and is also each covered person's possible `away` (shown once someone else reopens it); a reopened
-- one is shown as `away` for each covered person who has not reopened it. A person's own reopen removes her row.
CREATE FUNCTION appointment_system.public_read_closure_entries(p_instant timestamp with time zone)
RETURNS TABLE(provider text,starts_at timestamp with time zone,ends_at timestamp with time zone,names jsonb,operation_id uuid,shown boolean)
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT r.resource_selector,r.starts_at,r.ends_at,NULL::jsonb,r.operation_id,true FROM appointment_system.resource_closure_actions r
 WHERE r.public_kind='away' AND r.ends_at>p_instant AND r.resource_selector=ANY(r.providers)
  AND NOT r.resource_selector=ANY(r.reopened_providers)
 UNION ALL
 SELECT covered.provider,r.starts_at,r.ends_at,NULL::jsonb,r.operation_id,cardinality(r.reopened_providers)>0
 FROM appointment_system.resource_closure_actions r CROSS JOIN LATERAL unnest(r.providers) covered(provider)
 WHERE r.public_kind='closed' AND r.ends_at>p_instant AND NOT covered.provider=ANY(r.reopened_providers)
 UNION ALL
 SELECT NULL::text,r.starts_at,r.ends_at,r.public_names,r.operation_id,true FROM appointment_system.resource_closure_actions r
 WHERE r.public_kind='closed' AND r.ends_at>p_instant AND r.providers IS NOT NULL AND cardinality(r.reopened_providers)=0
$$;

-- Her `away` list as the read shows it: shown entries, one per distinct start and end, at most 100, earliest first; NULL
-- when there is none (the member is then left out).
CREATE FUNCTION appointment_system.public_read_away(p_provider text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_agg(appointment_system.public_read_closure_entry(e.starts_at,e.ends_at,NULL) ORDER BY e.starts_at,e.ends_at)
 FROM (SELECT DISTINCT c.starts_at,c.ends_at FROM appointment_system.public_read_closure_entries(appointment_system.public_read_instant()) c
  WHERE c.shown AND c.provider=p_provider ORDER BY c.starts_at,c.ends_at LIMIT 100) e
$$;

-- The site's `closed` list: at most 100, earliest first; NULL when there is none.
CREATE FUNCTION appointment_system.public_read_closed() RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_agg(appointment_system.public_read_closure_entry(e.starts_at,e.ends_at,e.names) ORDER BY e.starts_at,e.ends_at,e.operation_id)
 FROM (SELECT c.starts_at,c.ends_at,c.names,c.operation_id FROM appointment_system.public_read_closure_entries(appointment_system.public_read_instant()) c
  WHERE c.shown AND c.provider IS NULL ORDER BY c.starts_at,c.ends_at,c.operation_id LIMIT 100) e
$$;

-- 1. The routes her settings allow, readiness aside: `online` while it is her switch route (public_read_payment, 051),
-- then `direct` while `payment.direct` (absent: not `payment.online`) allows it or online is not her switch route.
CREATE FUNCTION appointment_system.public_read_route_choices(p_spec jsonb,p_provider jsonb) RETURNS text[]
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT array_remove(ARRAY[CASE WHEN switch.online THEN 'online' END,
   CASE WHEN NOT switch.online OR coalesce(p_provider#>'{payment,direct}',
     to_jsonb(p_provider#>'{payment,online}' IS DISTINCT FROM 'true'::jsonb))='true'::jsonb THEN 'direct' END],NULL)
 FROM (SELECT appointment_system.public_read_payment(p_spec,p_provider)='online' AS online) switch
$$;

-- Build map 11 section 4.1: the routes offered now, default first; online only while the account holding her payments
-- is ready (an `active` row with a version, no problem, a mode the installation accepts: 065's test, on `holder`).
CREATE FUNCTION appointment_system.public_read_routes(p_spec jsonb,p_provider jsonb) RETURNS text[]
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT array_remove(c.choices,CASE WHEN 'online'=ANY(c.choices) AND NOT EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts a
   WHERE a.holder=appointment_system.payment_holder(p_provider) AND a.state='active' AND a.credential_version IS NOT NULL AND a.problem IS NULL
    AND (a.mode='test' OR appointment_system.installation_value('environment')='production')) THEN 'online' END)
 FROM (SELECT appointment_system.public_read_route_choices(p_spec,p_provider) AS choices) c
$$;

-- A route's cancellation rule (D-65): hers while paid online, "talk" while paid at the visit.
CREATE FUNCTION appointment_system.public_read_route_cancellation(p_provider jsonb,p_route text) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_route='online' THEN p_provider->'cancellation' ELSE '{"rule":"talk","hours":null}'::jsonb END
$$;

-- public_read_provider_ready, last made in 065 (running definition). Changed: her payment part is "some route is offered"
-- (public_read_routes) instead of the switch route's own test; the meeting part is unchanged.
CREATE OR REPLACE FUNCTION appointment_system.public_read_provider_ready(p_spec jsonb, p_provider text)
 RETURNS boolean
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT EXISTS(SELECT 1 FROM jsonb_array_elements(p_spec->'services') s
  CROSS JOIN LATERAL jsonb_array_elements_text(appointment_system.service_meetings(p_spec,s)) k(kind)
  WHERE s->>'provider_id'=p_provider AND s->'enabled'='true'::jsonb AND appointment_system.meeting_ready(p_provider,k.kind))
  AND coalesce((SELECT cardinality(appointment_system.public_read_routes(p_spec,entry.item))>0
   FROM jsonb_array_elements(p_spec->'providers') entry(item) WHERE entry.item->>'id'=p_provider),false)
$function$;

-- One route's promise: 065's public_read_promise with the route given instead of the switch route, NULL unless that route
-- is offered now, the route's own cancellation rule, and for `direct` the effective phone code (C1) instead of the switch.
CREATE FUNCTION appointment_system.public_read_promise_route(p_spec jsonb,p_switch boolean,p_provider jsonb,p_hours jsonb,p_service jsonb,p_route text)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_route=ANY(appointment_system.public_read_routes(p_spec,p_provider))
   AND appointment_system.public_read_bookable(p_spec,p_switch,p_provider,p_hours)
   AND p_service->'provider_id'=p_provider->'id' AND p_service->'enabled'='true'::jsonb
   AND EXISTS(SELECT 1 FROM jsonb_array_elements_text(appointment_system.service_meetings(p_spec,p_service)) k(kind)
    WHERE appointment_system.meeting_ready(p_provider->>'id',k.kind)) THEN
  jsonb_build_object('provider_id',p_provider->'id','service_id',p_service->'id',
   'payment',p_route,
   'amount_paise',p_service#>'{pricing,amount_paise}','maximum_questions',p_service#>'{pricing,maximum_questions}',
   'pricing_kind',p_service#>'{pricing,kind}','duration_minutes',p_service->'duration_minutes',
   'cancellation',appointment_system.public_read_route_cancellation(p_provider,p_route))
  ||CASE WHEN p_route='direct'
   THEN jsonb_build_object('phone_code',appointment_system.phone_code_effective(p_spec)) ELSE '{}'::jsonb END
  ||CASE WHEN jsonb_typeof(p_service->'meetings')='array' THEN jsonb_build_object('meetings',p_service->'meetings') ELSE '{}'::jsonb END END
$$;

-- public_read_promise, last made in 065 (running definition). Changed: the promise of her default route (the first
-- offered), built by public_read_promise_route; the body moved there.
CREATE OR REPLACE FUNCTION appointment_system.public_read_promise(p_spec jsonb, p_switch boolean, p_provider jsonb, p_hours jsonb, p_service jsonb)
 RETURNS jsonb
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT appointment_system.public_read_promise_route(p_spec,p_switch,p_provider,p_hours,p_service,
  (appointment_system.public_read_routes(p_spec,p_provider))[1])
$function$;

-- public_read_provider, last made in 065 (running definition). Changed: `payment` is her default route, her direct note
-- is shown while `direct` is offered, her cancellation is the default route's; with both routes offered she gains
-- `payments` and each promised service `promises`; she gains `away` when she has any. With one route the object is
-- exactly 065's.
CREATE OR REPLACE FUNCTION appointment_system.public_read_provider(p_spec jsonb, p_switch boolean, p_provider jsonb, p_profile jsonb, p_offers jsonb)
 RETURNS jsonb
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT jsonb_build_object('id',p_provider->'id','names',p_provider->'names',
  'booking',route.bookable,
  'timing',jsonb_build_object('notice_minutes',route.timing->'notice_minutes','horizon_days',route.timing->'horizon_days'),
  'hours',coalesce((SELECT jsonb_agg(jsonb_build_object('weekday',w->'weekday','start',w->'start','end',w->'end')
    ORDER BY w->'weekday',w->>'start',w->>'end') FROM jsonb_array_elements(p_profile->'hours') w),'[]'::jsonb),
  'payment',route.payment,'direct_note',CASE WHEN route.bookable AND 'direct'=ANY(route.routes) THEN p_provider#>'{payment,direct_note}' END,
  'cancellation',CASE WHEN route.bookable THEN appointment_system.public_read_route_cancellation(p_provider,route.payment)
   ELSE '{"rule":"talk","hours":null}'::jsonb END,
  'services',coalesce((SELECT jsonb_agg(jsonb_build_object('id',service->'id','names',service->'names',
     'duration_minutes',service->'duration_minutes','pricing',service->'pricing',
     'preparation',appointment_system.public_read_preparation(p_spec,service),
     'promise',CASE WHEN promise IS NOT NULL THEN appointment_system.settings_digest(promise) END)
    ||CASE WHEN promise IS NOT NULL AND cardinality(route.routes)>1 THEN jsonb_build_object('promises',(SELECT jsonb_object_agg(o.route,
      appointment_system.settings_digest(appointment_system.public_read_promise_route(p_spec,p_switch,p_provider,p_profile->'hours',service,o.route)))
      FROM unnest(route.routes) o(route))) ELSE '{}'::jsonb END
    ||CASE WHEN jsonb_typeof(service->'meetings')='array' THEN jsonb_build_object('meetings',(SELECT jsonb_agg(jsonb_build_object('kind',k.kind,
      'bookable',promise IS NOT NULL AND appointment_system.meeting_ready(p_provider->>'id',k.kind#>>'{}')) ORDER BY k.n)
      FROM jsonb_array_elements(service->'meetings') WITH ORDINALITY k(kind,n))) ELSE '{}'::jsonb END
    ||CASE WHEN jsonb_typeof(service->'location')='object' THEN jsonb_build_object('location',service->'location') ELSE '{}'::jsonb END ORDER BY m)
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
  ||CASE WHEN route.bookable AND cardinality(route.routes)>1 THEN jsonb_build_object('payments',to_jsonb(route.routes)) ELSE '{}'::jsonb END
  ||CASE WHEN route.away IS NOT NULL THEN jsonb_build_object('away',route.away) ELSE '{}'::jsonb END
 FROM (SELECT bookable,routes,CASE WHEN bookable THEN routes[1] END AS payment,
   appointment_system.provider_timing(p_spec,p_provider->>'id') AS timing,appointment_system.public_read_away(p_provider->>'id') AS away
  FROM (SELECT appointment_system.public_read_bookable(p_spec,p_switch,p_provider,p_profile->'hours') AS bookable,
    appointment_system.public_read_routes(p_spec,p_provider) AS routes) effective) route
$function$;

-- public_read_body, last made in 065 (running definition). Changed: `site.phone_code` is the effective phone code
-- (phone_code_effective, 076; was the bare switch), and `site.closed` is added when there is any. `site.lookup` and
-- `site.ages` (076's settings members, so a page follows the room's switches for the lookup form and the age fields) are
-- copied as saved, only when the settings carry them: a website without them reads as before, byte for byte (J3).
CREATE OR REPLACE FUNCTION appointment_system.public_read_body(p_spec jsonb, p_switch boolean, p_profiles jsonb, p_email boolean)
 RETURNS jsonb
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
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
   'phone_code',appointment_system.phone_code_effective(p_spec),
   'channels',jsonb_build_object('booking_confirmation',appointment_system.public_read_channels(p_spec,'booking_confirmation',p_email),
    'booking_changed',appointment_system.public_read_channels(p_spec,'booking_changed',p_email),
    'enquiry_received',appointment_system.public_read_channels(p_spec,'enquiry_received',p_email)),
   'message_channels',jsonb_build_object('booking_confirmation',appointment_system.public_read_message_channels(p_spec,'booking_confirmation'),
    'booking_changed',appointment_system.public_read_message_channels(p_spec,'booking_changed'),
    'enquiry_received',appointment_system.public_read_message_channels(p_spec,'enquiry_received')))
   ||CASE WHEN closed.entries IS NOT NULL THEN jsonb_build_object('closed',closed.entries) ELSE '{}'::jsonb END
   ||CASE WHEN p_spec ? 'lookup' THEN jsonb_build_object('lookup',p_spec->'lookup') ELSE '{}'::jsonb END
   ||CASE WHEN p_spec ? 'ages' THEN jsonb_build_object('ages',p_spec->'ages') ELSE '{}'::jsonb END,
  'providers',coalesce((SELECT jsonb_agg(appointment_system.public_read_provider(p_spec,p_switch,listed.provider,listed.profile,
    (SELECT coalesce(jsonb_agg(offered.offer->'id' ORDER BY offered.n),'[]'::jsonb) FROM offered
     WHERE offered.teachers @> jsonb_build_array(listed.provider->'id'))) ORDER BY listed.n) FROM listed),'[]'::jsonb),
  'offers',coalesce((SELECT jsonb_agg(jsonb_build_object('id',offer->'id','names',offer->'names','teachers',teachers) ORDER BY n)
    FROM offered WHERE teachers<>'[]'::jsonb),'[]'::jsonb))
  ||appointment_system.public_catalogue_members(p_spec)
 FROM (SELECT appointment_system.public_read_closed() AS entries) closed
$function$;

-- Build map 11 section 4.5: that route's promise under the saved document (booking_promise's lookup, 042), NULL when the
-- route is not offered now or the service is not promised. booking_promise itself is the default route's (above).
CREATE FUNCTION appointment_system.booking_promise_route(p_provider text,p_service text,p_route text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT appointment_system.public_read_promise_route(p.specification,c.enabled,provider.item,r.hours,service.item,p_route)
 FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version
 CROSS JOIN appointment_system.control_product_state c
 JOIN LATERAL (SELECT entry.item FROM jsonb_array_elements(CASE WHEN p.specification->'version'='3'::jsonb THEN p.specification->'providers'
  ELSE '[]'::jsonb END) entry(item) WHERE entry.item->>'id'=p_provider) provider ON true
 JOIN LATERAL (SELECT entry.item FROM jsonb_array_elements(p.specification->'services') entry(item) WHERE entry.item->>'id'=p_service) service ON true
 LEFT JOIN appointment_system.provider_profiles r ON r.provider_id=p_provider
 WHERE s.singleton AND c.singleton
$$;

-- public_read_largest_bytes, made in 069 (running definition). Changed: each listed person's allowance is counted field
-- by field against the largest value the routes her settings allow can give (for anyone who can have one route only,
-- exactly 069's sum): `booking` true may turn false (+1); a null `payment` may gain its word (+4); her `direct_note` may
-- grow to her note while `direct` is allowed; her `cancellation` may grow to her own rule while `online` is allowed, else
-- to "talk"; with both routes allowed, `payments` (31 bytes) and each listed service's `promises` (165 bytes) may appear;
-- a null `promise` may gain its digest (+62) and a bookable kind may turn false (+1), as in 069. Added: `site.phone_code`
-- true may turn false (+1); the closures as the 100 largest entries each list could come to hold over time (a `closed`
-- day later reopened by someone shows as `away` for every covered person who has not; past entries drop out and later
-- ones move in), less what is shown now.
CREATE OR REPLACE FUNCTION appointment_system.public_read_largest_bytes(p_spec jsonb, p_profiles jsonb)
 RETURNS integer
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 WITH r AS (SELECT appointment_system.public_read_body(p_spec,true,p_profiles,true) AS body),
 person AS (SELECT p,sp,appointment_system.public_read_route_choices(p_spec,sp) AS choices
  FROM r CROSS JOIN LATERAL jsonb_array_elements(r.body->'providers') p
  CROSS JOIN LATERAL (SELECT item FROM jsonb_array_elements(p_spec->'providers') item WHERE item->'id'=p->'id') spec(sp)),
 closure AS (SELECT c.provider,appointment_system.json_compact_bytes(appointment_system.public_read_closure_entry(c.starts_at,c.ends_at,c.names)) AS bytes
  FROM appointment_system.public_read_closure_entries(appointment_system.public_read_instant()) c),
 list AS (
  -- Each list: its member's key with colon and comma, the largest it can come to hold, and what is shown now.
  SELECT 10 AS key,(SELECT 1+sum(t.bytes+1) FROM (SELECT closure.bytes FROM closure WHERE closure.provider IS NULL
     ORDER BY closure.bytes DESC LIMIT 100) t)::integer AS largest,appointment_system.json_compact_bytes(r.body#>'{site,closed}') AS shown FROM r
  UNION ALL
  SELECT 8,(SELECT 1+sum(t.bytes+1) FROM (SELECT closure.bytes FROM closure WHERE closure.provider=person.p->>'id'
     ORDER BY closure.bytes DESC LIMIT 100) t)::integer,appointment_system.json_compact_bytes(person.p->'away') FROM person)
 SELECT appointment_system.json_compact_bytes(r.body)
  -- ,"revision":"<64 hex>": the member the light read and the policy add.
  +78
  +CASE WHEN r.body#>'{site,booking}'='true'::jsonb THEN 1 ELSE 0 END
  +CASE WHEN r.body#>'{site,phone_code}'='true'::jsonb THEN 1 ELSE 0 END
  +(SELECT coalesce(sum(appointment_system.json_compact_bytes(r.body#>ARRAY['site','message_channels',k])
    -appointment_system.json_compact_bytes(r.body#>ARRAY['site','channels',k])),0)::integer
    FROM unnest(ARRAY['booking_confirmation','booking_changed','enquiry_received']) k)
  +coalesce((SELECT sum(CASE WHEN p->'booking'='true'::jsonb THEN 1 ELSE 0 END
     +CASE WHEN p->'payment'='null'::jsonb THEN 4 ELSE 0 END
     +CASE WHEN 'direct'=ANY(choices) THEN greatest(4,coalesce(appointment_system.json_compact_bytes(sp#>'{payment,direct_note}'),4)) ELSE 4 END
     -appointment_system.json_compact_bytes(p->'direct_note')
     +CASE WHEN 'online'=ANY(choices) THEN greatest(28,coalesce(appointment_system.json_compact_bytes(sp->'cancellation'),28)) ELSE 28 END
     -appointment_system.json_compact_bytes(p->'cancellation')
     +CASE WHEN cardinality(choices)>1 AND NOT p ? 'payments' THEN 31 ELSE 0 END
    +(SELECT coalesce(sum(CASE WHEN s->'promise'='null'::jsonb THEN 62 ELSE 0 END
       +CASE WHEN cardinality(choices)>1 AND NOT s ? 'promises' THEN 165 ELSE 0 END
       +(SELECT count(*) FROM jsonb_array_elements(CASE WHEN jsonb_typeof(s->'meetings')='array' THEN s->'meetings'
          ELSE '[]'::jsonb END) m WHERE m->'bookable'='true'::jsonb)),0)
      FROM jsonb_array_elements(p->'services') s)) FROM person),0)::integer
  +(SELECT coalesce(sum(coalesce(list.largest,0)-coalesce(list.shown,0)+CASE WHEN list.shown IS NULL AND list.largest IS NOT NULL
     THEN list.key ELSE 0 END),0)::integer FROM list)
 FROM r
$function$;

DROP FUNCTION appointment_system.public_read_cancellation(jsonb,jsonb);

REVOKE ALL ON FUNCTION appointment_system.public_read_instant(),
 appointment_system.public_read_closure_entry(timestamp with time zone,timestamp with time zone,jsonb),
 appointment_system.public_read_closure_entries(timestamp with time zone),appointment_system.public_read_away(text),
 appointment_system.public_read_closed(),appointment_system.public_read_route_choices(jsonb,jsonb),
 appointment_system.public_read_routes(jsonb,jsonb),appointment_system.public_read_route_cancellation(jsonb,text),
 appointment_system.public_read_promise_route(jsonb,boolean,jsonb,jsonb,jsonb,text),
 appointment_system.booking_promise_route(text,text,text) FROM PUBLIC;

-- The read as these definitions build it (C1 can change `phone_code` for a website whose switch is on), stored now.
SELECT appointment_system.refresh_public_read();
RESET ROLE;
