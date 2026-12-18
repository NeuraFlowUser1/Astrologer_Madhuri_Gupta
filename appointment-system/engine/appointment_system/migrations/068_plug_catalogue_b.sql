-- The room's plug, part B of the catalogue (contract `docs/room-plug.md` section 15.3; room map
-- `04-shared-tools/004-control-room/000-planning/audit/02-room-map.md` section 9.2, the catalogue of record; build map 09
-- sections 11, 12 and 15 rows D6, P-R1, P-R2). In one migration:
--   1. the access record `searched` (staff_access_events.what; only 068 changes this check, CR-S14), and `message:` items
--      in staff_reviews (a failed WhatsApp, SMS or team notice tried again keeps its operation there, as an inbox retry does);
--   2. the six part B rows of plug_actions (the same rows as plug_catalogue.CATALOGUE; a test proves them equal);
--   3. the read helpers, one per screen read, each in one round trip:
--      - studio_site_state: the website's state for its head, Needs a look and Home (both scopes: owner scope every
--        provider, provider scope her own; master-only items only for the team's company identity, plug_master_scope;
--        a client owner's stopped calendar only under room map section 9.6 rule 3; no latest changes, RD-49);
--      - plug_payment_lines (internal) and plug_payments: the payments the website recorded, newest first, with the
--        master's To do (refunds to make read over 063's booking_refund_items, CR-M5, RD-59; payment cases);
--      - plug_inquiries: the inquiries, newest first, and the open one (no reviews, so nobody's notes, RD-49);
--      - plug_booking_search: bookings.find's search by mobile, email or name (owner scope; one `searched` record);
--      - plug_payment_accounts: website.read's accounts part (state, mode, problem, next check; never a key);
--      - studio_move_times: bookings.free_times, a staff helper of both scopes, not 056's public range (CR-M4): exactly
--        the starts entry_studio_appointment_reschedule (063) would accept now for the booking's own provider and
--        length, the next 14 days, booking on or off; the master's moves pass no deadline (RD-60, D6);
--   4. the writes: studio_site_retry (site.retry's engine side, room map section 9.6 rule 4, CR-S8: the item is of its kind,
--      in provider scope of her own provider, never the agency copy for a client, payment items for the master only;
--      a failed `message_jobs` row is queued again as a new row) and plug_refund_close (payments.done's `refund_owed`,
--      ruling P-R2: `outcome` refund_made or no_refund, `closed_at`, `closed_by`; the master only);
--   5. privacy_trace_rows and privacy_remove_day re-made from their running definitions (last made in 064) to trace and
--      remove closed refund items 366 days after they closed (they hold no personal detail; D6);
--   6. the logins' reach: the new functions granted as listed; studio_inbox_review granted back to the company login
--      (the only inbox function 064 revoked that part B calls: inquiries.answered); studio_resolve_time,
--      studio_action_result and entry_studio_action_result dropped (rulings P-R1, B-R 2 and B4-R: no action and no
--      function body calls them, checked by the prosrc search below); read_operation_incidents leaves the company login's
--      reach (ruling B-R 3: site.state does not read incidents; the operator and the monitor keep their own); the reach check;
--   7. chunk 02's security review (3 December 2026; the main agent's rulings): the team's email copy never reaches a
--      client in site.state or site.retry (M1); site.state enforces the key's features too (L3, from 065's
--      plug_leases.features); a client's "Didn't take place" only within 30 days of the start (L1, 4c; its
--      `can_cancel` likewise, 4e); the access
--      records `inquiry_opened` and a close's replay `ranged` (L4, sections 1 and 4d); studio_time_context,
--      control_obligation_summary and company_save_business_settings leave the logins (L2, section 6).
-- No timer, schedule or request-limit scope is added. Every new function is SECURITY DEFINER with the fixed search
-- path, owned by appointment_system_owner, closed to PUBLIC and granted only as listed at the end. Lock order
-- (unchanged): 83124/5 shared, the caller check, 83124/4 shared, then the rows.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- =====================================================================================================
-- 1. The access record `searched` and `message:` review items
-- =====================================================================================================
-- staff_access_events (060:47): `searched` joins the range kinds (no booking; the days searched and the rows found).
-- Security review L4 (DPDP r.8(3)): `inquiry_opened`, an inquiry opened with its whole message (inquiries.list's
-- `open`), names the inquiry in the new column `request_id` and nothing else; the shape check (060:60) is re-made with
-- that one kind added and `request_id` empty for every other kind.
ALTER TABLE appointment_system.staff_access_events ADD COLUMN request_id uuid,
 DROP CONSTRAINT staff_access_events_what_check,
 ADD CONSTRAINT staff_access_events_what_check CHECK(what=ANY(ARRAY['opened','moved','cancelled','found_by_number',
  'looked_up','listed','ranged','month','searched','inquiry_opened'])),
 DROP CONSTRAINT staff_access_events_shape,
 ADD CONSTRAINT staff_access_events_shape CHECK(CASE WHEN what IN ('opened','moved','cancelled','found_by_number','looked_up')
  THEN booking_id IS NOT NULL AND request_id IS NULL AND day_from IS NULL AND day_to IS NULL AND rows IS NULL
  WHEN what='inquiry_opened' THEN request_id IS NOT NULL AND booking_id IS NULL AND day_from IS NULL AND day_to IS NULL
   AND rows IS NULL
  ELSE booking_id IS NULL AND request_id IS NULL AND day_from IS NOT NULL AND day_to IS NOT NULL AND day_to>=day_from
   AND rows IS NOT NULL END);
-- staff_reviews (001): a failed message tried again from the room keeps its operation and revision as an inbox item does.
ALTER TABLE appointment_system.staff_reviews DROP CONSTRAINT staff_reviews_item_key_check,
 ADD CONSTRAINT staff_reviews_item_key_check CHECK(item_key ~ '^(enquiry|payment|delivery|enquiry-delivery|message):[a-f0-9-]{36}$');

-- =====================================================================================================
-- 2. The part B rows of the catalogue (room map section 9.2; the same rows as plug_catalogue.CATALOGUE)
-- =====================================================================================================
INSERT INTO appointment_system.plug_actions(name,kind,scope,roles,features,old_format) VALUES
 ('site.state','read','any','{master,client_owner,client_staff}','{}',false),
 ('site.retry','write','any','{master,client_owner,client_staff}','{bookings.change,inquiries.answer}',false),
 ('bookings.free_times','read','any','{master,client_owner,client_staff}','{bookings.change}',false),
 ('inquiries.list','read','owner','{master,client_owner}','{inquiries.see}',false),
 ('inquiries.answered','write','owner','{master,client_owner}','{inquiries.answer}',false),
 ('payments.list','read','owner','{master,client_owner}','{payments.see}',false);

-- =====================================================================================================
-- 3. The read helpers
-- =====================================================================================================

-- 3a. A failed message the room may send again: a booking's WhatsApp or SMS, or a notice to the team (053), that
-- failed or was reported failed, the newest row of its kind for that booking revision and recipient, and still about
-- the booking as it stands (its revision; a cancellation kind only while cancelled, any other only while confirmed and
-- not started; a payment review always). Internal: never granted.
CREATE FUNCTION appointment_system.plug_message_failed(p_job uuid,p_now timestamptz) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT coalesce((SELECT (j.state='failed' OR j.delivery='failed') AND j.lane='messages' AND j.subject IN ('booking','team')
   AND NOT EXISTS(SELECT 1 FROM appointment_system.message_jobs n WHERE n.id<>j.id AND n.subject=j.subject
    AND n.booking_id IS NOT DISTINCT FROM j.booking_id AND n.provider_id IS NOT DISTINCT FROM j.provider_id
    AND n.revision=j.revision AND n.kind=j.kind AND n.recipient=j.recipient AND n.channel=j.channel
    AND (n.event_key=j.event_key OR n.event_key LIKE 'retry:%') AND (n.created_at,n.id)>(j.created_at,j.id))
   AND (j.subject='team' OR EXISTS(SELECT 1 FROM appointment_system.bookings b WHERE b.id=j.booking_id
    AND (j.kind='paymentReview' OR (b.revision=j.revision AND CASE WHEN j.kind IN ('cancelled','cancelledTeacher')
     THEN b.state='cancelled' ELSE b.state='confirmed' AND b.starts_at>p_now END))))
  FROM appointment_system.message_jobs j WHERE j.id=p_job),false)
$function$;

-- 3b. Every payment line the website recorded (internal; payments.list and site.state's figures): a payment accepted
-- online (its capture's observation) and each refund seen afterwards (each observation that raised the refunded amount
-- of that payment, as a minus line).
CREATE FUNCTION appointment_system.plug_payment_lines() RETURNS TABLE(at timestamptz,key text,kind text,booking_id uuid,
 amount_paise bigint,currency text,payment_id text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT o.observed_at,'paid:'||a.booking_id,'paid',a.booking_id,o.amount_paise,o.currency,a.payment_id
 FROM appointment_system.accepted_payments a JOIN appointment_system.payment_observations o ON o.id=a.observation_id
 UNION ALL
 SELECT x.observed_at,'refund:'||x.id,'refund',a.booking_id,-(x.refunded_paise-x.before),x.currency,a.payment_id
 FROM appointment_system.accepted_payments a CROSS JOIN LATERAL (
  SELECT o.id,o.observed_at,o.currency,o.refunded_paise,coalesce(max(o.refunded_paise) OVER (ORDER BY o.observed_at,o.id
   ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING),0) before
  FROM appointment_system.payment_observations o WHERE o.merchant_id=a.merchant_id AND o.mode=a.mode AND o.payment_id=a.payment_id) x
 WHERE x.refunded_paise>x.before
$function$;

-- 3c. The last 30 days' money, per currency: paid online and refunded (internal).
CREATE FUNCTION appointment_system.plug_payment_figures(p_now timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT coalesce(jsonb_agg(jsonb_build_object('currency',f.currency,'paid_paise',f.paid,'refunded_paise',f.refunded) ORDER BY f.currency),'[]'::jsonb)
 FROM (SELECT l.currency,coalesce(sum(l.amount_paise) FILTER (WHERE l.kind='paid'),0) paid,
   coalesce(-sum(l.amount_paise) FILTER (WHERE l.kind='refund'),0) refunded
  FROM appointment_system.plug_payment_lines() l WHERE l.at>=p_now-interval '30 days' GROUP BY l.currency) f
$function$;

-- 3d. The master's money To do (internal; site.state and payments.list): the refunds to make (063's booking_refund_items
-- still open, each with the refund Razorpay has reported for that payment so far, shown beside it) and the payment cases
-- that need a look (as control_obligation_summary's reviews, 001), oldest first, at most 50 of each.
CREATE FUNCTION appointment_system.plug_money_to_do() RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT jsonb_build_object(
  'refunds',coalesce((SELECT jsonb_agg(jsonb_build_object('reference',b.request_id,'claim_id',
     (SELECT c.id FROM appointment_system.slot_claims c WHERE c.booking_id=b.id),'name',b.full_name,
     'service',b.service_snapshot->>'name','starts_at',b.starts_at,'amount_paise',i.amount_paise,'currency',i.currency,
     'cause',i.cause,'opened_at',i.opened_at,'refund_seen_paise',coalesce((SELECT max(o.refunded_paise)
      FROM appointment_system.accepted_payments a JOIN appointment_system.payment_observations o ON o.merchant_id=a.merchant_id
      AND o.mode=a.mode AND o.payment_id=a.payment_id WHERE a.booking_id=b.id),0)) ORDER BY i.opened_at,i.booking_id)
    FROM (SELECT * FROM appointment_system.booking_refund_items WHERE outcome IS NULL ORDER BY opened_at,booking_id LIMIT 50) i
    JOIN appointment_system.bookings b ON b.id=i.booking_id),'[]'::jsonb),
  'cases',coalesce((SELECT jsonb_agg(jsonb_build_object('case_id',c.id,'reference',b.request_id,'claim_id',
     (SELECT s.id FROM appointment_system.slot_claims s WHERE s.booking_id=b.id),'name',b.full_name,
     'amount_paise',b.amount_paise,'currency',b.currency,'reason',c.reason,'resource_kind',f.kind,
     'resource_status',f.status,'revision',coalesce((SELECT max(r.revision) FROM appointment_system.staff_reviews r
      WHERE r.item_key='payment:'||c.id),0)) ORDER BY c.next_check_at,c.id)
    FROM (SELECT * FROM appointment_system.payment_cases WHERE resolved_at IS NULL ORDER BY next_check_at,id LIMIT 50) c
    JOIN appointment_system.bookings b ON b.id=c.booking_id
    LEFT JOIN appointment_system.financial_resource_states f ON f.booking_id=b.id AND f.resource_id=split_part(c.event_key,':',2)),
   '[]'::jsonb))
$function$;

-- 3e. site.state (room map section 9.2 [CR-S9]): the booking state, the time zone and today, the providers in scope (id,
-- names, status, shown), today's and the next seven days' confirmed bookings in scope, the Needs a look items of room map
-- section 7, and for the master Home's figures. Owner scope reads every provider, provider scope her own. Master only:
-- the refunds to make, the payment cases, Google connections needing approval again, the approvals answered but not
-- installed (this lease's own), the record copies failing, the payment accounts with a problem or waiting, and failed
-- notices to the team. A client owner sees a stopped calendar only on a website with exactly one person who is not
-- archived, and only that person's (room map section 9.6 rule 3); a staff member only her own. The key's features
-- (security review L3, contract section 17) are enforced here as in Python: a client key's items each only with its
-- kind's feature (`google` with bookings.change; `inside_closed_time` and `booking_message` with bookings.see;
-- `inquiries` and `inquiry_message` with inquiries.see) and the counts only with bookings.see, read from the effective
-- features plug_open last judged for this lease (065: plug_leases.features); a lease with none shows no such item.
-- The team's email copy of a booking notice (delivery jobs to `agency`, 053's copy_management_notification) and the
-- agency copy are never a client's item (security review M1, RD-42). No latest changes and no reasons (RD-49). Reads only.
CREATE FUNCTION appointment_system.studio_site_state(p_session text,p_client text,p_origin text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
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
  FROM (SELECT * FROM appointment_system.message_jobs WHERE subject='booking' AND lane='messages'
   AND (state='failed' OR delivery='failed') ORDER BY created_at DESC,id LIMIT 200) j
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

-- 3f. payments.list (owner scope): the master's To do (3d), the last 30 days' figures (3c), and the payment lines,
-- newest first, 100 a page; `p_before` is the last line's cursor (`<time>|<key>`) for the next page.
CREATE FUNCTION appointment_system.plug_payments(p_session text,p_client text,p_origin text,p_before text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE scope jsonb;instant timestamptz:=clock_timestamp();before_at timestamptz;before_key text;page jsonb;more boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind'<>'owner' THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_before IS NOT NULL THEN
  IF p_before !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+(Z|[+-][0-9]{2}:[0-9]{2})\|(paid|refund):[0-9a-f-]{36}$' THEN
   RETURN jsonb_build_object('code','invalid_cursor'); END IF;
  BEGIN before_at:=split_part(p_before,'|',1)::timestamptz;
  EXCEPTION WHEN others THEN RETURN jsonb_build_object('code','invalid_cursor'); END;
  before_key:=split_part(p_before,'|',2);
 END IF;
 SELECT jsonb_agg(jsonb_build_object('key',l.key,'at',l.at,'kind',l.kind,'amount_paise',l.amount_paise,'currency',l.currency,
   'how','online','payment_id',l.payment_id,'reference',b.request_id,'claim_id',(SELECT c.id FROM appointment_system.slot_claims c
    WHERE c.booking_id=b.id),'name',b.full_name,'service',b.service_snapshot->>'name') ORDER BY l.at DESC,l.key DESC),
  count(*)>100 INTO page,more
 FROM (SELECT * FROM appointment_system.plug_payment_lines() x WHERE before_at IS NULL OR (x.at,x.key)<(before_at,before_key)
  ORDER BY x.at DESC,x.key DESC LIMIT 101) l JOIN appointment_system.bookings b ON b.id=l.booking_id;
 IF more THEN page:=page-100; END IF;
 RETURN jsonb_build_object('code','ok','to_do',CASE WHEN appointment_system.plug_master_scope(scope)
   THEN appointment_system.plug_money_to_do() END,'figures',appointment_system.plug_payment_figures(instant),
  'items',coalesce(page,'[]'::jsonb),'next_cursor',CASE WHEN more THEN to_char((page->99->>'at')::timestamptz AT TIME ZONE 'UTC',
   'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')||'|'||(page->99->>'key') END);
END $function$;

-- 3g. inquiries.list (owner scope, the inbox's enquiry capability, 001's staff_actor): the inquiries received, newest
-- first (at most 100), each with whether it was answered (a review recorded) and its review revision, and the open one:
-- the inquiry named, or the newest. No review notes or who wrote them (RD-49). The open one's whole message is a read of
-- a person's details: one access record `inquiry_opened` names it (security review L4; section 1).
CREATE FUNCTION appointment_system.plug_inquiries(p_session text,p_client text,p_origin text,p_request uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE a jsonb;listed jsonb;chosen uuid;opened jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 a:=appointment_system.staff_actor(p_session,p_client,p_origin,'enquiry');
 IF a IS NULL OR a->>'role'<>'client' THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('request_id',x.request_id,'received_at',x.verified_at,'subject',x.payload->>'subject',
   'name',x.payload->>'name','answered',x.revision>0,'revision',x.revision) ORDER BY x.verified_at DESC,x.request_id),'[]'::jsonb)
  INTO listed
 FROM (SELECT e.*,coalesce((SELECT max(r.revision) FROM appointment_system.staff_reviews r WHERE r.item_key='enquiry:'||e.request_id),0) revision
  FROM appointment_system.enquiries e WHERE e.verified_at IS NOT NULL ORDER BY e.verified_at DESC,e.request_id LIMIT 100) x;
 IF p_request IS NOT NULL THEN
  SELECT request_id INTO chosen FROM appointment_system.enquiries WHERE request_id=p_request AND verified_at IS NOT NULL;
  IF NOT FOUND THEN RETURN jsonb_build_object('code','item_unavailable'); END IF;
 ELSE
  SELECT request_id INTO chosen FROM appointment_system.enquiries WHERE verified_at IS NOT NULL
  ORDER BY verified_at DESC,request_id LIMIT 1;
 END IF;
 IF chosen IS NOT NULL THEN
  SELECT jsonb_build_object('request_id',e.request_id,'received_at',e.verified_at,'answered',x.revision>0,'revision',x.revision,
   'enquiry',e.payload) INTO opened
  FROM appointment_system.enquiries e CROSS JOIN LATERAL (SELECT coalesce(max(r.revision),0) revision
   FROM appointment_system.staff_reviews r WHERE r.item_key='enquiry:'||e.request_id) x WHERE e.request_id=chosen;
  IF appointment_system.current_business()->'version'='3'::jsonb THEN
   INSERT INTO appointment_system.staff_access_events(actor,scope_kind,request_id,what)
   VALUES(a->>'actor','owner',chosen,'inquiry_opened');
  END IF;
 END IF;
 RETURN jsonb_build_object('code','ok','items',listed,'open',opened);
END $function$;

-- 3h. The words of a search: lower case, accents removed (decomposed, combining marks U+0300-U+036F dropped).
CREATE FUNCTION appointment_system.plug_search_text(p_text text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $function$
 SELECT lower(regexp_replace(normalize(p_text,NFD),U&'[\0300-\036F]','','g'))
$function$;

-- 3i. bookings.find's search (owner scope, decided in plan section 10.2): exactly one of a mobile (exact, +country
-- code), an email (exact, case-insensitive) or a name of at least three letters (case- and accent-insensitive, any
-- part of the name); bookings from 366 days back to 366 days ahead, held ones that expired left out; at most 50,
-- the latest start first. Each search writes one access record `searched` (the days searched, the rows found).
CREATE FUNCTION appointment_system.plug_booking_search(p_session text,p_client text,p_origin text,p_mobile text,
 p_email text,p_name text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE scope jsonb;spec jsonb;instant timestamptz:=clock_timestamp();first_day date;last_day date;words text;found_rows jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind'<>'owner' THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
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
  WHERE b.state<>'expired' AND b.starts_at>=(first_day::timestamp AT TIME ZONE (spec->>'timezone'))
   AND b.starts_at<((last_day+1)::timestamp AT TIME ZONE (spec->>'timezone'))
   AND CASE WHEN p_mobile IS NOT NULL THEN b.phone=p_mobile
    WHEN p_email IS NOT NULL THEN lower(b.email)=lower(btrim(p_email))
    ELSE appointment_system.plug_search_text(b.full_name) LIKE words END
  ORDER BY b.starts_at DESC,b.id LIMIT 50) x;
 PERFORM appointment_system.record_staff_access(scope,'searched',NULL,first_day,last_day,jsonb_array_length(found_rows));
 RETURN jsonb_build_object('code','ok','items',found_rows);
END $function$;

-- 3j. website.read's accounts part (the master): each person's payment account that is not retired, its state, mode,
-- problem and next check; never the merchant, a key or a credential.
CREATE FUNCTION appointment_system.plug_payment_accounts(p_session text,p_client text,p_origin text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE scope jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind'<>'owner' THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF NOT appointment_system.plug_master_scope(scope) THEN RETURN jsonb_build_object('code','ok','accounts','[]'::jsonb); END IF;
 RETURN jsonb_build_object('code','ok','accounts',coalesce((SELECT jsonb_agg(jsonb_build_object('provider_id',a.provider_id,
   'state',a.state,'mode',a.mode,'problem',a.problem,'next_check_at',a.next_check_at) ORDER BY a.provider_id,a.created_at)
  FROM appointment_system.provider_payment_accounts a WHERE a.state<>'retired'),'[]'::jsonb));
END $function$;

-- 3k. bookings.free_times (CR-M4): the starts a move of this booking would accept now, the next 14 days of the website
-- (today included). Its checks are entry_studio_appointment_reschedule's (063, read from its running definition) in its
-- order, for format 3: the claim in scope, a confirmed booking that has not started with its claim live, its provider not
-- archived; under `legacy_notice` a client's late limits answer as the move does (`late_reschedule_used`,
-- `original_time_review_required`) and its deadline bounds the starts; the master passes no deadline (RD-60). Each start
-- is resource_schedule_starts' for the booking's provider and length, not its own start, and free of every other live
-- claim of that provider (a hold already past its time does not count: the move expires it first, lock_move_capacity).
-- The booking switch is not read: a move works while booking is off. Reads only.
CREATE FUNCTION appointment_system.studio_move_times(p_session text,p_client text,p_origin text,p_claim uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE scope jsonb;spec jsonb;b appointment_system.bookings%ROWTYPE;instant timestamptz;policy_mode text;unlimited boolean;
 late boolean;deadline timestamptz;today date;duration integer;times jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_claim IS NULL THEN RETURN jsonb_build_object('code','invalid_change'); END IF;
 SELECT bk.* INTO b FROM appointment_system.slot_claims s JOIN appointment_system.bookings bk ON bk.id=s.booking_id
 WHERE s.id=p_claim AND appointment_system.staff_sees(scope,bk.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 SELECT p.specification INTO spec FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p
  ON p.version=s.policy_version WHERE s.singleton;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(spec);
 unlimited:=appointment_system.plug_master_scope(scope);
 instant:=clock_timestamp();
 IF b.state<>'confirmed' OR b.starts_at<=instant
  OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL) THEN
  RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived') THEN
  RETURN jsonb_build_object('code','resource_unavailable'); END IF;
 late:=policy_mode='legacy_notice' AND b.starts_at<instant+interval '12 hours' AND NOT unlimited;
 IF late AND (b.preparation->'_legacy_late_reschedule_used'='true'::jsonb OR EXISTS(SELECT 1
  FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND late_exception)) THEN
  RETURN jsonb_build_object('code','late_reschedule_used'); END IF;
 IF late AND b.original_starts_at IS NULL AND b.reschedule_deadline_at IS NULL THEN
  RETURN jsonb_build_object('code','original_time_review_required'); END IF;
 deadline:=CASE WHEN policy_mode='legacy_notice' AND NOT unlimited THEN coalesce(b.reschedule_deadline_at,
  CASE WHEN late THEN b.original_starts_at+interval '14 days' END) END;
 today:=(instant AT TIME ZONE (spec->>'timezone'))::date;
 duration:=(extract(epoch FROM b.ends_at-b.starts_at)/60)::integer;
 SELECT coalesce(jsonb_agg(jsonb_build_object('starts_at',o.starts_at,'ends_at',o.ends_at) ORDER BY o.starts_at),'[]'::jsonb) INTO times
 FROM generate_series(0,13) n CROSS JOIN LATERAL appointment_system.resource_schedule_starts(spec,b.resource_id,duration,
  today+n,instant,deadline) o
 WHERE o.starts_at<>b.starts_at AND NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims c
  LEFT JOIN appointment_system.bookings h ON h.id=c.booking_id
  WHERE c.id<>p_claim AND c.released_at IS NULL AND c.resource_id=b.resource_id
   AND tstzrange(c.starts_at,c.ends_at,'[)')&&tstzrange(o.occupied_start,o.occupied_end,'[)')
   AND NOT (h.state IS NOT DISTINCT FROM 'held' AND h.hold_expires_at<=instant));
 RETURN jsonb_build_object('code','ok','claim_id',p_claim,'provider_id',b.resource_id,'revision',b.revision,
  'starts_at',b.starts_at,'times',times);
END $function$;

-- =====================================================================================================
-- 4. The writes
-- =====================================================================================================

-- 4a. site.retry's engine side (room map section 9.6 rule 4, CR-S8): `delivery:` a booking's email, calendar or record
-- job; `message:` a failed WhatsApp, SMS or team notice (3a); `enquiry-delivery:` an inquiry's email or record job
-- (owner scope only); `payment:` a payment's follow-up (the master only). The item must be of its kind and, in provider
-- scope, of her own provider; a client never reaches the agency copy, the team's email copy of a booking notice
-- (`agency`, security review M1) (RD-42) or a team notice. In owner scope a
-- `delivery:`, `enquiry-delivery:` or `payment:` item is then 001's entry_studio_inbox_retry, unchanged. A `message:`
-- item (any scope) and a `delivery:` item in provider scope (where the inbox has no actor, format 3) follow the same
-- steps here, re-made from entry_studio_inbox_retry's running definition (001): the operation's replay, the item, its
-- revision, the one-minute wait, then the job: a delivery job as 001 does; a message as a new row of the same message
-- (`retry:<operation>`, due now), refused while the message is off or its connection or the day's limit says no.
CREATE FUNCTION appointment_system.studio_site_retry(p_session text,p_client text,p_origin text,p_operation uuid,p_item text,
 p_revision integer,p_note text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE scope jsonb;master boolean;identity uuid;role text;provider text;prior appointment_system.staff_reviews%ROWTYPE;
 current_revision integer;instant timestamptz;b appointment_system.bookings%ROWTYPE;j appointment_system.delivery_jobs%ROWTYPE;
 m appointment_system.message_jobs%ROWTYPE;spec jsonb;limit_value integer;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company','provider']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind' NOT IN ('owner','provider') THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_operation IS NULL OR p_item IS NULL OR p_item !~ '^(payment|delivery|enquiry-delivery|message):[a-f0-9-]{36}$'
  OR p_revision IS NULL OR p_revision<0 OR p_revision>=2147483647 OR coalesce(length(btrim(p_note)),0) NOT BETWEEN 2 AND 1000
  OR p_note ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 master:=appointment_system.plug_master_scope(scope);
 identity:=split_part(p_item,':',2)::uuid;
 IF p_item LIKE 'delivery:%' THEN
  SELECT d.recipient_role,bk.resource_id INTO role,provider FROM appointment_system.delivery_jobs d
   JOIN appointment_system.bookings bk ON bk.id=d.booking_id WHERE d.id=identity;
  IF NOT FOUND OR (role IN ('agency','agency_sheet') AND NOT master) OR NOT appointment_system.staff_sees(scope,provider) THEN
   RETURN jsonb_build_object('code','item_unavailable'); END IF;
 ELSIF p_item LIKE 'enquiry-delivery:%' THEN
  SELECT kind INTO role FROM appointment_system.enquiry_delivery_jobs WHERE id=identity;
  IF NOT FOUND OR scope->>'kind'<>'owner' OR (role='agency_sheet' AND NOT master) THEN
   RETURN jsonb_build_object('code','item_unavailable'); END IF;
 ELSIF p_item LIKE 'payment:%' THEN
  IF NOT master THEN RETURN jsonb_build_object('code','item_unavailable'); END IF;
 ELSE
  SELECT mj.subject,coalesce(bk.resource_id,mj.provider_id) INTO role,provider FROM appointment_system.message_jobs mj
   LEFT JOIN appointment_system.bookings bk ON bk.id=mj.booking_id WHERE mj.id=identity;
  IF NOT FOUND OR role NOT IN ('booking','team') OR (role='team' AND NOT master)
   OR (role='booking' AND NOT appointment_system.staff_sees(scope,provider)) THEN
   RETURN jsonb_build_object('code','item_unavailable'); END IF;
 END IF;
 IF scope->>'kind'='owner' AND p_item NOT LIKE 'message:%' THEN
  RETURN appointment_system.entry_studio_inbox_retry(p_session,p_client,p_origin,p_operation,p_item,p_revision,p_note);
 END IF;
 -- From here: a `message:` item in either scope, or a `delivery:` item in provider scope (001's steps).
 PERFORM pg_advisory_xact_lock(hashtextextended('appointment-staff-review:'||p_item,0));
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 SELECT * INTO prior FROM appointment_system.staff_reviews WHERE operation_id=p_operation;
 IF FOUND THEN
  IF prior.action<>'retry' OR prior.item_key<>p_item OR prior.actor<>scope->>'actor' OR prior.note<>p_note
   OR prior.revision<>p_revision+1 THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN jsonb_build_object('code','retry_queued','revision',prior.revision);
 END IF;
 instant:=clock_timestamp();
 IF p_item LIKE 'delivery:%' THEN
  IF NOT EXISTS(SELECT 1 FROM appointment_system.staff_items('client') WHERE item_key=p_item) THEN
   RETURN jsonb_build_object('code','item_unavailable'); END IF;
 ELSIF NOT appointment_system.plug_message_failed(identity,instant) THEN
  RETURN jsonb_build_object('code','item_unavailable');
 END IF;
 SELECT coalesce(max(revision),0) INTO current_revision FROM appointment_system.staff_reviews WHERE item_key=p_item;
 IF current_revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed'); END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.staff_reviews WHERE item_key=p_item AND action='retry'
  AND created_at>instant-interval '1 minute') THEN RETURN jsonb_build_object('code','retry_wait'); END IF;
 IF p_item LIKE 'delivery:%' THEN
  -- 001's delivery branch, unchanged.
  SELECT * INTO b FROM appointment_system.bookings WHERE id=(SELECT booking_id FROM appointment_system.delivery_jobs WHERE id=identity) FOR SHARE;
  SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=identity FOR UPDATE;
  IF j.state NOT IN ('needs_review','retry_wait','delivery_unknown','pending','processing') OR j.lease_expires_at>instant THEN
   RETURN jsonb_build_object('code','retry_unavailable'); END IF;
  IF appointment_system.is_email_job(j.kind,j.recipient_role) THEN
   IF j.provider_id IS NOT NULL OR (j.first_attempt_at IS NOT NULL AND instant>=j.first_attempt_at+interval '23 hours')
    OR (j.send_deadline_at IS NOT NULL AND j.send_deadline_at<=instant)
    OR (j.kind IN ('booking_ack','booking_details') AND b.starts_at<=instant)
    OR (j.kind<>'payment_review' AND (j.booking_revision<>b.revision OR (j.kind='booking_cancelled' AND b.state<>'cancelled')
     OR (j.kind<>'booking_cancelled' AND b.state<>'confirmed')))
    OR EXISTS(SELECT 1 FROM appointment_system.email_observations o JOIN appointment_system.delivery_jobs d ON d.id=o.job_id
     WHERE d.destination=j.destination AND o.event_type IN ('email.bounced','email.complained','email.suppressed'))
   THEN RETURN jsonb_build_object('code','retry_unavailable'); END IF;
  ELSIF j.kind NOT IN ('booking_calendar','sheet_booking','booking_cancelled') THEN
   RETURN jsonb_build_object('code','retry_unavailable'); END IF;
  UPDATE appointment_system.delivery_jobs SET state='pending',next_attempt_at=instant,lease_token=NULL,lease_expires_at=NULL
  WHERE id=identity;
 ELSE
  SELECT * INTO m FROM appointment_system.message_jobs WHERE id=identity FOR UPDATE;
  spec:=appointment_system.current_business();
  IF m.snapshot IS NULL OR m.template_keys IS NULL
   OR (m.subject<>'team' AND spec#>ARRAY['messages','channels',m.channel] IS DISTINCT FROM 'true'::jsonb)
   OR (m.channel<>'email' AND NOT EXISTS(SELECT 1 FROM appointment_system.message_connections
    WHERE channel=m.channel AND state='ready'))
   OR (m.channel='email' AND NOT EXISTS(SELECT 1 FROM appointment_system.mail_connection WHERE singleton)) THEN
   RETURN jsonb_build_object('code','retry_unavailable'); END IF;
  IF m.channel<>'email' THEN
   limit_value:=CASE WHEN appointment_system.bounded_integer(spec#>'{messages,daily_limit}',1,5000)
    THEN (spec#>>'{messages,daily_limit}')::integer END;
   IF limit_value IS NULL OR appointment_system.message_day_count()>=limit_value THEN
    RETURN jsonb_build_object('code','retry_unavailable'); END IF;
  END IF;
  INSERT INTO appointment_system.message_jobs(subject,booking_id,request_id,provider_id,revision,event_key,kind,recipient,channel,
   lane,language,message_state,template_keys,pack_revision,snapshot,state,next_attempt_at)
  VALUES(m.subject,m.booking_id,m.request_id,m.provider_id,m.revision,'retry:'||p_operation,m.kind,m.recipient,m.channel,
   m.lane,m.language,m.message_state,m.template_keys,m.pack_revision,m.snapshot,'pending',instant);
 END IF;
 INSERT INTO appointment_system.staff_reviews(operation_id,item_key,revision,actor,note,action)
 VALUES(p_operation,p_item,current_revision+1,scope->>'actor',p_note,'retry');
 RETURN jsonb_build_object('code','retry_queued','revision',current_revision+1);
EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
END $function$;

-- 4b. payments.done's `refund_owed` (ruling P-R2, RD-59): the master closes a refund to make (063's booking_refund_items)
-- with `refund_made` or `no_refund`; `closed_at` and `closed_by` (the team's actor) are written once. The same outcome
-- again answers what was saved; another outcome is `request_conflict`. A client never closes one (`item_unavailable`).
CREATE FUNCTION appointment_system.plug_refund_close(p_session text,p_client text,p_origin text,p_operation uuid,
 p_reference uuid,p_outcome text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE scope jsonb;item appointment_system.booking_refund_items%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind'<>'owner' THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_operation IS NULL OR p_reference IS NULL OR p_outcome IS NULL OR p_outcome NOT IN ('refund_made','no_refund') THEN
  RETURN jsonb_build_object('code','invalid_request'); END IF;
 IF NOT appointment_system.plug_master_scope(scope) THEN RETURN jsonb_build_object('code','item_unavailable'); END IF;
 SELECT i.* INTO item FROM appointment_system.booking_refund_items i JOIN appointment_system.bookings b ON b.id=i.booking_id
 WHERE b.request_id=p_reference FOR UPDATE OF i;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','item_unavailable'); END IF;
 IF item.outcome IS NOT NULL THEN
  IF item.outcome<>p_outcome THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN jsonb_build_object('code','refund_closed','reference',p_reference,'outcome',item.outcome,'closed_at',item.closed_at);
 END IF;
 UPDATE appointment_system.booking_refund_items SET outcome=p_outcome,closed_at=clock_timestamp(),closed_by=scope->>'actor'
 WHERE booking_id=item.booking_id RETURNING * INTO item;
 RETURN jsonb_build_object('code','refund_closed','reference',p_reference,'outcome',item.outcome,'closed_at',item.closed_at);
END $function$;

-- 4c. Re-made from the running definition on a database migrated to 067 (pg_get_functiondef; last text 063 5g, as lane
-- D left it). Only change (security review L1, the main agent's ruling of 3 December 2026): on format 3 a client role
-- (not the master, plug_master_scope) marks a booking "Didn't take place" only within 30 days after its start; later
-- it answers `cancel_too_late` (409 through the plug, contract section 19), checked right after `cancel_not_started`, so a
-- replay, a changed revision or a gone booking answer as before. The master has no limit (RD-60).
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_appointment_cancel(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE policy_mode text; policy_version text; prior_state jsonb; result_state jsonb; actor text;old appointment_system.staff_appointment_actions%ROWTYPE;b appointment_system.bookings%ROWTYPE;
 booking uuid;context uuid;instant timestamptz;guidance text;spec jsonb;snapshot jsonb;old_snapshot jsonb;scope jsonb;
 format3 boolean;started boolean;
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
 format3:=spec->'version'='3'::jsonb;
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 SELECT * INTO old FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.action<>'cancel' OR old.actor IS DISTINCT FROM actor OR old.claim_id IS DISTINCT FROM p_claim OR old.previous_revision IS DISTINCT FROM p_revision OR old.reason IS DISTINCT FROM p_reason THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN jsonb_build_object('code','cancelled','revision',old.revision,'policy_guidance',old.policy_guidance)
   ||CASE WHEN format3 THEN jsonb_build_object('did_not_take_place',coalesce((SELECT cancelled_at>=old.starts_at
     FROM appointment_system.bookings WHERE id=old.booking_id),false)) ELSE '{}'::jsonb END;
 END IF;
 SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR UPDATE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 instant:=clock_timestamp();
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed'); END IF;
 IF b.state<>'confirmed' OR (NOT format3 AND policy_mode='legacy_notice' AND b.starts_at<=instant) OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL) THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 IF format3 AND b.starts_at>instant AND NOT appointment_system.plug_master_scope(scope) THEN
  RETURN jsonb_build_object('code','cancel_not_started'); END IF;
 IF format3 AND b.starts_at+interval '30 days'<instant AND NOT appointment_system.plug_master_scope(scope) THEN
  RETURN jsonb_build_object('code','cancel_too_late'); END IF;
 started:=format3 AND b.starts_at<=instant;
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
 WHERE b.service_snapshot->>'meeting'='google_meet' AND NOT started
 ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
 SELECT gen_random_uuid(),b.id,'sheet_booking',role,b.revision+1,snapshot FROM (VALUES('client_sheet'),('agency_sheet')) roles(role);
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision)
 SELECT gen_random_uuid(),b.id,'booking_cancelled',role,b.revision+1 FROM (VALUES('customer'),('client')) roles(role) WHERE (role<>'customer' OR b.email IS NOT NULL) AND NOT started;
 IF format3 AND b.payment_method='online' AND b.amount_paise>0
  AND EXISTS(SELECT 1 FROM appointment_system.accepted_payments WHERE booking_id=b.id)
  AND NOT EXISTS(SELECT 1 FROM appointment_system.payment_observations o JOIN appointment_system.accepted_payments a
   ON a.booking_id=o.booking_id AND a.payment_id=o.payment_id AND a.merchant_id=o.merchant_id AND a.mode=o.mode
   WHERE o.booking_id=b.id AND o.status='refunded' AND o.amount_paise>0 AND o.refunded_paise=o.amount_paise) THEN
  INSERT INTO appointment_system.booking_refund_items(booking_id,operation_id,cause,amount_paise,currency)
  VALUES(b.id,p_operation,CASE WHEN started THEN 'did_not_take_place' ELSE 'cancelled' END,b.amount_paise,b.currency)
  ON CONFLICT(booking_id) DO NOTHING;
 END IF;
 PERFORM appointment_system.record_staff_access(scope,'cancelled',b.id,NULL,NULL,NULL);
 RETURN jsonb_build_object('code','cancelled','revision',b.revision+1,'policy_guidance',guidance)
  ||CASE WHEN format3 THEN jsonb_build_object('did_not_take_place',started) ELSE '{}'::jsonb END;
END $function$;

-- 4d. Re-made from the running definition on a database migrated to 067 (pg_get_functiondef; last text 063 section 3,
-- as lane D left it). Only change (security review L4, DPDP r.8(3)): a format 3 replay (`existing`) that lists anyone in
-- `booked` writes the access record `ranged` for the range's days and the rows listed, as the first call does; a replay
-- that lists no one writes nothing, as the first call does.
CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_close_resource(p_session text, p_client text, p_origin text, p_operation uuid, p_reason text, p_start timestamp with time zone, p_end timestamp with time zone, p_resource text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor text;scope jsonb;spec jsonb;targets text[];target text;ids uuid[]:=ARRAY[]::uuid[];claim uuid;old appointment_system.resource_closure_actions%ROWTYPE;replay boolean:=false;
 part tstzrange;booked jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 actor:=scope->>'actor';
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 spec:=appointment_system.current_business();
 IF spec->'version' NOT IN ('2'::jsonb,'3'::jsonb) OR p_operation IS NULL OR p_resource IS NULL
 OR p_start IS NULL OR p_end IS NULL OR NOT isfinite(p_start) OR NOT isfinite(p_end)
 OR p_end<=p_start OR p_end<=clock_timestamp() OR p_end-p_start>interval '31 days'
 OR p_end>clock_timestamp()+interval '366 days' OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500
 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
 -- Her own provider only: `*` and another provider answer as an unknown provider does (contract section 15.2).
 IF scope->>'kind'='provider' AND p_resource IS DISTINCT FROM scope->>'provider_id' THEN
  RETURN jsonb_build_object('code','invalid_resource'); END IF;
 IF spec->'version'='3'::jsonb THEN
  -- Format 3 takes the operation lock first, so a saved operation is found before its targets are
  -- judged: a replay answers what was saved even after she was archived, as a move does (review R-1).
  PERFORM pg_advisory_xact_lock(hashtextextended('staff-calendar-operation:'||p_operation::text,0));
  SELECT array_agg(r->>'id' ORDER BY r->>'id') INTO targets FROM jsonb_array_elements(spec->'providers') r
  WHERE (p_resource='*' OR r->>'id'=p_resource) AND r->>'status'<>'archived';
  replay:=EXISTS(SELECT 1 FROM appointment_system.resource_closure_actions WHERE operation_id=p_operation);
 ELSE
 SELECT array_agg(r->>'id' ORDER BY r->>'id') INTO targets FROM jsonb_array_elements(spec->'resources') r
 WHERE p_resource='*' OR r->>'id'=p_resource;
 END IF;
 IF coalesce(array_length(targets,1),0)=0 AND NOT replay THEN RETURN jsonb_build_object('code','invalid_resource'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-calendar-operation:'||p_operation::text,0));
 SELECT * INTO old FROM appointment_system.resource_closure_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.resource_selector IS DISTINCT FROM p_resource OR old.reason IS DISTINCT FROM p_reason OR old.starts_at IS DISTINCT FROM p_start OR old.ends_at IS DISTINCT FROM p_end THEN
   RETURN jsonb_build_object('code','request_conflict'); END IF;
  IF old.providers IS NOT NULL THEN
   booked:=appointment_system.closure_booked(scope,old.providers,old.starts_at,old.ends_at);
   IF jsonb_array_length(booked)>0 THEN
    PERFORM appointment_system.record_staff_access(scope,'ranged',NULL,(old.starts_at AT TIME ZONE (spec->>'timezone'))::date,
     ((old.ends_at-interval '1 microsecond') AT TIME ZONE (spec->>'timezone'))::date,jsonb_array_length(booked));
   END IF;
   RETURN jsonb_build_object('code','existing','claim_ids',old.claim_ids,
    'active',EXISTS(SELECT 1 FROM unnest(old.providers) covered(provider) WHERE NOT covered.provider=ANY(old.reopened_providers)),
    'booked',booked);
  END IF;
  RETURN jsonb_build_object('code','existing','claim_ids',old.claim_ids,'active',NOT EXISTS(SELECT 1 FROM unnest(old.claim_ids) AS owned(claim_id) LEFT JOIN appointment_system.slot_claims c ON c.id=owned.claim_id WHERE c.id IS NULL OR c.released_at IS NOT NULL));
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.staff_calendar_actions WHERE operation_id=p_operation) THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
 PERFORM appointment_system.lock_capacity_window(p_start,p_end);
 PERFORM appointment_system.expire_relevant(p_start,p_end);
 IF spec->'version'='3'::jsonb THEN
  -- RD-50: the free parts only, provider by provider in id order (targets is sorted), each under its provider's lock.
  FOREACH target IN ARRAY targets LOOP
   PERFORM pg_advisory_xact_lock(hashtextextended('closure-resource:'||target,0));
   FOR part IN SELECT free.part FROM unnest(tstzmultirange(tstzrange(p_start,p_end,'[)'))
     -coalesce((SELECT range_agg(tstzrange(c.starts_at,c.ends_at,'[)')) FROM appointment_system.slot_claims c
       WHERE c.resource_id=target AND c.released_at IS NULL AND tstzrange(c.starts_at,c.ends_at,'[)')&&tstzrange(p_start,p_end,'[)')),
      '{}'::tstzmultirange)) AS free(part) ORDER BY lower(free.part) LOOP
    claim:=gen_random_uuid();ids:=array_append(ids,claim);
    INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(claim,p_reason,lower(part),upper(part),target);
   END LOOP;
  END LOOP;
  INSERT INTO appointment_system.resource_closure_actions(operation_id,actor,resource_selector,reason,starts_at,ends_at,claim_ids,providers)
   VALUES(p_operation,actor,p_resource,p_reason,p_start,p_end,ids,targets);
  booked:=appointment_system.closure_booked(scope,targets,p_start,p_end);
  IF jsonb_array_length(booked)>0 THEN
   PERFORM appointment_system.record_staff_access(scope,'ranged',NULL,(p_start AT TIME ZONE (spec->>'timezone'))::date,
    ((p_end-interval '1 microsecond') AT TIME ZONE (spec->>'timezone'))::date,jsonb_array_length(booked));
  END IF;
  RETURN jsonb_build_object('code','closed','claim_ids',ids,'active',true,'booked',booked);
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE released_at IS NULL AND resource_id=ANY(targets)
  AND tstzrange(starts_at,ends_at,'[)')&&tstzrange(p_start,p_end,'[)')) THEN RETURN jsonb_build_object('code','time_already_reserved'); END IF;
 BEGIN
  FOREACH target IN ARRAY targets LOOP
   claim:=gen_random_uuid();ids:=array_append(ids,claim);
   INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(claim,p_reason,p_start,p_end,target);
  END LOOP;
  INSERT INTO appointment_system.resource_closure_actions(operation_id,actor,resource_selector,reason,starts_at,ends_at,claim_ids)
   VALUES(p_operation,actor,p_resource,p_reason,p_start,p_end,ids);
 EXCEPTION WHEN exclusion_violation THEN RETURN jsonb_build_object('code','time_already_reserved'); END;
 RETURN jsonb_build_object('code','closed','claim_ids',ids,'active',true);
END $function$;

-- 4e. Re-made from the running definition on a database migrated to 068 (pg_get_functiondef; last text 063 5j, as lane
-- D left it). Only change (the security re-check's N2, CLAUDE.md rule 10.11): a client role's `can_cancel` is true only
-- from the start to 30 days after it, exactly when 4c's cancel accepts it (`cancel_too_late` later), so the room never
-- offers a cancel the engine refuses; the master's is unchanged.
CREATE OR REPLACE FUNCTION appointment_system.staff_appointment_answer(p_scope jsonb, p_claim uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE b appointment_system.bookings%ROWTYPE; spec jsonb; mode text; active boolean; live boolean;
BEGIN
 SELECT booking.* INTO b FROM appointment_system.bookings booking JOIN appointment_system.slot_claims s ON s.booking_id=booking.id
 WHERE s.id=p_claim AND appointment_system.staff_sees(p_scope,s.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 spec:=appointment_system.current_business();mode:=appointment_system.appointment_change_mode(spec);
 active:=b.state='confirmed' AND (mode='staff_discretion' OR b.starts_at>clock_timestamp()) AND EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL);
 live:=b.state='confirmed' AND EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL);
 RETURN jsonb_build_object('appointment_changes',mode,'code','ok','claim_id',p_claim,'revision',b.revision,'state',b.state,'name',b.full_name,
 'service',b.service_snapshot->>'name','reference',b.request_id,'starts_at',b.starts_at,'ends_at',b.ends_at,
 'can_cancel',CASE WHEN spec->'version'='3'::jsonb
  THEN live AND (appointment_system.plug_master_scope(p_scope) OR (b.starts_at<=clock_timestamp()
   AND b.starts_at+interval '30 days'>=clock_timestamp())) ELSE active END,
 'can_reschedule',CASE WHEN spec->'version'='3'::jsonb
  THEN live AND b.starts_at>clock_timestamp() AND EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived')
  ELSE active AND (mode='legacy_notice' OR EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'resources') r WHERE r->>'id'=b.resource_id)) END,
 'policy_guidance',CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' WHEN mode='staff_discretion' THEN 'staff_decision' WHEN EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND action='reschedule') THEN 'staff_review' WHEN b.starts_at>=clock_timestamp()+interval '24 hours' THEN 'full_refund_review'
 WHEN b.starts_at>=clock_timestamp()+interval '12 hours' THEN 'staff_review' ELSE 'late_reschedule_review' END)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name','payment_method',b.payment_method) ELSE '{}'::jsonb END
 ||CASE WHEN b.service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_for',b.booking_for)
   ||appointment_system.staff_booking_facts(b,p_scope,clock_timestamp()) ELSE '{}'::jsonb END;
END $function$;

-- =====================================================================================================
-- 5. The records policy message-traces-v1 traces and removes closed refund items (D6)
-- =====================================================================================================
-- Re-made from the running definition on a database migrated to 067 (last text 064 section 2; read with
-- pg_get_functiondef). Only change: the closed refund items (063's booking_refund_items, no personal detail) are traced
-- by the day they closed and removed 366 days later; an open item is never traced.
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
  UNION ALL SELECT (greatest(s.expires_at,coalesce(s.revoked_at,s.expires_at)) AT TIME ZONE 'UTC')::date,'provider_sessions',s.token_digest,to_jsonb(s)::text
   FROM appointment_system.provider_sessions s WHERE s.revoked_at IS NOT NULL OR s.expires_at<p_cutoff
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'company_account_events',e.id::text,to_jsonb(e)::text
   FROM appointment_system.company_account_events e
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'company_security_events',e.attempt_id::text,to_jsonb(e)::text
   FROM appointment_system.company_security_events e
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'company_login_attempts',a.id::text,to_jsonb(a)::text
   FROM appointment_system.company_login_attempts a WHERE a.consumed_at IS NOT NULL OR a.expires_at<p_cutoff
  UNION ALL SELECT (greatest(s.expires_at,coalesce(s.revoked_at,s.expires_at)) AT TIME ZONE 'UTC')::date,'control_company_sessions',s.token_hash,to_jsonb(s)::text
   FROM appointment_system.control_company_sessions s WHERE s.revoked_at IS NOT NULL OR s.expires_at<p_cutoff
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'staff_access_events',e.id::text,to_jsonb(e)::text
   FROM appointment_system.staff_access_events e
  UNION ALL SELECT (q.received_at AT TIME ZONE 'UTC')::date,'plug_requests',q.jti_digest,to_jsonb(q)::text
   FROM appointment_system.plug_requests q
  UNION ALL SELECT (coalesce(l.ended_at,least(l.ends_at,l.last_used_at+interval '30 minutes')) AT TIME ZONE 'UTC')::date,'plug_leases',l.id::text,to_jsonb(l)::text
   FROM appointment_system.plug_leases l WHERE l.ended_at IS NOT NULL OR least(l.ends_at,l.last_used_at+interval '30 minutes')<p_cutoff
  UNION ALL SELECT (o.signed_out_at AT TIME ZONE 'UTC')::date,'plug_sign_outs',o.sid,to_jsonb(o)::text
   FROM appointment_system.plug_sign_outs o
  UNION ALL SELECT (r.closed_at AT TIME ZONE 'UTC')::date,'booking_refund_items',r.booking_id::text,to_jsonb(r)::text
   FROM appointment_system.booking_refund_items r WHERE r.outcome IS NOT NULL
 )
 SELECT appointment_system.privacy_day_target('message-traces',r.d),r.d,r.s,r.k,encode(sha256(convert_to(r.body,'UTF8')),'hex')
 FROM rows r,limit_day l WHERE r.d<l.first_kept
$function$;

-- Re-made from the running definition on a database migrated to 067 (last text 064 section 2). Only change: the
-- source `booking_refund_items` (closed items only, as privacy_trace_rows traces them).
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
   WHEN 'provider_sessions' THEN DELETE FROM appointment_system.provider_sessions WHERE token_digest=ANY(chosen.keys);
   WHEN 'company_account_events' THEN DELETE FROM appointment_system.company_account_events WHERE id::text=ANY(chosen.keys);
   WHEN 'company_security_events' THEN DELETE FROM appointment_system.company_security_events WHERE attempt_id::text=ANY(chosen.keys);
   WHEN 'company_login_attempts' THEN DELETE FROM appointment_system.company_login_attempts WHERE id::text=ANY(chosen.keys);
   WHEN 'control_company_sessions' THEN DELETE FROM appointment_system.control_company_sessions WHERE token_hash=ANY(chosen.keys);
   WHEN 'staff_access_events' THEN DELETE FROM appointment_system.staff_access_events WHERE id::text=ANY(chosen.keys);
   WHEN 'plug_requests' THEN DELETE FROM appointment_system.plug_requests WHERE jti_digest=ANY(chosen.keys);
   WHEN 'plug_leases' THEN DELETE FROM appointment_system.plug_leases WHERE id::text=ANY(chosen.keys);
   WHEN 'plug_sign_outs' THEN DELETE FROM appointment_system.plug_sign_outs WHERE sid=ANY(chosen.keys);
   WHEN 'booking_refund_items' THEN DELETE FROM appointment_system.booking_refund_items WHERE outcome IS NOT NULL
    AND booking_id::text=ANY(chosen.keys);
  END CASE;
  GET DIAGNOSTICS changed=ROW_COUNT;removed:=removed+changed;
 END LOOP;
 RETURN removed;
END $function$;

-- =====================================================================================================
-- 6. The logins' reach (contract section 6): exactly what the plug, the approval page and the publisher call
-- =====================================================================================================
REVOKE ALL ON FUNCTION appointment_system.plug_message_failed(uuid,timestamp with time zone),
 appointment_system.plug_payment_lines(),
 appointment_system.plug_payment_figures(timestamp with time zone),
 appointment_system.plug_money_to_do(),
 appointment_system.studio_site_state(text,text,text),
 appointment_system.plug_payments(text,text,text,text),
 appointment_system.plug_inquiries(text,text,text,uuid),
 appointment_system.plug_search_text(text),
 appointment_system.plug_booking_search(text,text,text,text,text,text),
 appointment_system.plug_payment_accounts(text,text,text),
 appointment_system.studio_move_times(text,text,text,uuid),
 appointment_system.studio_site_retry(text,text,text,uuid,text,integer,text),
 appointment_system.plug_refund_close(text,text,text,uuid,uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.studio_site_state(text,text,text),
 appointment_system.plug_payments(text,text,text,text),
 appointment_system.plug_inquiries(text,text,text,uuid),
 appointment_system.plug_booking_search(text,text,text,text,text,text),
 appointment_system.plug_payment_accounts(text,text,text),
 appointment_system.studio_move_times(text,text,text,uuid),
 appointment_system.studio_site_retry(text,text,text,uuid,text,integer,text),
 appointment_system.plug_refund_close(text,text,text,uuid,uuid,text),
 appointment_system.studio_inbox_review(text,text,text,uuid,text,integer,text) TO appointment_system_company_access;
GRANT EXECUTE ON FUNCTION appointment_system.studio_site_state(text,text,text),
 appointment_system.studio_move_times(text,text,text,uuid),
 appointment_system.studio_site_retry(text,text,text,uuid,text,integer,text) TO appointment_system_provider_access;
-- Rulings P-R1, B-R (2) and B4-R: no part A or part B action calls them any more, in either scope
-- (bookings.resolve_time and bookings.action_result left the catalogue; site.state reads the time zone and today
-- itself; a retry with the same operation replays, contract section 16), and no function body calls them (the prosrc
-- search below; entry_studio_action_result, 063 1b, was called only by studio_action_result). Dropped (rule 8.5).
DROP FUNCTION appointment_system.studio_resolve_time(text,text,text,text,text);
DROP FUNCTION appointment_system.studio_action_result(text,text,text,uuid);
DROP FUNCTION appointment_system.entry_studio_action_result(text,text,text,uuid);
DO $check$
DECLARE dropped text[]:=ARRAY['studio_resolve_time','studio_action_result','entry_studio_action_result']; found text;
BEGIN
 SELECT string_agg(p.oid::regprocedure::text||' names '||d,'; ' ORDER BY 1) INTO found
 FROM pg_proc p CROSS JOIN unnest(dropped) d
 WHERE p.pronamespace='appointment_system'::regnamespace
  AND p.prosrc ~ ('(^|[^A-Za-z0-9_$])(appointment_system\.)?'||d||'([^A-Za-z0-9_$]|$)');
 IF found IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='068 prosrc check: '||found; END IF;
 IF EXISTS(SELECT 1 FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname=ANY(dropped)) THEN
  RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='068 prosrc check: a dropped function remains'; END IF;
END $check$;
-- Ruling B-R (3): site.state carries no incidents (room map section 9.2); the operator and the monitor read them through
-- their own logins.
REVOKE EXECUTE ON FUNCTION appointment_system.read_operation_incidents(text) FROM appointment_system_company_access;
-- Security review L2 (least privilege, rule 8.5; the main agent's ruling of 3 December 2026): no plug action, no engine
-- or tool code and no function body calls these any more (a prosrc search on 068 before this block and a code search
-- found none): site.state reads the time zone and today itself; the support status's obligation summary has no reader;
-- every save through the plug is format 3 (company_save_settings), so a version 1/2 save has no caller. The functions
-- stay (the owner's own) and leave the logins.
REVOKE EXECUTE ON FUNCTION appointment_system.studio_time_context(text,text,text)
 FROM appointment_system_company_access,appointment_system_provider_access;
REVOKE EXECUTE ON FUNCTION appointment_system.control_obligation_summary(text),
 appointment_system.company_save_business_settings(text,text,uuid,bigint,jsonb,text) FROM appointment_system_company_access;

-- =====================================================================================================
-- 7. The catalogue check of every login's reach (as 064's): the company and provider logins execute exactly their
-- lists, the old staff login nothing; no function of the schema is executable by PUBLIC.
-- =====================================================================================================
-- company login (64): authorize_resource_operation, begin_google_workbook_create, claim_google_resource_refresh, claim_google_resource_refresh, claim_google_workbook_v2, company_business_settings, company_provider_profile, company_save_settings, company_sheet_recheck, connect_resource_link_context, consume_resource_consent, control_claim_probe, control_claim_publication, control_command, control_command_result, control_control_status, control_finish_publication, control_probe_retry, control_record_probe, finish_google_resource_refresh, finish_google_workbook, finish_resource_consent, issue_resource_connect_link, issue_resource_owner_link, owner_resource_link_context, pending_resource_consents, plug_attempt_lease, plug_booking_search, plug_end_lease, plug_hello_facts, plug_inquiries, plug_open, plug_payment_accounts, plug_payments, plug_providers, plug_record, plug_refund_close, plug_settings, plug_sheet_status, plug_sign_out, record_operation_incident, resource_connection_status, save_provider_profile, stage_resource_consent, start_connect_resource_consent, start_owner_resource_consent, studio_appointment_cancel, studio_appointment_detail, studio_appointment_reschedule, studio_booking_by_number, studio_booking_lookup, studio_calendar_close_resource, studio_calendar_list, studio_calendar_month, studio_calendar_range, studio_calendar_reopen, studio_inbox_refund_verified, studio_inbox_resource_reviewed, studio_inbox_review, studio_move_times, studio_site_retry, studio_site_state, studio_support_change, validate_caller
-- provider login (13): studio_appointment_cancel, studio_appointment_detail, studio_appointment_reschedule, studio_booking_by_number, studio_calendar_close_resource, studio_calendar_list, studio_calendar_month, studio_calendar_range, studio_calendar_reopen, studio_move_times, studio_site_retry, studio_site_state, validate_caller
-- staff login (0): 
DO $check$
DECLARE expected jsonb:='{"company":["appointment_system.authorize_resource_operation(text,text,text,text)","appointment_system.begin_google_workbook_create(text,uuid,uuid)","appointment_system.claim_google_resource_refresh(text)","appointment_system.claim_google_resource_refresh(text,uuid)","appointment_system.claim_google_workbook_v2(text,text)","appointment_system.company_business_settings(text)","appointment_system.company_provider_profile(text,text)","appointment_system.company_save_settings(text,text,uuid,bigint,jsonb,text)","appointment_system.company_sheet_recheck(text,text,uuid,text,text,uuid,bigint,text)","appointment_system.connect_resource_link_context(uuid,text)","appointment_system.consume_resource_consent(text,text,text)","appointment_system.control_claim_probe()","appointment_system.control_claim_publication()","appointment_system.control_command_result(text,uuid)","appointment_system.control_command(text,text,uuid,uuid,bigint,boolean,text,text)","appointment_system.control_control_status(text)","appointment_system.control_finish_publication(uuid,uuid,jsonb,text)","appointment_system.control_probe_retry(uuid,uuid,text)","appointment_system.control_record_probe(uuid,jsonb)","appointment_system.finish_google_resource_refresh(text,uuid,bigint,bigint,uuid,text,timestamp with time zone,jsonb,text)","appointment_system.finish_google_workbook(text,uuid,text)","appointment_system.finish_resource_consent(text,text,text,uuid)","appointment_system.issue_resource_connect_link(text,text,uuid,text,text,text,text)","appointment_system.issue_resource_owner_link(text,text,uuid,text,uuid,text,text,text)","appointment_system.owner_resource_link_context(uuid,text)","appointment_system.pending_resource_consents(text)","appointment_system.plug_attempt_lease(uuid)","appointment_system.plug_booking_search(text,text,text,text,text,text)","appointment_system.plug_end_lease(uuid,text)","appointment_system.plug_hello_facts()","appointment_system.plug_inquiries(text,text,text,uuid)","appointment_system.plug_open(text,uuid,text,text,text[],text,timestamp with time zone,timestamp with time zone,timestamp with time zone,text[],text,uuid,uuid,uuid,uuid,text,text,text,jsonb,text,text[],bigint)","appointment_system.plug_payment_accounts(text,text,text)","appointment_system.plug_payments(text,text,text,text)","appointment_system.plug_providers(text)","appointment_system.plug_record(text,text)","appointment_system.plug_refund_close(text,text,text,uuid,uuid,text)","appointment_system.plug_settings(text)","appointment_system.plug_sheet_status(text,text[])","appointment_system.plug_sign_out(text,uuid,text,text,text,timestamp with time zone,text[],text[])","appointment_system.record_operation_incident(uuid,text,text,text,integer)","appointment_system.resource_connection_status(text,text,text)","appointment_system.save_provider_profile(text,text,uuid,text,bigint,jsonb,text)","appointment_system.stage_resource_consent(text,uuid,text,text,text,text,jsonb,timestamp with time zone)","appointment_system.start_connect_resource_consent(uuid,text,uuid,text,text,text,uuid,text)","appointment_system.start_owner_resource_consent(uuid,text,uuid,text,text,text,uuid,text)","appointment_system.studio_appointment_cancel(text,text,text,uuid,uuid,integer,text)","appointment_system.studio_appointment_detail(text,text,text,uuid)","appointment_system.studio_appointment_reschedule(text,text,text,uuid,uuid,integer,text,timestamp with time zone)","appointment_system.studio_booking_by_number(text,text,text,text)","appointment_system.studio_booking_lookup(text,text,text,uuid)","appointment_system.studio_calendar_close_resource(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone,text)","appointment_system.studio_calendar_list(text,text,text,date,uuid)","appointment_system.studio_calendar_month(text,text,text,date)","appointment_system.studio_calendar_range(text,text,text,date,date)","appointment_system.studio_calendar_reopen(text,text,text,uuid,uuid,text)","appointment_system.studio_inbox_refund_verified(text,text,text,uuid,text,integer,text)","appointment_system.studio_inbox_resource_reviewed(text,text,text,uuid,text,integer,text)","appointment_system.studio_inbox_review(text,text,text,uuid,text,integer,text)","appointment_system.studio_move_times(text,text,text,uuid)","appointment_system.studio_site_retry(text,text,text,uuid,text,integer,text)","appointment_system.studio_site_state(text,text,text)","appointment_system.studio_support_change(text,text,text,uuid,uuid,integer,text,text,text,text,text)","appointment_system.validate_caller(uuid,text,text,integer)"],"provider":["appointment_system.studio_appointment_cancel(text,text,text,uuid,uuid,integer,text)","appointment_system.studio_appointment_detail(text,text,text,uuid)","appointment_system.studio_appointment_reschedule(text,text,text,uuid,uuid,integer,text,timestamp with time zone)","appointment_system.studio_booking_by_number(text,text,text,text)","appointment_system.studio_calendar_close_resource(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone,text)","appointment_system.studio_calendar_list(text,text,text,date,uuid)","appointment_system.studio_calendar_month(text,text,text,date)","appointment_system.studio_calendar_range(text,text,text,date,date)","appointment_system.studio_calendar_reopen(text,text,text,uuid,uuid,text)","appointment_system.studio_move_times(text,text,text,uuid)","appointment_system.studio_site_retry(text,text,text,uuid,text,integer,text)","appointment_system.studio_site_state(text,text,text)","appointment_system.validate_caller(uuid,text,text,integer)"],"staff":[]}'::jsonb; found text;
BEGIN
 SELECT string_agg(p.oid::regprocedure::text,', ' ORDER BY 1) INTO found FROM pg_proc p
  WHERE p.pronamespace='appointment_system'::regnamespace AND has_function_privilege('public',p.oid,'EXECUTE');
 IF found IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='068 reach check: PUBLIC executes '||found; END IF;
 SELECT string_agg(x,', ' ORDER BY x) INTO found FROM (
  (SELECT p.oid::regprocedure::text x FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_company_access',p.oid,'EXECUTE')
   EXCEPT SELECT jsonb_array_elements_text(expected->'company'))
  UNION ALL (SELECT jsonb_array_elements_text(expected->'company')
   EXCEPT SELECT p.oid::regprocedure::text FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_company_access',p.oid,'EXECUTE'))) d;
 IF found IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='068 reach check (company login): '||found; END IF;
 SELECT string_agg(x,', ' ORDER BY x) INTO found FROM (
  (SELECT p.oid::regprocedure::text x FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_provider_access',p.oid,'EXECUTE')
   EXCEPT SELECT jsonb_array_elements_text(expected->'provider'))
  UNION ALL (SELECT jsonb_array_elements_text(expected->'provider')
   EXCEPT SELECT p.oid::regprocedure::text FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_provider_access',p.oid,'EXECUTE'))) d;
 IF found IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='068 reach check (provider login): '||found; END IF;
 SELECT string_agg(x,', ' ORDER BY x) INTO found FROM (
  (SELECT p.oid::regprocedure::text x FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_staff_access',p.oid,'EXECUTE')
   EXCEPT SELECT jsonb_array_elements_text(expected->'staff'))
  UNION ALL (SELECT jsonb_array_elements_text(expected->'staff')
   EXCEPT SELECT p.oid::regprocedure::text FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_staff_access',p.oid,'EXECUTE'))) d;
 IF found IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='068 reach check (staff login): '||found; END IF;
END $check$;
RESET ROLE;
