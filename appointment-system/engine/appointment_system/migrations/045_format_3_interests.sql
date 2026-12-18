-- Course interests under format 3 (specification 04, S3, S8, S12-S14; P2, chunk 03 part B): the
-- postcard form's interest is admitted by the database itself, behind site.enquiry, site.offers, the
-- course's own switch, the teacher's switch for it and the teacher's own status, with one quota per
-- mobile number and one per email address. The email-code enquiry of 001 stays version 1/2 only
-- (refuse_format_3_enquiry, 041). Earlier migrations and saved records stay unchanged; functions of
-- 001-044 change only by CREATE OR REPLACE, each keeping its signature, owner, grants and attributes.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- B1b. A quota per mobile number (D12): the same rule as contact_email, 3 an hour in fixed hour
-- windows. The scope list is 037's plus the new scope; the function is 001's body with one more arm.
ALTER TABLE appointment_system.request_limits DROP CONSTRAINT request_limits_scope_check;
ALTER TABLE appointment_system.request_limits ADD CONSTRAINT request_limits_scope_check CHECK
 (scope=ANY(ARRAY['context','availability','receipt','checkout','studio','studio_status',
 'contact_start','contact_email','contact_read','contact_verify',
 'booking_lookup_minute','booking_lookup_quarter_hour','contact_phone']));

CREATE OR REPLACE FUNCTION appointment_system.entry_consume_request_limit(p_scope text, p_key text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE instant timestamptz := clock_timestamp();
        start_at timestamptz; width integer; maximum integer; used integer;
BEGIN
    CASE p_scope
      WHEN 'contact_start' THEN width:=3600; maximum:=10;
      WHEN 'contact_email' THEN width:=3600; maximum:=3;
      WHEN 'contact_phone' THEN width:=3600; maximum:=3;
      WHEN 'contact_read' THEN width:=60; maximum:=30;
      WHEN 'contact_verify' THEN width:=3600; maximum:=30;
      WHEN 'studio' THEN width:=3600; maximum:=20;
      WHEN 'studio_status' THEN width:=60; maximum:=60;
      WHEN 'context' THEN width:=3600; maximum:=20;
      WHEN 'availability' THEN width:=60; maximum:=60;
      WHEN 'receipt' THEN width:=60; maximum:=30;
      WHEN 'checkout' THEN width:=3600; maximum:=30;
      ELSE RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='unsupported request scope';
    END CASE;
    start_at:=to_timestamp(floor(extract(epoch FROM instant)/width)*width);
    INSERT INTO appointment_system.request_limits(scope,key_digest,window_start,expires_at,attempts)
      VALUES(p_scope,p_key,start_at,start_at+make_interval(secs=>width)+interval '24 hours',1)
      ON CONFLICT(scope,key_digest,window_start) DO UPDATE
      SET attempts=least(appointment_system.request_limits.attempts+1,maximum+1)
      RETURNING attempts INTO used;
    RETURN jsonb_build_object('allowed',used<=maximum,
      'retry_after',greatest(1,ceil(extract(epoch FROM start_at+make_interval(secs=>width)-instant))::integer));
END
$$;

-- B1c step 4. The exact shape of an interest (D13, D15, D20, D21), the same rules as Python's
-- InterestInput and interest_payload, so a request the model accepts is never refused here for its
-- form alone. Exactly 14 keys. Ids by the settings document's own rule (041 settings_id); the name
-- trimmed, 2-100 characters; the mobile number in the engine's form; email '' or an address (043's
-- rule); 0-6 topics of 1-40 characters and none without a course; a note of up to 1000 characters.
-- Control characters by the engine's one rule (041 no_control_characters, Python's
-- settings.CONTROL_CHARACTER): U+0001-U+001F, U+007F and U+0080-U+009F (U+0000 never reaches jsonb);
-- none in the name or a topic, only the line break in the note. Format characters (joiners, line
-- and paragraph separators, direction marks) stay allowed, as in the settings document: Hindi text
-- needs the joiners U+200C/U+200D. The legacy keys every existing reader uses must equal their one
-- construction, byte for byte, so the stored subject and message never disagree with what was sent:
--   subject = 'Course interest: ' || (offer_id or 'not decided yet') || a space, U+00B7, a space || teacher_id
--   message = note, or with topics: note, a line break only after a non-empty note, 'Topics: ' and
--             the topics joined by ', '
-- Checked one step at a time, so nothing is measured before its type is known.
CREATE FUNCTION appointment_system.interest_payload_valid(p_payload jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE topics jsonb; note text; expected text;
BEGIN
 IF NOT coalesce(appointment_system.exact_keys(p_payload,ARRAY['format','teacher_id','offer_id','name','phone','email','topics',
   'note','consent','subject','message','source','kind','service_interest']),false) THEN RETURN false; END IF;
 IF octet_length(p_payload::text)>16000
  OR jsonb_typeof(p_payload->'format') IS DISTINCT FROM 'number' OR p_payload->>'format' IS DISTINCT FROM '3'
  OR NOT appointment_system.settings_id(p_payload->'teacher_id')
  OR jsonb_typeof(p_payload->'offer_id') NOT IN ('null','string')
  OR (jsonb_typeof(p_payload->'offer_id')='string' AND NOT appointment_system.settings_id(p_payload->'offer_id'))
  OR NOT appointment_system.bounded_text(p_payload->'name',2,100) OR NOT appointment_system.no_control_characters(p_payload->'name')
  OR jsonb_typeof(p_payload->'phone') IS DISTINCT FROM 'string' OR p_payload->>'phone' !~ '^\+[1-9][0-9]{6,14}$'
  OR jsonb_typeof(p_payload->'email') IS DISTINCT FROM 'string'
  OR (p_payload->>'email'<>'' AND (p_payload->>'email' !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$'
   OR length(p_payload->>'email') NOT BETWEEN 3 AND 254))
  OR jsonb_typeof(p_payload->'topics') IS DISTINCT FROM 'array'
  OR jsonb_typeof(p_payload->'note') IS DISTINCT FROM 'string'
  OR p_payload->'consent' IS DISTINCT FROM 'true'::jsonb
  OR p_payload->'source' IS DISTINCT FROM '"course"'::jsonb OR p_payload->'kind' IS DISTINCT FROM '"interest"'::jsonb
  OR p_payload->'service_interest' IS DISTINCT FROM p_payload->'offer_id'
  OR jsonb_typeof(p_payload->'subject') IS DISTINCT FROM 'string' OR jsonb_typeof(p_payload->'message') IS DISTINCT FROM 'string'
 THEN RETURN false; END IF;
 topics:=p_payload->'topics'; note:=p_payload->>'note';
 IF jsonb_array_length(topics)>6 OR (jsonb_array_length(topics)>0 AND p_payload->'offer_id'='null'::jsonb)
  OR length(note)>1000 OR note ~ '[\u0001-\u0009\u000B-\u001F\u007F-\u009F]'
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(topics) topic WHERE jsonb_typeof(topic)<>'string'
   OR length(topic#>>'{}') NOT BETWEEN 1 AND 40 OR NOT appointment_system.no_control_characters(topic))
 THEN RETURN false; END IF;
 IF p_payload->>'subject' IS DISTINCT FROM
   'Course interest: '||coalesce(p_payload->>'offer_id','not decided yet')||' '||chr(183)||' '||(p_payload->>'teacher_id')
 THEN RETURN false; END IF;
 expected:=CASE WHEN jsonb_array_length(topics)=0 THEN note
  ELSE note||CASE WHEN note<>'' THEN chr(10) ELSE '' END||'Topics: '||
   (SELECT string_agg(topic,', ' ORDER BY n) FROM jsonb_array_elements_text(topics) WITH ORDINALITY entry(topic,n)) END;
 RETURN p_payload->>'message' IS NOT DISTINCT FROM expected;
END $_$;

-- B1c. Admission of a course interest under format 3 (D11-D22). Reached only through
-- api_start_interest, which has taken the maintenance barrier and the caller check. Lock order:
-- shared 83124/5 -> the caller check (shared 83124/5 again, never 4) -> the request lock ->
-- intake_settings FOR SHARE. It never takes 83124/4 or control_product_state (D18; migration 030):
-- switching booking on or off never stalls an interest, while a settings save in flight is waited
-- for, and its switches then decide (S3). Every refusal is a returned code and comes before the
-- insert, so a refused interest leaves no row and no job; shape comes before the switches, and both
-- before the quotas, so a request refused for its form or a switch uses up no count.
CREATE FUNCTION appointment_system.entry_start_interest_v3(p_id uuid, p_receipt text, p_fingerprint text, p_payload jsonb, p_phone_key text, p_email_key text, p_receipt_key text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE e appointment_system.enquiries%ROWTYPE; saved appointment_system.intake_settings%ROWTYPE; spec jsonb;
 offer jsonb; teacher jsonb; phone_quota jsonb; email_quota jsonb; acknowledged boolean; instant timestamptz;
BEGIN
 -- 1. The enquiries' own request lock (001), before any row is read.
 PERFORM pg_advisory_xact_lock(hashtextextended('appointment-contact:'||p_id::text,0));
 -- 2. Replay: the same receipt, fingerprint and payload answer what was saved, even after a switch
 -- went off; anything else under this id is a conflict.
 SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=p_id FOR UPDATE;
 IF FOUND THEN
  IF e.receipt_digest IS DISTINCT FROM p_receipt OR e.request_fingerprint IS DISTINCT FROM p_fingerprint
   OR e.payload IS DISTINCT FROM p_payload THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN appointment_system.enquiry_view(p_id,p_receipt);
 END IF;
 -- 3. The flag row FOR SHARE (S3), then the saved document in a separate statement, so a save in
 -- flight is waited for and then read whole. Only format 3 has interests.
 SELECT * INTO saved FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=saved.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','contact_unavailable'); END IF;
 -- 4. Shape, and the request's own values; the email key exactly when an email was given.
 IF p_id IS NULL OR p_receipt IS NULL OR p_receipt !~ '^[a-f0-9]{64}$' OR p_fingerprint IS NULL OR p_fingerprint !~ '^[a-f0-9]{64}$'
  OR p_phone_key IS NULL OR p_phone_key !~ '^[a-f0-9]{64}$'
  OR p_receipt_key IS NULL OR p_receipt_key !~ '^[a-z0-9][a-z0-9_-]{0,31}$'
  OR NOT appointment_system.interest_payload_valid(p_payload) THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 IF (p_payload->>'email'='') IS DISTINCT FROM (p_email_key IS NULL)
  OR (p_email_key IS NOT NULL AND p_email_key !~ '^[a-f0-9]{64}$') THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 -- 5. Switches (D14), by the read's own rule: the form, then a teacher the read lists, for this
 -- course or, with no course chosen yet, for at least one course.
 IF spec#>'{site,enquiry}' IS DISTINCT FROM 'true'::jsonb THEN RETURN jsonb_build_object('code','enquiry_closed'); END IF;
 IF p_payload->'offer_id'='null'::jsonb THEN
  IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'offers') course(item)
   CROSS JOIN LATERAL jsonb_array_elements(course.item->'teachers') listed(entry)
   WHERE listed.entry->'provider_id'=p_payload->'teacher_id' AND appointment_system.public_read_teacher_listed(spec,course.item,listed.entry))
  THEN RETURN jsonb_build_object('code','offer_unavailable'); END IF;
 ELSE
  SELECT item INTO offer FROM jsonb_array_elements(spec->'offers') item WHERE item->'id'=p_payload->'offer_id';
  SELECT entry INTO teacher FROM jsonb_array_elements(offer->'teachers') entry WHERE entry->'provider_id'=p_payload->'teacher_id';
  IF offer IS NULL OR teacher IS NULL OR NOT appointment_system.public_read_teacher_listed(spec,offer,teacher) THEN
   RETURN jsonb_build_object('code','offer_unavailable'); END IF;
 END IF;
 -- 6. Quotas: every attempt counts against each key it names, then either limit refuses it.
 phone_quota:=appointment_system.consume_request_limit('contact_phone',p_phone_key);
 IF p_email_key IS NOT NULL THEN email_quota:=appointment_system.consume_request_limit('contact_email',p_email_key); END IF;
 IF phone_quota->>'allowed' IS DISTINCT FROM 'true' OR (p_email_key IS NOT NULL AND email_quota->>'allowed' IS DISTINCT FROM 'true') THEN
  RETURN jsonb_build_object('code','please_wait'); END IF;
 -- 7. The row, received at once (no code step, D12); email_key holds this row's quota key, the
 -- keyed digest of the mobile number (D19).
 instant:=clock_timestamp();
 INSERT INTO appointment_system.enquiries(request_id,email_key,receipt_digest,request_fingerprint,payload,code_expires_at,resend_after,verified_at,receipt_key_id)
 VALUES(p_id,p_phone_key,p_receipt,p_fingerprint,p_payload,instant,instant,instant,p_receipt_key);
 -- 8. Jobs (D16, D22), as entry_verify_enquiry queues them: the owner's notice and both Sheets
 -- always; the visitor's acknowledgement only with an email, and only while the read itself lists
 -- email for enquiry_received (the switch, the grid cell and email readiness).
 acknowledged:=p_payload->>'email'<>''
  AND (appointment_system.public_read_channels(spec,'enquiry_received',appointment_system.public_read_email_ready(spec)) ? 'email');
 INSERT INTO appointment_system.enquiry_delivery_jobs(request_id,kind,generation,deadline_at)
 SELECT p_id,k,0,instant+interval '24 hours' FROM unnest(CASE WHEN acknowledged THEN ARRAY['acknowledgement','practice_notice','client_sheet','agency_sheet']
  ELSE ARRAY['practice_notice','client_sheet','agency_sheet'] END) k;
 -- 9. The enquiry view, whose state is `received`.
 RETURN appointment_system.enquiry_view(p_id,p_receipt);
END $_$;

-- B1d. The web entry, in 043's pattern: the maintenance barrier first, then the caller check, then
-- the entry. It never calls locked_settings_version(), which takes 83124/4 (D18).
CREATE FUNCTION appointment_system.api_start_interest(p_id uuid, p_receipt text, p_fingerprint text, p_payload jsonb, p_phone_key text, p_email_key text, p_receipt_key text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 RETURN appointment_system.entry_start_interest_v3(p_id,p_receipt,p_fingerprint,p_payload,p_phone_key,p_email_key,p_receipt_key);
END $$;

REVOKE ALL ON FUNCTION appointment_system.interest_payload_valid(jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.entry_start_interest_v3(uuid,text,text,jsonb,text,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.api_start_interest(uuid,text,text,jsonb,text,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.entry_consume_request_limit(text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.api_start_interest(uuid,text,text,jsonb,text,text,text) TO appointment_system_web_access;
RESET ROLE;
