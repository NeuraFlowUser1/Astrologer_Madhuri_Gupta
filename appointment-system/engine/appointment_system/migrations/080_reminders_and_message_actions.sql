-- Chunk 04, lane M (plan `chunk-04-every-websites-needs.md` sections 8 B4, 9 B5, 11 C1-C3; build map 11 sections 3.5,
-- 7 and 8, exact; decisions RD-79, RD-81 and RD-91): the day-before reminder, the booker's lines in messages and the
-- plug's message actions.
--
--   1. The day-before reminder (B5). When a confirmed booking is queued at a revision (its confirmation, a move, a
--      contact correction, or any other new revision it stays confirmed at), one reminder per channel is queued for the
--      visitor, due `messages.reminder_hours_before` (2-72, absent: 24) hours before the start, and only when that is
--      at least one hour away. The settings' grid row `booking_reminder` decides it as every row does: absent, no
--      reminder at all; present, each channel follows its switch and cell. WhatsApp and SMS are `message_jobs` rows,
--      `pending` with that future `next_attempt_at` (a Meet booking's WhatsApp is `held` until its meeting is ready and
--      then due at the same time); email is a `delivery_jobs` row of kind `booking_reminder` to the visitor, due then
--      (`infinity` until a Meet booking's meeting is ready), its deadline the start, queued only while the email switch
--      and cell are on, the booking has an email and the current pack words the reminder by email. A new revision or
--      leaving `confirmed` suppresses the earlier revision's reminders still waiting; a cancellation queues none, and
--      "Didn't take place" sends nothing. Nothing is due before its time, so the quiet timer (074) sleeps until then:
--      `recovery_due_work` lists each reminder at its own due time (`message_jobs.next_attempt_at`, and 076's
--      `is_email_job` for the email).
--   2. The booker's lines (B4): the facts carry `booker` (a booker's name is kept), `minor` (the guardian's agreement
--      is) and `link_epoch`; `message_state` gives the states `booker` and `minor`; a message's snapshot carries
--      `booker_name`, `relation`, `age_years` and `guardian_at` (each only when kept) and `link_epoch` in its `booking`,
--      so her messages carry every detail given and the visitor's messages carry the private link (lane K's token is
--      made from the epoch in Python).
--   3. The plug's message actions (C3): `plug_messages_state`, `plug_messages_record` and `plug_messages_pack`, each
--      with the lease's session, client and origin first, the master scope checked inside, granted to the company login
--      only. They are the database half of `messages.state`, `messages.connect`/`check`/`disconnect` (the team's
--      `configure_message_connection`, 053) and `messages.pack_load`/`ids` (S's `configure_message_pack`, 076).
--   4. The private link only in the fragment (security review 04, L2): a pack whose `links.myBooking` is anything but
--      `<site>/<path>#k={linkKey}` in any of its languages is refused at the save (the trigger
--      `message_packs_private_link`; Python's twin `message_pack.my_booking_address`, judged first).
--
-- Every re-made function is re-made from its running definition with only the changes its comment names ("080"),
-- keeping its owner, volatility and grants (CREATE OR REPLACE). New: `queue_message_row_at` (the queueing rule with a
-- due time; `queue_message_row` calls it with none), the three plug functions and the trigger function
-- `refuse_pack_link_outside_fragment` (with its trigger on `message_packs`, L2). `hold_format3_confirmation` (053,
-- nobody's in build map section 8) is re-made here by request M-2 (build map section 13). No table, column, index,
-- lock order, timer or schedule is added; the one new trigger only refuses a pack row.
SET LOCAL ROLE appointment_system_owner;

-- 2. The booker's lines (B4, build map 11 section 3.5).

-- Re-made from its running definition (065_format_3_meeting_kinds.sql); 080: the states `booker` and `minor` (the facts of the same names; message_pack.CONDS, W).
CREATE OR REPLACE FUNCTION appointment_system.message_state(p_states jsonb, p_facts jsonb)
 RETURNS text
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT coalesce(string_agg(c.name,'+' ORDER BY c.name COLLATE "C"),'-')
 FROM (VALUES
  ('online','pay',p_facts->>'pay' IS DISTINCT FROM 'direct'),('direct','pay',p_facts->>'pay'='direct'),
  ('self','other',p_facts->'other' IS DISTINCT FROM 'true'::jsonb),('other','other',p_facts->'other'='true'::jsonb),
  ('birth','birth',p_facts->'birth'='true'::jsonb),('nobirth','birth',p_facts->'birth' IS DISTINCT FROM 'true'::jsonb),
  ('wa','wa',p_facts->'wa'='true'::jsonb),('pair','pair',p_facts->'pair'='true'::jsonb),('ask','ask',p_facts->'ask'='true'::jsonb),
  ('email','email',p_facts->'email'='true'::jsonb),('q','q',p_facts->'q'='true'::jsonb),
  ('topics','topics',p_facts->'topics'='true'::jsonb),('note','note',p_facts->'note'='true'::jsonb),
  ('course','course',p_facts->'course'='true'::jsonb),('nocourse','course',p_facts->'course' IS DISTINCT FROM 'true'::jsonb),
  ('account','form',p_facts->>'form' IN ('refused','nokeys','mismatch')),('refused','form',p_facts->>'form'='refused'),
  ('nokeys','form',p_facts->>'form'='nokeys'),('mismatch','form',p_facts->>'form'='mismatch'),
  ('meetwait','form',p_facts->>'form'='meetwait'),('daylimit','form',p_facts->>'form'='daylimit'),
  ('meet','meeting',p_facts->>'meeting'='google_meet'),('phone','meeting',p_facts->>'meeting'='phone'),
  ('visit','meeting',p_facts->>'meeting'='in_person'),
  ('booker','booker',p_facts->'booker'='true'::jsonb),('minor','minor',p_facts->'minor'='true'::jsonb)) c(name,state_key,holds)
 WHERE c.holds AND jsonb_typeof(p_states)='array' AND p_states ? c.state_key
$function$;

-- Re-made from its running definition (065_format_3_meeting_kinds.sql); 080: `booker` (a booker's name is kept), `minor` (the guardian's agreement is) and `link_epoch`.
CREATE OR REPLACE FUNCTION appointment_system.message_booking_facts(b appointment_system.bookings, p_contact jsonb)
 RETURNS jsonb
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT jsonb_build_object('pay',CASE WHEN b.payment_method='online' THEN 'online' ELSE 'direct' END,
  'other',b.booking_for='other',
  'ask',coalesce(b.service_snapshot#>>'{pricing,kind}'='per_question',false),
  'birth',coalesce(b.service_snapshot#>>'{pricing,kind}' IS DISTINCT FROM 'per_question'
   AND b.service_snapshot->'required_preparation' ?| ARRAY['birth_date','birth_time','birth_place'],false),
  'pair',jsonb_typeof(b.preparation->'person2')='object',
  'wa',coalesce(p_contact#>'{whatsapp,shown}'='true'::jsonb AND p_contact#>>'{whatsapp,value}' ~ '^\+[1-9][0-9]{6,14}$',false),
  'email',coalesce(b.email,'')<>'',
  'q',coalesce(btrim(b.preparation->>'notes'),'')<>'',
  'meeting',b.service_snapshot->>'meeting',
  'booker',b.booker_name IS NOT NULL,'minor',b.guardian_at IS NOT NULL,'link_epoch',b.link_epoch)
$function$;

-- Re-made from its running definition (053_format_3_messages.sql); 080: the booking carries `booker_name`, `relation`, `age_years`, `guardian_at` (each only when kept) and
-- `link_epoch` (request W-3; K computes the link from the epoch).
CREATE OR REPLACE FUNCTION appointment_system.message_booking_snapshot(p_booking uuid, p_contact jsonb, p_previous jsonb, p_change text, p_visitor boolean)
 RETURNS jsonb
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT jsonb_build_object('format',3,'booking',appointment_system.booking_snapshot(b.id)
   ||jsonb_strip_nulls(jsonb_build_object('booker_name',b.booker_name,'relation',b.relation,'age_years',b.age_years,
    'guardian_at',b.guardian_at))||jsonb_build_object('link_epoch',b.link_epoch),'contact',p_contact,
  'paid_at',(SELECT o.observed_at FROM appointment_system.accepted_payments a
   JOIN appointment_system.payment_observations o ON o.id=a.observation_id WHERE a.booking_id=b.id),
  'previous',p_previous,
  'ical_uid',(SELECT m.ical_uid FROM appointment_system.meeting_events m WHERE m.booking_id=b.id AND m.booking_revision=b.revision),
  'change_kind',p_change,
  'reply_to',CASE WHEN p_visitor THEN appointment_system.message_her_email(p_contact,b.service_snapshot->'seller') END)
 FROM appointment_system.bookings b WHERE b.id=p_booking
$function$;

-- 1. The day-before reminder (B5).

-- New: the queueing rule (053's queue_message_row, its running definition) with a due time. `p_due` NULL is
-- now, as before; a pending row is due at `p_due` (never before now); a held row keeps it, so it is due
-- then once released (release_format3_messages below).
CREATE FUNCTION appointment_system.queue_message_row_at(p_subject text, p_booking uuid, p_request uuid, p_provider text, p_revision integer, p_event_key text, p_kind text, p_recipient text, p_channel text, p_grid text, p_language text, p_facts jsonb, p_snapshot jsonb, p_destination text, p_spec jsonb, p_hold boolean, p_values text, p_due timestamp with time zone)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE pack appointment_system.message_packs%ROWTYPE; kind_entry jsonb; reason text; state_key text:='-'; keys text[];
 limit_value integer; written integer; lane text:=CASE WHEN p_subject='code' THEN 'verification_sms' ELSE 'messages' END;
BEGIN
 SELECT * INTO pack FROM appointment_system.message_pack_now();
 IF pack.revision IS NOT NULL THEN
  SELECT k INTO kind_entry FROM jsonb_array_elements(pack.pack->'kinds') k WHERE k->>'id'=p_kind;
  IF kind_entry IS NOT NULL THEN state_key:=appointment_system.message_state(kind_entry->'states',p_facts); END IF;
 END IF;
 IF p_grid NOT IN ('security','team') THEN
  IF p_spec#>ARRAY['messages','channels',p_channel] IS DISTINCT FROM 'true'::jsonb THEN reason:='channel_off';
  ELSIF p_spec#>ARRAY['messages','grid',p_grid,p_channel] IS DISTINCT FROM 'true'::jsonb THEN reason:='cell_off'; END IF;
 END IF;
 IF reason IS NULL AND ((p_channel<>'email' AND NOT EXISTS(SELECT 1 FROM appointment_system.message_connections
    WHERE channel=p_channel AND state='ready'))
   OR (p_channel='email' AND NOT EXISTS(SELECT 1 FROM appointment_system.mail_connection WHERE singleton))) THEN
  reason:='not_connected'; END IF;
 IF reason IS NULL AND pack.revision IS NULL THEN reason:='message_pack_missing'; END IF;
 IF reason IS NULL THEN
  keys:=appointment_system.message_template_keys(pack.pack,p_kind,p_channel,p_language,state_key);
  IF kind_entry IS NULL OR NOT kind_entry->'channels' ? p_channel OR keys IS NULL
   OR (p_channel<>'email' AND NOT appointment_system.message_registered(pack.pack,keys,p_channel)) THEN
   reason:='template_unregistered'; END IF;
 END IF;
 IF reason IS NULL AND p_destination IS NULL THEN reason:='no_destination'; END IF;
 IF reason IS NULL AND lane='messages' AND p_channel<>'email' THEN
  limit_value:=CASE WHEN appointment_system.bounded_integer(p_spec#>'{messages,daily_limit}',1,5000)
   THEN (p_spec#>>'{messages,daily_limit}')::integer END;
  IF limit_value IS NULL OR appointment_system.message_day_count()>=limit_value THEN
   reason:='daily_limit';
   IF limit_value IS NOT NULL THEN
    PERFORM appointment_system.queue_team_notice('daylimit',NULL,
     'daily_limit:'||to_char(clock_timestamp() AT TIME ZONE 'Asia/Kolkata','YYYY-MM-DD'),
     jsonb_build_object('limit',limit_value));
   END IF;
  END IF;
 END IF;
 INSERT INTO appointment_system.message_jobs(subject,booking_id,request_id,provider_id,revision,event_key,kind,recipient,channel,lane,
  language,message_state,template_keys,pack_revision,snapshot,values_ciphertext,destination_digest,state,not_sent_reason,next_attempt_at)
 VALUES(p_subject,p_booking,p_request,p_provider,p_revision,coalesce(p_event_key,''),p_kind,p_recipient,p_channel,lane,p_language,state_key,
  CASE WHEN reason IS NULL THEN keys END,CASE WHEN reason IS NULL THEN pack.revision END,p_snapshot,
  CASE WHEN reason IS NULL THEN p_values END,appointment_system.message_digest(p_destination),
  CASE WHEN reason IS NOT NULL THEN 'not_sent' WHEN p_hold THEN 'held' ELSE 'pending' END,reason,
  CASE WHEN reason IS NULL AND NOT p_hold THEN greatest(clock_timestamp(),coalesce(p_due,clock_timestamp()))
   WHEN reason IS NULL THEN p_due END)
 ON CONFLICT ON CONSTRAINT message_jobs_one DO NOTHING;
 GET DIAGNOSTICS written=ROW_COUNT;
 RETURN written;
END $function$;

-- Re-made from its running definition (053_format_3_messages.sql); 080: its body is `queue_message_row_at`'s (above),
-- called with no due time, so every caller queues exactly as before.
CREATE OR REPLACE FUNCTION appointment_system.queue_message_row(p_subject text, p_booking uuid, p_request uuid, p_provider text, p_revision integer, p_event_key text, p_kind text, p_recipient text, p_channel text, p_grid text, p_language text, p_facts jsonb, p_snapshot jsonb, p_destination text, p_spec jsonb, p_hold boolean, p_values text)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 RETURN appointment_system.queue_message_row_at(p_subject,p_booking,p_request,p_provider,p_revision,p_event_key,p_kind,p_recipient,
  p_channel,p_grid,p_language,p_facts,p_snapshot,p_destination,p_spec,p_hold,p_values,NULL);
END $function$;

-- Re-made from its running definition (053_format_3_messages.sql); 080: the reminder (B5): the event `reminder` (a new revision that queues nothing else) and, for
-- `confirmed`, `moved`, `contact_corrected` and `reminder`, the visitor's reminder per channel.
CREATE OR REPLACE FUNCTION appointment_system.queue_format3_booking(p_booking uuid, p_event text, p_previous jsonb, p_event_key text)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE b appointment_system.bookings%ROWTYPE; spec jsonb:=appointment_system.current_business(); provider jsonb; contact jsonb;
 facts jsonb; hold boolean; written integer:=0; item record; visitor_language text; her_language text; change text;
 due timestamptz;
BEGIN
 SELECT * INTO b FROM appointment_system.bookings WHERE id=p_booking;
 IF NOT FOUND OR b.service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb THEN RETURN 0; END IF;
 IF p_event NOT IN ('confirmed','moved','cancelled','contact_corrected','payment_review','reminder') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message event'; END IF;
 SELECT entry INTO provider FROM jsonb_array_elements(CASE WHEN jsonb_typeof(spec->'providers')='array' THEN spec->'providers'
  ELSE '[]'::jsonb END) entry WHERE entry->>'id'=b.resource_id;
 contact:=appointment_system.message_her_contact(b.resource_id);
 facts:=appointment_system.message_booking_facts(b,contact);
 change:=CASE p_event WHEN 'moved' THEN 'rescheduled' WHEN 'contact_corrected' THEN 'contact_corrected' END;
 visitor_language:=coalesce(to_jsonb(b)->>'language',spec->'languages'->>0,'en');
 her_language:=coalesce(provider->>'message_language',b.service_snapshot->>'message_language',spec->'languages'->>0,'en');
 hold:=p_event IN ('confirmed','moved','contact_corrected','reminder') AND b.service_snapshot->>'meeting'='google_meet'
  AND NOT EXISTS(SELECT 1 FROM appointment_system.meeting_events WHERE booking_id=b.id AND booking_revision=b.revision AND state='ready');
 FOR item IN SELECT * FROM (VALUES
   ('confirmed','booking','visitor','booking_confirmation'),('confirmed','bookingTeacher','her','booking_new'),
   ('contact_corrected','booking','visitor','booking_confirmation'),('contact_corrected','bookingTeacher','her','booking_new'),
   ('moved','moved','visitor','booking_changed'),('moved','movedTeacher','her','booking_new'),
   ('cancelled','cancelled','visitor','booking_changed'),('cancelled','cancelledTeacher','her','booking_new'),
   ('payment_review','paymentReview','her','booking_new')) m(event,kind,recipient,grid),
  (VALUES ('whatsapp',1),('sms',2)) c(channel,n)
  WHERE m.event=p_event ORDER BY m.recipient DESC,c.n LOOP
  written:=written+appointment_system.queue_message_row('booking',b.id,NULL,NULL,b.revision,coalesce(p_event_key,''),item.kind,
   item.recipient,item.channel,item.grid,CASE WHEN item.recipient='visitor' THEN visitor_language ELSE her_language END,facts,
   appointment_system.message_booking_snapshot(b.id,contact,p_previous,change,item.recipient='visitor')
    ||CASE WHEN p_event='payment_review' THEN jsonb_build_object('review',
     appointment_system.message_review(substring(coalesce(p_event_key,'') FROM '^payment_review:(.*)$'))) ELSE '{}'::jsonb END,
   CASE WHEN item.recipient='visitor' THEN CASE WHEN b.phone ~ '^\+[1-9][0-9]{6,14}$' THEN b.phone END
    ELSE appointment_system.message_her_phone(contact) END,
   spec,hold AND item.channel='whatsapp',NULL);
 END LOOP;
 -- 080 (B5): the day-before reminder of this revision, per channel, due `reminder_hours_before` hours before the start
 -- and only when that is at least an hour away; the grid row decides it (absent: none).
 IF p_event IN ('confirmed','moved','contact_corrected','reminder') AND b.state='confirmed'
  AND jsonb_typeof(spec#>'{messages,grid,booking_reminder}')='object' THEN
  due:=b.starts_at-make_interval(hours=>CASE WHEN appointment_system.bounded_integer(spec#>'{messages,reminder_hours_before}',2,72)
   THEN (spec#>>'{messages,reminder_hours_before}')::integer ELSE 24 END);
  IF due>=clock_timestamp()+interval '1 hour' THEN
   FOR item IN SELECT * FROM (VALUES ('whatsapp',1),('sms',2)) c(channel,n) ORDER BY c.n LOOP
    written:=written+appointment_system.queue_message_row_at('booking',b.id,NULL,NULL,b.revision,'','reminder','visitor',
     item.channel,'booking_reminder',visitor_language,facts,appointment_system.message_booking_snapshot(b.id,contact,NULL,NULL,true),
     CASE WHEN b.phone ~ '^\+[1-9][0-9]{6,14}$' THEN b.phone END,spec,hold AND item.channel='whatsapp',NULL,due);
   END LOOP;
   -- The email: only while its switch and cell are on, the booking has an email and the current pack words it.
   IF spec#>'{messages,channels,email}'='true'::jsonb AND spec#>'{messages,grid,booking_reminder,email}'='true'::jsonb
    AND coalesce(b.email,'')<>'' AND EXISTS(SELECT 1 FROM appointment_system.message_pack_now() p,
     jsonb_array_elements(p.pack->'kinds') k WHERE k->>'id'='reminder' AND k->'channels' ? 'email') THEN
    INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,next_attempt_at,send_deadline_at,payload)
    VALUES(gen_random_uuid(),b.id,'booking_reminder','customer',b.revision,CASE WHEN hold THEN 'infinity'::timestamptz ELSE due END,
     b.starts_at,CASE WHEN hold THEN jsonb_build_object('reminder_due_at',due) END)
    ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
   END IF;
  END IF;
 END IF;
 RETURN written;
END $function$;

-- Re-made from its running definition (063_plug_catalogue.sql); 080: a new revision or leaving `confirmed` also suppresses the earlier revision's reminders still
-- waiting (WhatsApp and SMS `pending`; the email not yet tried); a new revision that is neither a move nor a
-- contact correction queues the new revision's reminder (event `reminder`).
CREATE OR REPLACE FUNCTION appointment_system.format3_messages_booking()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 IF NEW.service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb THEN RETURN NULL; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state='confirmed' THEN PERFORM appointment_system.queue_format3_booking(NEW.id,'confirmed',NULL,''); END IF;
  RETURN NULL;
 END IF;
 IF NEW.revision>OLD.revision OR (OLD.state='confirmed' AND NEW.state<>'confirmed') THEN
  UPDATE appointment_system.message_jobs SET state='suppressed',last_error_code='message_obsolete_revision'
  WHERE subject='booking' AND booking_id=NEW.id AND state='held' AND (revision<NEW.revision OR NEW.state<>'confirmed');
  UPDATE appointment_system.delivery_jobs SET state='suppressed',last_error_code='email_obsolete_revision'
  WHERE booking_id=NEW.id AND kind='booking_ack' AND state='pending' AND next_attempt_at='infinity'
   AND first_attempt_at IS NULL AND lease_token IS NULL AND (booking_revision<NEW.revision OR NEW.state<>'confirmed');
  -- 080 (B5): the reminders waiting for their day.
  UPDATE appointment_system.message_jobs SET state='suppressed',last_error_code='message_obsolete_revision'
  WHERE subject='booking' AND booking_id=NEW.id AND kind='reminder' AND state='pending'
   AND (revision<NEW.revision OR NEW.state<>'confirmed');
  UPDATE appointment_system.delivery_jobs SET state='suppressed',last_error_code='email_obsolete_revision'
  WHERE booking_id=NEW.id AND kind='booking_reminder' AND state='pending' AND first_attempt_at IS NULL AND lease_token IS NULL
   AND (booking_revision<NEW.revision OR NEW.state<>'confirmed');
 END IF;
 IF OLD.state IN ('held','payment_review','expired') AND NEW.state='confirmed' THEN
  PERFORM appointment_system.queue_format3_booking(NEW.id,'confirmed',NULL,'');
 ELSIF OLD.state='confirmed' AND NEW.state='cancelled' THEN
  IF NEW.cancelled_at IS NULL OR NEW.cancelled_at<NEW.starts_at THEN
   PERFORM appointment_system.queue_format3_booking(NEW.id,'cancelled',NULL,'');
  END IF;
 ELSIF OLD.state='confirmed' AND NEW.state='confirmed' AND NEW.revision>OLD.revision THEN
  IF NEW.starts_at IS DISTINCT FROM OLD.starts_at OR NEW.ends_at IS DISTINCT FROM OLD.ends_at THEN
   PERFORM appointment_system.queue_format3_booking(NEW.id,'moved',jsonb_build_object('starts_at',OLD.starts_at,'ends_at',OLD.ends_at,
    'revision',OLD.revision,'ical_uid',(SELECT ical_uid FROM appointment_system.meeting_events WHERE booking_id=OLD.id AND booking_revision=OLD.revision)),'');
  ELSIF NEW.phone IS DISTINCT FROM OLD.phone OR NEW.email IS DISTINCT FROM OLD.email THEN
   PERFORM appointment_system.queue_format3_booking(NEW.id,'contact_corrected',NULL,'');
  ELSE
   PERFORM appointment_system.queue_format3_booking(NEW.id,'reminder',NULL,'');
  END IF;
 END IF;
 RETURN NULL;
END $function$;

-- Re-made from its running definition (053_format_3_messages.sql); 080: a held row keeps its due time (the reminder's), never earlier than now; the email reminder held
-- for the meeting is due at its own time.
CREATE OR REPLACE FUNCTION appointment_system.release_format3_messages(p_booking uuid, p_revision integer)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE b appointment_system.bookings%ROWTYPE; link text; uid text; released integer;
BEGIN
 SELECT * INTO b FROM appointment_system.bookings WHERE id=p_booking;
 IF NOT FOUND THEN RETURN 0; END IF;
 UPDATE appointment_system.message_jobs SET state='suppressed',last_error_code='message_obsolete_revision'
 WHERE subject='booking' AND booking_id=b.id AND state='held' AND (revision<>b.revision OR b.state<>'confirmed');
 SELECT meet_url,ical_uid INTO link,uid FROM appointment_system.meeting_events
 WHERE booking_id=b.id AND booking_revision=p_revision AND state='ready';
 IF link IS NULL OR p_revision IS DISTINCT FROM b.revision OR b.state<>'confirmed' THEN RETURN 0; END IF;
 UPDATE appointment_system.message_jobs SET state='pending',
  next_attempt_at=greatest(clock_timestamp(),coalesce(next_attempt_at,clock_timestamp())),
  snapshot=CASE WHEN snapshot IS NULL THEN NULL ELSE jsonb_set(snapshot||jsonb_build_object('ical_uid',uid),'{booking,meet_url}',to_jsonb(link)) END
 WHERE subject='booking' AND booking_id=b.id AND revision=p_revision AND state='held';
 GET DIAGNOSTICS released=ROW_COUNT;
 UPDATE appointment_system.delivery_jobs SET next_attempt_at=greatest(clock_timestamp(),
  coalesce((payload->>'reminder_due_at')::timestamptz,clock_timestamp()))
 WHERE booking_id=b.id AND booking_revision=p_revision AND kind='booking_reminder' AND recipient_role='customer'
  AND state='pending' AND next_attempt_at='infinity';
 RETURN released;
END $function$;

-- Re-made from its running definition (053_format_3_messages.sql); 080: the email reminder is the pack kind `reminder`.
CREATE OR REPLACE FUNCTION appointment_system.message_email_payload(p_booking uuid, p_revision integer, p_kind text, p_role text, p_payload jsonb, p_event_key text)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE b appointment_system.bookings%ROWTYPE; spec jsonb:=appointment_system.current_business(); provider jsonb; contact jsonb;
 change text; pack_kind text; pack appointment_system.message_packs%ROWTYPE; states jsonb; visitor boolean:=p_role='customer';
 made jsonb; earlier jsonb;
BEGIN
 SELECT * INTO b FROM appointment_system.bookings WHERE id=p_booking;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT entry INTO provider FROM jsonb_array_elements(CASE WHEN jsonb_typeof(spec->'providers')='array' THEN spec->'providers'
  ELSE '[]'::jsonb END) entry WHERE entry->>'id'=b.resource_id;
 contact:=appointment_system.message_her_contact(b.resource_id);
 change:=CASE WHEN p_payload->>'change_kind' IN ('rescheduled','contact_corrected') THEN p_payload->>'change_kind' END;
 pack_kind:=CASE p_kind
  WHEN 'booking_ack' THEN CASE WHEN change='rescheduled' THEN CASE WHEN visitor THEN 'moved' ELSE 'movedTeacher' END
   WHEN visitor THEN 'booking' ELSE 'bookingTeacher' END
  WHEN 'booking_cancelled' THEN CASE WHEN visitor THEN 'cancelled' ELSE 'cancelledTeacher' END
  WHEN 'payment_review' THEN 'paymentReview' WHEN 'booking_reminder' THEN 'reminder' END;
 SELECT * INTO pack FROM appointment_system.message_pack_now();
 SELECT k->'states' INTO states FROM jsonb_array_elements(CASE WHEN pack.revision IS NOT NULL THEN pack.pack->'kinds' ELSE '[]'::jsonb END) k
 WHERE k->>'id'=pack_kind;
 -- The event to cancel (WT's finding): a move's `previous` is the time before it (its UID, else the latest meeting
 -- made before it); a contact correction's and a cancellation's `previous` is the latest meeting made before this
 -- revision, and a cancellation's `ical_uid` is that meeting's (a staff cancel raises the revision past it).
 made:=appointment_system.message_meeting_made(b.id,p_revision);
 earlier:=CASE WHEN change='rescheduled' THEN appointment_system.message_previous(b.id,p_revision)
  WHEN change='contact_corrected' OR p_kind='booking_cancelled' THEN made END;
 IF change='rescheduled' AND earlier IS NOT NULL AND earlier->>'ical_uid' IS NULL AND made IS NOT NULL THEN
  earlier:=earlier||jsonb_build_object('ical_uid',made->'ical_uid'); END IF;
 RETURN appointment_system.message_booking_snapshot(b.id,contact,earlier,change,visitor)
  ||CASE WHEN p_kind='booking_cancelled' THEN jsonb_build_object('ical_uid',made->'ical_uid') ELSE '{}'::jsonb END
  ||CASE WHEN p_kind='payment_review' THEN jsonb_build_object('review',appointment_system.message_review(p_event_key)) ELSE '{}'::jsonb END
  ||jsonb_build_object('pack_kind',pack_kind,'pack_revision',pack.revision,
   'state',CASE WHEN states IS NOT NULL THEN appointment_system.message_state(states,appointment_system.message_booking_facts(b,contact)) END,
   'language',CASE WHEN visitor THEN coalesce(to_jsonb(b)->>'language',spec->'languages'->>0,'en')
    ELSE coalesce(provider->>'message_language',b.service_snapshot->>'message_language',spec->'languages'->>0,'en') END);
END $function$;

-- Re-made from its running definition (053_format_3_messages.sql); 080: a format 3 booking's email reminder is made from the pack, as its confirmation is.
CREATE OR REPLACE FUNCTION appointment_system.entry_claim_email_delivery()
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE j appointment_system.delivery_jobs%ROWTYPE; b appointment_system.bookings%ROWTYPE; candidate record; link text;
BEGIN
 FOR candidate IN SELECT id,booking_id FROM appointment_system.delivery_jobs
   WHERE appointment_system.is_email_job(kind,recipient_role) AND state IN ('pending','retry_wait','delivery_unknown','processing')
   AND next_attempt_at<=clock_timestamp() AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp())
   ORDER BY next_attempt_at,id LIMIT 20 LOOP
  SELECT * INTO b FROM appointment_system.bookings WHERE id=candidate.booking_id FOR SHARE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=candidate.id
    AND state IN ('pending','retry_wait','delivery_unknown','processing') AND next_attempt_at<=clock_timestamp()
    AND(lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  IF j.provider_id IS NOT NULL THEN
    UPDATE appointment_system.delivery_jobs SET state='completed',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
    CONTINUE;
  END IF;
  IF j.kind<>'payment_review' AND (j.booking_revision<>b.revision OR
    (j.kind='booking_cancelled' AND b.state<>'cancelled') OR (j.kind<>'booking_cancelled' AND b.state<>'confirmed')) THEN
    UPDATE appointment_system.delivery_jobs SET state=CASE WHEN first_attempt_at IS NULL THEN 'suppressed' ELSE 'needs_review' END,
      last_error_code='email_obsolete_revision',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
    CONTINUE;
  END IF;
  IF coalesce(j.send_deadline_at,CASE WHEN j.kind IN ('booking_ack','booking_details') THEN b.starts_at ELSE clock_timestamp()+interval '24 hours' END)<=clock_timestamp() THEN
    UPDATE appointment_system.delivery_jobs SET state=CASE WHEN first_attempt_at IS NULL THEN 'suppressed' ELSE 'needs_review' END,
     last_error_code='email_deadline_passed',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;CONTINUE;
  END IF;
  IF j.kind IN ('booking_details','booking_receipt') AND b.service_snapshot->>'meeting'='google_meet' THEN
    SELECT meet_url INTO link FROM appointment_system.meeting_events WHERE booking_id=b.id AND booking_revision=b.revision AND state='ready';
    IF link IS NULL THEN
      IF j.kind='booking_receipt' AND EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE booking_id=b.id
       AND booking_revision=b.revision AND kind='booking_calendar' AND state='needs_review') THEN
       UPDATE appointment_system.delivery_jobs SET state='needs_review',last_error_code='email_meeting_unavailable',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
      ELSE
       UPDATE appointment_system.delivery_jobs SET next_attempt_at=least(clock_timestamp()+interval '30 seconds',coalesce(send_deadline_at,b.starts_at)) WHERE id=j.id;
      END IF;
      CONTINUE;
    END IF;
  END IF;
  IF j.attempts>=20 THEN UPDATE appointment_system.delivery_jobs SET state='needs_review',last_error_code='job_attempt_limit',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;CONTINUE; END IF;
  UPDATE appointment_system.delivery_jobs SET state='processing',lease_token=gen_random_uuid(),
    lease_expires_at=clock_timestamp()+interval '90 seconds',attempts=attempts+1,
    send_deadline_at=coalesce(send_deadline_at,CASE WHEN kind IN ('booking_ack','booking_details') THEN b.starts_at
      ELSE clock_timestamp()+interval '24 hours' END),
    destination=coalesce(destination,CASE WHEN recipient_role='customer' THEN b.email WHEN recipient_role='resource' THEN appointment_system.installation_value('resource_notifications.'||b.resource_id) WHEN recipient_role='agency' THEN appointment_system.installation_value('owners.agency_email') ELSE appointment_system.installation_value('owners.client_email') END),
    payload=CASE WHEN message_snapshot IS NULL AND first_attempt_at IS NULL AND b.service_snapshot->'settings_version'='3'::jsonb
      AND kind IN ('booking_ack','booking_cancelled','payment_review','booking_reminder') THEN appointment_system.message_email_payload(b.id,booking_revision,kind,recipient_role,payload,event_key)
      WHEN message_snapshot IS NULL AND first_attempt_at IS NULL THEN coalesce(payload,'{}'::jsonb)||jsonb_build_object('booking_id',b.id,'reference',b.request_id,'service',b.service_snapshot->>'name',
      'starts_at',b.starts_at,'ends_at',b.ends_at,'amount_paise',b.amount_paise,'currency',b.currency,'practice_timezone',b.practice_timezone,'meeting',b.service_snapshot->>'meeting',
      'meet_url',CASE WHEN kind IN ('booking_details','booking_receipt') THEN link ELSE NULL END)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('facts_version',2,'resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name','payment_method',b.payment_method,'amount_due_paise',CASE WHEN appointment_system.paid_outside(b.payment_method) AND b.state='confirmed' THEN b.amount_paise ELSE 0 END,'location',b.service_snapshot->'location','display_duration',b.service_snapshot->'display_duration')||CASE WHEN b.payment_method='direct' THEN jsonb_build_object('direct_note',b.service_snapshot->'direct_note') ELSE '{}'::jsonb END ELSE '{}'::jsonb END ELSE payload END
    WHERE id=j.id RETURNING * INTO j;
  RETURN to_jsonb(j);
 END LOOP;
 RETURN NULL;
END $function$;

-- Re-made from its running definition (053_format_3_messages.sql); 080: (request M-2) the email reminder is a format 3 email kind (no longer suppressed as
-- `email_kind_unavailable`).
CREATE OR REPLACE FUNCTION appointment_system.hold_format3_confirmation()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE snapshot jsonb;
BEGIN
 IF NOT appointment_system.is_email_job(NEW.kind,NEW.recipient_role) OR NEW.state IS DISTINCT FROM 'pending' THEN RETURN NEW; END IF;
 SELECT service_snapshot INTO snapshot FROM appointment_system.bookings WHERE id=NEW.booking_id;
 IF snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb THEN RETURN NEW; END IF;
 IF NEW.kind NOT IN ('booking_ack','booking_cancelled','payment_review','booking_reminder') THEN
  NEW.state:='suppressed'; NEW.last_error_code:='email_kind_unavailable';
 ELSIF NEW.kind='booking_ack' AND snapshot->>'meeting'='google_meet'
  AND NOT EXISTS(SELECT 1 FROM appointment_system.meeting_events WHERE booking_id=NEW.booking_id
   AND booking_revision=NEW.booking_revision AND state='ready') THEN
  NEW.next_attempt_at:='infinity'; NEW.send_deadline_at:=NULL;
 END IF;
 RETURN NEW;
END $function$;

-- 3. The plug's message actions (C3, build map 11 sections 7 and 8). Each takes the lease's session, client and origin
-- (the 060 staff functions' first three), answers `access_unavailable` when the session is not an owner-scope one and
-- `not_allowed` for any identity but the master's (`plug_master_scope`, 065), and never answers a key.

-- New: `messages.state`'s database half. Each channel's connection as the team's step recorded it (state, mode, sender,
-- when; null when never recorded; Python adds `declared` from the host value), the current pack's revision, digest,
-- languages, body templates and registered templates per channel, today's queued WhatsApp and SMS against the daily
-- limit (`message_day_count`, 053), and the phone code's switch and effective state (076's `phone_code_effective`).
CREATE FUNCTION appointment_system.plug_messages_state(p_session text,p_client text,p_origin text) RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE scope jsonb; spec jsonb; pack appointment_system.message_packs%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind'<>'owner' THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF NOT appointment_system.plug_master_scope(scope) THEN RETURN jsonb_build_object('code','not_allowed'); END IF;
 spec:=appointment_system.current_business();
 SELECT * INTO pack FROM appointment_system.message_pack_now();
 RETURN jsonb_build_object('code','ok',
  'channels',(SELECT jsonb_object_agg(c.channel,jsonb_build_object('connection',m.state,'mode',m.mode,'sender',m.sender,
    'checked_at',m.checked_at)) FROM (VALUES ('whatsapp'),('sms')) c(channel)
   LEFT JOIN appointment_system.message_connections m ON m.channel=c.channel),
  'pack',CASE WHEN pack.revision IS NOT NULL THEN jsonb_build_object('revision',pack.revision,'digest',pack.digest,
    'loaded_at',pack.loaded_at,'languages',pack.pack->'languages',
    'templates',(SELECT jsonb_build_object('whatsapp',count(*) FILTER (WHERE t.value->>'channel'='whatsapp'),
      'sms',count(*) FILTER (WHERE t.value->>'channel'='sms'))
     FROM jsonb_each(pack.pack->'templates') t WHERE t.value->>'part'='body'),
    'registered',(SELECT jsonb_build_object('whatsapp',count(*) FILTER (WHERE jsonb_typeof(r.value->'whatsapp')='object'),
      'sms',count(*) FILTER (WHERE jsonb_typeof(r.value->'sms')='object')) FROM jsonb_each(pack.pack->'registered') r)) END,
  'today',jsonb_build_object('sent',appointment_system.message_day_count(),
   'limit',CASE WHEN appointment_system.bounded_integer(spec#>'{messages,daily_limit}',1,5000)
    THEN (spec#>>'{messages,daily_limit}')::integer END),
  'phone_code',jsonb_build_object('switch',coalesce(spec#>'{booking_verification,sms}'='true'::jsonb,false),
   'effective',coalesce(appointment_system.phone_code_effective(spec),false)));
END $function$;

-- New: `messages.connect`, `check` and `disconnect` record the channel through the team's own writer
-- (`configure_message_connection`, 053: the state, the mode the installation accepted, the sender; it recomputes the
-- read). The MSG91 read happens in Python before this call, never inside it. A value the writer refuses answers
-- `connection_refused`, nothing changed.
CREATE FUNCTION appointment_system.plug_messages_record(p_session text,p_client text,p_origin text,p_channel text,p_state text,
 p_mode text,p_sender text) RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE scope jsonb; saved jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind'<>'owner' THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF NOT appointment_system.plug_master_scope(scope) THEN RETURN jsonb_build_object('code','not_allowed'); END IF;
 BEGIN
  saved:=appointment_system.configure_message_connection(p_channel,p_state,p_mode,p_sender);
 EXCEPTION WHEN SQLSTATE 'P0422' THEN
  RETURN jsonb_build_object('code','connection_refused');
 END;
 RETURN jsonb_build_object('code','ok')||saved;
END $function$;

-- New: `messages.pack_load` and `messages.ids` load a pack through S's `configure_message_pack` (076; the same digest as
-- the current pack answers its revision again); with no pack and no reason it answers the current pack (what `ids` adds
-- its approved ids to). The database's own refusals answer `message_pack_meeting_words_missing` (with the missing line
-- as `place`), `invalid_request` (the reason) or `message_pack_invalid`, nothing loaded.
CREATE FUNCTION appointment_system.plug_messages_pack(p_session text,p_client text,p_origin text,p_pack jsonb,p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE scope jsonb; pack appointment_system.message_packs%ROWTYPE; loaded jsonb; refused text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL OR scope->>'kind'<>'owner' THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF NOT appointment_system.plug_master_scope(scope) THEN RETURN jsonb_build_object('code','not_allowed'); END IF;
 IF p_pack IS NULL AND p_reason IS NULL THEN
  SELECT * INTO pack FROM appointment_system.message_pack_now();
  RETURN jsonb_build_object('code','ok','pack',CASE WHEN pack.revision IS NOT NULL THEN
   jsonb_build_object('revision',pack.revision,'digest',pack.digest,'pack',pack.pack) END);
 END IF;
 BEGIN
  loaded:=appointment_system.configure_message_pack(p_pack,p_reason);
 EXCEPTION WHEN SQLSTATE 'P0422' THEN
  GET STACKED DIAGNOSTICS refused=MESSAGE_TEXT;
  RETURN CASE WHEN refused LIKE 'message pack missing %' THEN
    jsonb_build_object('code','message_pack_meeting_words_missing','place',substr(refused,22))
   WHEN refused='invalid message pack reason' THEN jsonb_build_object('code','invalid_request')
   ELSE jsonb_build_object('code','message_pack_invalid') END;
 END;
 RETURN jsonb_build_object('code','loaded','revision',loaded->'revision','digest',loaded->'digest');
END $function$;

-- 4. New (security review 04, L2): the private link's token only in the fragment of the website's own address, never a
-- query string or another host, so no server, log, `Referer` header or analytics tool receives it. `configure_message_pack`
-- (076, S) checks `site`; this trigger refuses a pack whose `links.myBooking` is, in any of its languages, anything but
-- `<site>/<path>#k={linkKey}` (no query, no other fragment and no other gap in the path). Python's twin:
-- `message_pack.my_booking_address` (judged before any load). A pack without `links.myBooking` is unchanged.
CREATE FUNCTION appointment_system.refuse_pack_link_outside_fragment() RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE site text; address text; lang text;
BEGIN
 -- A pack without links.myBooking (or without links at all) is unchanged; coalesce keeps an absent links from falling through.
 IF NOT coalesce((NEW.pack->'links') ? 'myBooking', false) THEN RETURN NEW; END IF;
 site:=NEW.pack->>'site';
 IF site IS NULL OR jsonb_typeof(NEW.pack->'links'->'myBooking') IS DISTINCT FROM 'object'
   OR jsonb_typeof(NEW.pack->'languages') IS DISTINCT FROM 'array' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message pack';
 END IF;
 FOR lang IN SELECT jsonb_array_elements_text(NEW.pack->'languages') LOOP
  address:=NEW.pack->'links'->'myBooking'->>lang;
  IF address IS NULL OR left(address,length(site)+1)<>site||'/' OR right(address,12)<>'#k={linkKey}'
    OR substr(address,length(site)+1,length(address)-length(site)-12) ~ '[?#{}]' THEN
   RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message pack';
  END IF;
 END LOOP;
 RETURN NEW;
END $function$;

CREATE TRIGGER message_packs_private_link BEFORE INSERT ON appointment_system.message_packs
 FOR EACH ROW EXECUTE FUNCTION appointment_system.refuse_pack_link_outside_fragment();

REVOKE ALL ON FUNCTION appointment_system.queue_message_row_at(text,uuid,uuid,text,integer,text,text,text,text,text,text,jsonb,jsonb,
 text,jsonb,boolean,text,timestamp with time zone),appointment_system.refuse_pack_link_outside_fragment(),
 appointment_system.plug_messages_state(text,text,text),
 appointment_system.plug_messages_record(text,text,text,text,text,text,text),
 appointment_system.plug_messages_pack(text,text,text,jsonb,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.plug_messages_state(text,text,text),
 appointment_system.plug_messages_record(text,text,text,text,text,text,text),
 appointment_system.plug_messages_pack(text,text,text,jsonb,text) TO appointment_system_company_access;
RESET ROLE;
