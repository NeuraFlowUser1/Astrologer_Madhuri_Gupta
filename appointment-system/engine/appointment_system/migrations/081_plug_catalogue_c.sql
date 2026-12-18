-- Chunk 04, lane G (plan `chunk-04-every-websites-needs.md` sections 10 B6, 11 C1 and C3, 12 D4 and 15 G; build map 11
-- section 7, exact; decisions RD-79, RD-81, RD-88, RD-90, RD-91): everything chunk 04 adds, reachable through the room's
-- plug. No new feature name and no new key-editor row (RD-56, RD-57): every new action is the master's, every new member
-- belongs to an existing feature or to the master.
--
--   1. The catalogue (C3): six master-only rows for the channels the room runs: `messages.state` (read),
--      `messages.connect`, `messages.check`, `messages.disconnect`, `messages.pack_load` and `messages.ids` (writes),
--      each in owner scope with the roles `master` alone and no feature, as `plug_catalogue.CATALOGUE` holds them.
--      Their engine half is lane M's (080: `plug_messages_state`, `plug_messages_record`, `plug_messages_pack`).
--   2. The settings sections: `lookup` and `ages` (076) are `website.save`'s with `website.change`, in the member
--      comparison (`plug_settings_sections`), in a client's projection (`plug_settings_projection`) and in what a client
--      save takes from what it sent (`plug_settings_merge`). A person's `payment.direct` and `payment.account`, the grid's
--      `booking_reminder` and `messages.reminder_hours_before` stay the master's through the members that hold them.
--   3. "Needs a look" (`studio_site_state`, master only): `channel_not_connected` (WhatsApp or SMS switched on, its
--      connection not ready) and `phone_code_not_ready` (the phone-code switch on but `phone_code_effective` false:
--      `sms_not_connected`, else `code_not_registered`). For the D4 item `direct_unguarded`, which only Python can judge
--      (the host's Turnstile value), the master's answer also carries `direct_guard` (`phone_code`: the effective phone
--      code; `providers`: the listed people the read offers `direct`); `plug_actions_b.site_state` turns it into items
--      and removes it from every answer.
--   4. Bookings in the room (B4, A1, B5): a booking's detail gains `booker_name`, `relation`, `age_years`,
--      `guardian_agreed`, `payment_method` and `reminder` (`staff_booking_facts`); the calendar's items gain
--      `booker_name`, `age_years`, `payment_method` and, for a closure, `closure_public` (`plug_calendar_item`).
--   5. Leave and closed days (B6): `studio_calendar_close_resource` takes a ninth argument `p_public` (absent: a private
--      closure, as before): `{"kind":"away"}` for one person, or `{"kind":"closed","names":{<language>:1-80}}` for every
--      person (`*`), the names checked like a direct note (every language of the document, no `@`, link or digit run).
--      It is stored in 076's `public_kind` and `public_names`; a replay compares it (else `request_conflict`); a public
--      closure is held to the read's limit (`read_too_large`, nothing saved) and refreshes the public read. A team
--      member's key reaches only `away` (her own person; `*` is refused as before). Reopening a public closure
--      refreshes the read (`entry_studio_calendar_reopen`).
--
-- Re-made from their running definitions (pg_get_functiondef on a target migrated through 079 and 082, with lane M's
-- 080 applied), each with only the change its comment names: plug_settings_sections (067), plug_settings_projection
-- (067), plug_settings_merge (067), studio_site_state (070), staff_booking_facts (070), plug_calendar_item (063),
-- entry_studio_calendar_reopen (063), and studio_calendar_close_resource (072), whose eight-argument form is dropped and
-- made again with the ninth argument (same owner, volatility and grants: the company and provider logins). Nothing new
-- is created; no table, column, index or lock order is added.
SET LOCAL ROLE appointment_system_owner;

-- 1. The catalogue's chunk 04 rows (plug_catalogue.CATALOGUE; build map 11 section 7): master only, owner scope.
INSERT INTO appointment_system.plug_actions(name,kind,scope,roles,features,old_format) VALUES
 ('messages.state','read','owner','{master}','{}',false),
 ('messages.connect','write','owner','{master}','{}',false),
 ('messages.check','write','owner','{master}','{}',false),
 ('messages.disconnect','write','owner','{master}','{}',false),
 ('messages.pack_load','write','owner','{master}','{}',false),
 ('messages.ids','write','owner','{master}','{}',false);

-- 2. The settings sections.

-- Re-made from its running definition (067_format_3_site_catalogue.sql); 081: `lookup` and `ages` (076) are
-- `website.save`'s with `website.change`.

CREATE OR REPLACE FUNCTION appointment_system.plug_settings_sections(p_old jsonb, p_new jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 IMMUTABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE v_found text[]:='{}';v_name text;v_inner text;v_before jsonb;v_after jsonb;v_old_ids text[];v_new_ids text[];
 v_id text;v_old_item jsonb;v_new_item jsonb;v_field text;v_switch text;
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
    'location','booking_verification','required_contacts','lookup','ages') THEN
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
   ELSIF v_name IN ('site_catalogue','reviews') THEN
    -- G9 (067): switches matched by `key`, reviews by `id`; entries added, removed or reordered are the master's;
    -- an entry's own switch (`on`, `shown`) a website.change key's; any other member of an entry the master's.
    v_field:=CASE v_name WHEN 'site_catalogue' THEN 'key' ELSE 'id' END;
    v_switch:=CASE v_name WHEN 'site_catalogue' THEN 'on' ELSE 'shown' END;
    v_old_ids:=appointment_system.plug_entry_keys(v_before,v_field);v_new_ids:=appointment_system.plug_entry_keys(v_after,v_field);
    IF v_old_ids IS NULL OR v_new_ids IS NULL THEN
     v_found:=v_found||'website.save|'::text;
    ELSE
     IF v_old_ids IS DISTINCT FROM v_new_ids THEN v_found:=v_found||'website.save|'::text; END IF;
     FOR v_id IN SELECT unnest(v_old_ids) INTERSECT SELECT unnest(v_new_ids) LOOP
      SELECT e INTO v_old_item FROM jsonb_array_elements(v_before) e WHERE e->>v_field=v_id;
      SELECT e INTO v_new_item FROM jsonb_array_elements(v_after) e WHERE e->>v_field=v_id;
      FOR v_inner IN SELECT k FROM (SELECT jsonb_object_keys(v_old_item) k UNION SELECT jsonb_object_keys(v_new_item)) s LOOP
       CONTINUE WHEN v_old_item->v_inner IS NOT DISTINCT FROM v_new_item->v_inner;
       IF v_inner=v_switch THEN v_found:=v_found||'website.save|website.change'::text;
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

-- Re-made from its running definition (067_format_3_site_catalogue.sql); 081: a client's projection carries `lookup`
-- and `ages`.

CREATE OR REPLACE FUNCTION appointment_system.plug_settings_projection(p_doc jsonb)
 RETURNS jsonb
 LANGUAGE sql
 IMMUTABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT (SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(p_doc)
   WHERE key IN ('version','timezone','languages','provider_word','offer_word','meeting','slot_step_minutes','notice_minutes',
    'horizon_days','buffer_before_minutes','buffer_after_minutes','location','site','booking_verification','required_contacts',
    'site_catalogue','reviews','lookup','ages'))
  ||CASE WHEN jsonb_typeof(p_doc->'messages')='object' AND p_doc->'messages' ? 'channels'
   THEN jsonb_build_object('messages',jsonb_build_object('channels',p_doc#>'{messages,channels}')) ELSE '{}'::jsonb END
  ||CASE WHEN jsonb_typeof(p_doc->'providers')='array' THEN jsonb_build_object('providers',(SELECT coalesce(jsonb_agg(
    (SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(item) WHERE key IN ('id','names','status','shown','timing'))
    ORDER BY place),'[]'::jsonb) FROM jsonb_array_elements(p_doc->'providers') WITH ORDINALITY listed(item,place))) ELSE '{}'::jsonb END
  ||CASE WHEN jsonb_typeof(p_doc->'services')='array' THEN jsonb_build_object('services',(SELECT coalesce(jsonb_agg(
    (SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(item)
     WHERE key IN ('id','provider_id','names','enabled','duration_minutes','pricing')) ORDER BY place),'[]'::jsonb)
    FROM jsonb_array_elements(p_doc->'services') WITH ORDINALITY listed(item,place))) ELSE '{}'::jsonb END
$function$;

-- Re-made from its running definition (067_format_3_site_catalogue.sql); 081: a client save takes `lookup` and `ages`
-- from what it sent.

CREATE OR REPLACE FUNCTION appointment_system.plug_settings_merge(p_saved jsonb, p_sent jsonb, p_whole boolean)
 RETURNS jsonb
 LANGUAGE plpgsql
 IMMUTABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE merged jsonb;name text;list text;keys text[];items jsonb;item jsonb;base jsonb;
BEGIN
 IF jsonb_typeof(p_sent) IS DISTINCT FROM 'object' THEN RETURN p_sent; END IF;
 IF p_whole OR jsonb_typeof(p_saved) IS DISTINCT FROM 'object' THEN merged:=p_sent;
 ELSE
  merged:=p_saved;
  FOREACH name IN ARRAY ARRAY['version','timezone','languages','provider_word','offer_word','meeting','slot_step_minutes',
   'notice_minutes','horizon_days','buffer_before_minutes','buffer_after_minutes','location','site','booking_verification',
   'required_contacts','site_catalogue','reviews','lookup','ages'] LOOP
   IF p_sent ? name THEN merged:=jsonb_set(merged,ARRAY[name],p_sent->name,true); END IF;
  END LOOP;
  IF jsonb_typeof(p_sent->'messages')='object' AND p_sent->'messages' ? 'channels' AND jsonb_typeof(merged->'messages')='object' THEN
   merged:=jsonb_set(merged,'{messages,channels}',p_sent#>'{messages,channels}',true); END IF;
  FOR list,keys IN SELECT * FROM (VALUES('providers',ARRAY['id','names','status','shown','timing']),
   ('services',ARRAY['id','provider_id','names','enabled','duration_minutes','pricing'])) lists(list,keys) LOOP
   IF jsonb_typeof(p_sent->list)='array' THEN
    items:='[]'::jsonb;
    FOR item IN SELECT value FROM jsonb_array_elements(p_sent->list) WITH ORDINALITY AS sent(value,place) ORDER BY place LOOP
     IF jsonb_typeof(item)<>'object' THEN items:=items||jsonb_build_array(item); CONTINUE; END IF;
     base:=NULL;
     IF jsonb_typeof(p_saved->list)='array' THEN
      SELECT saved.value INTO base FROM jsonb_array_elements(p_saved->list) WITH ORDINALITY AS saved(value,place)
      WHERE jsonb_typeof(saved.value)='object' AND saved.value->'id'=item->'id' ORDER BY saved.place LIMIT 1;
     END IF;
     SELECT coalesce(base,'{}'::jsonb)||coalesce(jsonb_object_agg(key,value),'{}'::jsonb) INTO base
     FROM jsonb_each(item) WHERE key=ANY(keys);
     items:=items||jsonb_build_array(base);
    END LOOP;
    merged:=jsonb_set(merged,ARRAY[list],items,true);
   END IF;
  END LOOP;
 END IF;
 IF jsonb_typeof(merged#>'{booking_verification,email}')='boolean' AND jsonb_typeof(merged->'required_contacts')='array' THEN
  merged:=jsonb_set(merged,'{required_contacts}',CASE WHEN (merged#>>'{booking_verification,email}')::boolean
    THEN '["email"]'::jsonb ELSE '[]'::jsonb END
   ||coalesce((SELECT jsonb_agg(contact ORDER BY place) FROM jsonb_array_elements(merged->'required_contacts')
    WITH ORDINALITY AS contacts(contact,place) WHERE contact<>'"email"'::jsonb),'[]'::jsonb));
 END IF;
 RETURN merged;
END $function$;

-- 3. Needs a look.

-- Re-made from its running definition (070_staff_own.sql); 081: the master's items `channel_not_connected` and
-- `phone_code_not_ready` (C1, RD-91), and the master's `direct_guard` for Python's `direct_unguarded` (D4).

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
     ORDER BY created_at DESC,id LIMIT 50) j WHERE appointment_system.plug_message_failed(j.id,instant)),'[]'::jsonb)
   -- 081 (C1, RD-91): a channel switched on whose connection is not ready, and the phone-code switch on while the code
   -- cannot act (configuration only: the switch, the SMS connection row, the code template in every language).
   ||coalesce((SELECT jsonb_agg(jsonb_build_object('kind','channel_not_connected','channel',c.channel) ORDER BY c.n)
    FROM (VALUES ('whatsapp',1),('sms',2)) c(channel,n) WHERE spec#>ARRAY['messages','channels',c.channel]='true'::jsonb
     AND NOT EXISTS(SELECT 1 FROM appointment_system.message_connections m WHERE m.channel=c.channel AND m.state='ready')),'[]'::jsonb)
   ||CASE WHEN spec#>'{booking_verification,sms}'='true'::jsonb AND NOT coalesce(appointment_system.phone_code_effective(spec),false)
    THEN jsonb_build_array(jsonb_build_object('kind','phone_code_not_ready','reason',CASE WHEN EXISTS(SELECT 1
     FROM appointment_system.message_connections m WHERE m.channel='sms' AND m.state='ready') THEN 'code_not_registered'
     ELSE 'sms_not_connected' END)) ELSE '[]'::jsonb END;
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
   'money',appointment_system.plug_payment_figures(instant),'inquiries_waiting',waiting))
  -- 081 (D4): what Python needs for `direct_unguarded` (the host's Turnstile value is out of the database's sight):
  -- the effective phone code and the listed people the read offers `direct`. Python removes it from every answer.
  ||jsonb_build_object('direct_guard',jsonb_build_object('phone_code',coalesce(appointment_system.phone_code_effective(spec),false),
   'providers',coalesce((SELECT jsonb_agg(p->>'id' ORDER BY o) FROM jsonb_array_elements(spec->'providers') WITH ORDINALITY x(p,o)
    WHERE p->>'status'='active' AND p->'shown'='true'::jsonb AND 'direct'=ANY(appointment_system.public_read_routes(spec,p))),'[]'::jsonb)));
 END IF;
 RETURN result;
END $function$;

-- 4. Bookings in the room.

-- Re-made from its running definition (070_staff_own.sql); 081: the booker, relation, age and guardian's agreement
-- (B4), the chosen way of paying (A1) and the reminder's state (B5). `reminder` is null without a reminder row of
-- the booking's revision; a channel the owner switched off for it (`channel_off`, `cell_off`) is left out; `due_at` is
-- the start less the website's reminder hours (absent: 24).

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
  'booker_name',b.booker_name,'relation',b.relation,'age_years',b.age_years,'guardian_agreed',b.guardian_at IS NOT NULL,
  'payment_method',b.payment_method,
  'reminder',(SELECT CASE WHEN count(*)>0 THEN jsonb_build_object('due_at',b.starts_at-make_interval(hours=>CASE WHEN
     appointment_system.bounded_integer(appointment_system.current_business()#>'{messages,reminder_hours_before}',2,72)
     THEN (appointment_system.current_business()#>>'{messages,reminder_hours_before}')::integer ELSE 24 END),
    'channels',jsonb_object_agg(r.channel,r.state ORDER BY r.n)) END
   FROM (SELECT m.channel,CASE m.channel WHEN 'whatsapp' THEN 1 ELSE 2 END n,CASE WHEN m.state='not_sent' THEN 'not_sent'
     WHEN m.state='failed' OR m.delivery='failed' THEN 'failed' WHEN m.state IN ('pending','held','processing','delivery_unknown')
     THEN 'waiting' ELSE 'sent' END state
    FROM appointment_system.message_jobs m WHERE m.subject='booking' AND m.booking_id=b.id AND m.revision=b.revision
     AND m.kind='reminder' AND m.recipient='visitor' AND m.state<>'suppressed'
     AND m.not_sent_reason IS DISTINCT FROM 'channel_off' AND m.not_sent_reason IS DISTINCT FROM 'cell_off'
    UNION ALL
    SELECT 'email',3,CASE WHEN d.state='completed' THEN 'sent' WHEN d.state IN ('pending','processing','retry_wait','delivery_unknown')
     THEN 'waiting' ELSE 'failed' END
    FROM appointment_system.delivery_jobs d WHERE d.booking_id=b.id AND d.booking_revision=b.revision
     AND d.kind='booking_reminder' AND d.recipient_role='customer' AND d.state<>'suppressed') r),
  'did_not_take_place',coalesce(b.state='cancelled' AND b.cancelled_at>=b.starts_at,false))
 FROM (SELECT (p_booking).*) b
$function$;

-- Re-made from its running definition (063_plug_catalogue.sql); 081: a booking item's booker, age and way of paying,
-- and a closure item's public part (`closure_public`: null, `{"kind":"away"}` or `{"kind":"closed","names"}`).

CREATE OR REPLACE FUNCTION appointment_system.plug_calendar_item(p_claim uuid)
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT jsonb_build_object('id',s.id,'kind',CASE WHEN s.booking_id IS NULL THEN 'closure' ELSE 'appointment' END,
  'starts_at',coalesce(b.starts_at,s.starts_at),'ends_at',coalesce(b.ends_at,s.ends_at),
  'name',b.full_name,'service',b.service_snapshot->>'name','state',b.state,
  'booker_name',b.booker_name,'age_years',b.age_years,'payment_method',b.payment_method,
  'did_not_take_place',CASE WHEN s.booking_id IS NOT NULL THEN coalesce(b.state='cancelled' AND b.cancelled_at>=b.starts_at,false) END,
  'closure_id',CASE WHEN s.booking_id IS NULL THEN coalesce(a.operation_id,l.operation_id) END,
  'closure_starts_at',CASE WHEN s.booking_id IS NULL THEN coalesce(a.starts_at,s.starts_at) END,
  'closure_ends_at',CASE WHEN s.booking_id IS NULL THEN coalesce(a.ends_at,s.ends_at) END,
  'closure_public',CASE WHEN s.booking_id IS NULL AND a.public_kind IS NOT NULL THEN jsonb_build_object('kind',a.public_kind)
   ||CASE WHEN a.public_names IS NOT NULL THEN jsonb_build_object('names',a.public_names) ELSE '{}'::jsonb END END,
  'resource_id',s.resource_id,
  'resource_name',coalesce(b.service_snapshot->>'resource_name',(SELECT r#>>ARRAY['names',d.spec->'languages'->>0]
    FROM jsonb_array_elements(d.spec->'providers') r WHERE r->>'id'=s.resource_id)))
 FROM appointment_system.slot_claims s LEFT JOIN appointment_system.bookings b ON b.id=s.booking_id
 CROSS JOIN (SELECT appointment_system.current_business() AS spec) d
 LEFT JOIN LATERAL (SELECT r.operation_id,r.starts_at,r.ends_at,r.public_kind,r.public_names FROM appointment_system.resource_closure_actions r
   WHERE s.booking_id IS NULL AND s.id=ANY(r.claim_ids) ORDER BY r.operation_id LIMIT 1) a ON true
 LEFT JOIN LATERAL (SELECT c.operation_id FROM appointment_system.staff_calendar_actions c
   WHERE s.booking_id IS NULL AND c.claim_id=s.id AND c.action='close' ORDER BY c.operation_id LIMIT 1) l ON true
 WHERE s.id=p_claim
$function$;

-- 5. Leave and closed days.

-- Re-made from its running definition (072_format_3_only.sql); 081: the ninth argument `p_public` (absent: a private
-- closure, exactly as before), checked, compared on a replay, stored, held to the read's limit and refreshed into
-- the read. The eight-argument form is dropped first; the grants are given again below.
DROP FUNCTION appointment_system.studio_calendar_close_resource(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone,text);

CREATE FUNCTION appointment_system.studio_calendar_close_resource(p_session text, p_client text, p_origin text, p_operation uuid, p_reason text, p_start timestamp with time zone, p_end timestamp with time zone, p_resource text, p_public jsonb DEFAULT NULL)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor text;scope jsonb;spec jsonb;targets text[];target text;ids uuid[]:=ARRAY[]::uuid[];claim uuid;old appointment_system.resource_closure_actions%ROWTYPE;replay boolean:=false;
 part tstzrange;booked jsonb;refused text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 actor:=scope->>'actor';
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 spec:=appointment_system.current_business();
 -- 072: format 3 only (versions 1 and 2 retired).
 IF spec->'version' IS DISTINCT FROM '3'::jsonb OR p_operation IS NULL OR p_resource IS NULL
 OR p_start IS NULL OR p_end IS NULL OR NOT isfinite(p_start) OR NOT isfinite(p_end)
 OR p_end<=p_start OR p_end<=clock_timestamp() OR p_end-p_start>interval '31 days'
 OR p_end>clock_timestamp()+interval '366 days' OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500
 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
 -- 081 (B6): the public part, absent for a private closure: `away` for one person, or `closed` for every person (`*`)
 -- with its names in every language of the document, checked like a direct note. A team member's `closed` names `*`,
 -- which the next check refuses: her key reaches only `away`.
 IF p_public IS NOT NULL AND NOT ((p_public='{"kind":"away"}'::jsonb AND p_resource<>'*')
  OR (p_public->>'kind'='closed' AND p_resource='*' AND appointment_system.exact_keys(p_public,ARRAY['kind','names'])
   AND appointment_system.language_words(p_public->'names',ARRAY(SELECT jsonb_array_elements_text(spec->'languages')),80)
   AND NOT EXISTS(SELECT 1 FROM jsonb_each_text(p_public->'names') word WHERE word.value ~ appointment_system.direct_note_pattern())))
 THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
 -- Her own provider only: `*` and another provider answer as an unknown provider does (contract section 15.2).
 IF scope->>'kind'='provider' AND p_resource IS DISTINCT FROM scope->>'provider_id' THEN
  RETURN jsonb_build_object('code','invalid_resource'); END IF;
 -- Format 3 takes the operation lock first, so a saved operation is found before its targets are
 -- judged: a replay answers what was saved even after she was archived, as a move does (review R-1).
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-calendar-operation:'||p_operation::text,0));
 SELECT array_agg(r->>'id' ORDER BY r->>'id') INTO targets FROM jsonb_array_elements(spec->'providers') r
 WHERE (p_resource='*' OR r->>'id'=p_resource) AND r->>'status'<>'archived';
 replay:=EXISTS(SELECT 1 FROM appointment_system.resource_closure_actions WHERE operation_id=p_operation);
 IF coalesce(array_length(targets,1),0)=0 AND NOT replay THEN RETURN jsonb_build_object('code','invalid_resource'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-calendar-operation:'||p_operation::text,0));
 SELECT * INTO old FROM appointment_system.resource_closure_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.resource_selector IS DISTINCT FROM p_resource OR old.reason IS DISTINCT FROM p_reason OR old.starts_at IS DISTINCT FROM p_start OR old.ends_at IS DISTINCT FROM p_end
   OR old.public_kind IS DISTINCT FROM p_public->>'kind' OR old.public_names IS DISTINCT FROM p_public->'names' THEN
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
 -- 081 (B6): one block, so a public closure the read's limit refuses saves nothing.
 BEGIN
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
 INSERT INTO appointment_system.resource_closure_actions(operation_id,actor,resource_selector,reason,starts_at,ends_at,claim_ids,providers,
  public_kind,public_names)
  VALUES(p_operation,actor,p_resource,p_reason,p_start,p_end,ids,targets,p_public->>'kind',p_public->'names');
 -- 081 (B6): a public closure keeps the read within its limit (069's guard) and is in the read at once.
 IF p_public IS NOT NULL THEN
  PERFORM appointment_system.public_read_size_guard();
  PERFORM appointment_system.refresh_public_read();
 END IF;
 EXCEPTION WHEN SQLSTATE 'P0422' THEN
  GET STACKED DIAGNOSTICS refused=MESSAGE_TEXT;
  IF refused IS DISTINCT FROM 'read too large' THEN RAISE; END IF;
  RETURN jsonb_build_object('code','read_too_large');
 END;
 booked:=appointment_system.closure_booked(scope,targets,p_start,p_end);
 IF jsonb_array_length(booked)>0 THEN
  PERFORM appointment_system.record_staff_access(scope,'ranged',NULL,(p_start AT TIME ZONE (spec->>'timezone'))::date,
   ((p_end-interval '1 microsecond') AT TIME ZONE (spec->>'timezone'))::date,jsonb_array_length(booked));
 END IF;
 RETURN jsonb_build_object('code','closed','claim_ids',ids,'active',true,'booked',booked);
END $function$;

-- Re-made from its running definition (063_plug_catalogue.sql); 081: reopening a closure with a public part refreshes
-- the public read (her `away`, or the closed day shown as `away` for the people still closed).

CREATE OR REPLACE FUNCTION appointment_system.entry_studio_calendar_reopen(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE scope jsonb; actor text; c appointment_system.slot_claims%ROWTYPE; action uuid; answer jsonb; freed tstzmultirange;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 actor:=scope->>'actor';
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_operation IS NULL OR p_claim IS NULL OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500
 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
 IF scope->>'kind'='provider' AND NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims
   WHERE id=p_claim AND booking_id IS NULL AND resource_id=scope->>'provider_id') THEN
  RETURN jsonb_build_object('code','closure_not_found'); END IF;
 SELECT * INTO c FROM appointment_system.slot_claims WHERE id=p_claim AND booking_id IS NULL;
 IF FOUND THEN
  PERFORM pg_advisory_xact_lock(hashtextextended('closure-resource:'||c.resource_id,0));
  SELECT operation_id INTO action FROM appointment_system.resource_closure_actions
  WHERE p_claim=ANY(claim_ids) AND providers IS NOT NULL ORDER BY operation_id LIMIT 1;
  -- Every closure row this reopen may write (its own, and any other of this provider that could take back freed
  -- time) in close_vacated_time's order, before the claim: a closure covering several providers is shared with
  -- their own locks, so its row is always taken in (created_at, operation_id) order.
  PERFORM 1 FROM appointment_system.resource_closure_actions r
  WHERE r.operation_id=action OR (r.providers IS NOT NULL AND c.resource_id=ANY(r.providers)
   AND tstzrange(r.starts_at,r.ends_at,'[)')&&coalesce((SELECT tstzrange(a.starts_at,a.ends_at,'[)')
    FROM appointment_system.resource_closure_actions a WHERE a.operation_id=action),tstzrange(c.starts_at,c.ends_at,'[)')))
  ORDER BY r.created_at,r.operation_id FOR UPDATE;
 END IF;
 answer:=appointment_system.reopen_calendar(p_operation,p_claim,actor,p_reason);
 IF answer->>'code'='reopened' THEN
  freed:=tstzmultirange(tstzrange(c.starts_at,c.ends_at,'[)'));
  IF action IS NOT NULL THEN
   UPDATE appointment_system.resource_closure_actions SET reopened_providers=reopened_providers||c.resource_id
   WHERE operation_id=action AND NOT c.resource_id=ANY(reopened_providers);
   WITH released AS (UPDATE appointment_system.slot_claims SET released_at=clock_timestamp()
     WHERE id=ANY((SELECT claim_ids FROM appointment_system.resource_closure_actions WHERE operation_id=action)::uuid[])
      AND resource_id=c.resource_id AND booking_id IS NULL AND released_at IS NULL RETURNING starts_at,ends_at)
   SELECT freed+coalesce(range_agg(tstzrange(starts_at,ends_at,'[)')),'{}'::tstzmultirange) INTO freed FROM released;
  END IF;
  PERFORM appointment_system.close_vacated_time(c.resource_id,freed);
  -- 081 (B6): a public closure's reopen is in the read at once.
  IF action IS NOT NULL AND EXISTS(SELECT 1 FROM appointment_system.resource_closure_actions
    WHERE operation_id=action AND public_kind IS NOT NULL) THEN
   PERFORM appointment_system.refresh_public_read();
  END IF;
 END IF;
 RETURN answer;
END $function$;

REVOKE ALL ON FUNCTION appointment_system.studio_calendar_close_resource(text,text,text,uuid,text,timestamp with time zone,
 timestamp with time zone,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.studio_calendar_close_resource(text,text,text,uuid,text,timestamp with time zone,
 timestamp with time zone,text,jsonb) TO appointment_system_company_access,appointment_system_provider_access;
RESET ROLE;
