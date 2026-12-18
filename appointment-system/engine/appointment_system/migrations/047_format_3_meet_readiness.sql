-- Her booking follows her Google connection under format 3 (specification 04, S13, S16; P2, chunk 04
-- part B, B2 and B3's database guards; built in session 3.1). Her readiness itself is 042's
-- public_read_provider_ready: a current, unrevoked grant on `calendar_<id>` whose last outcome is none or
-- a passing network failure. Here its writers refresh the read, an expired connection is marked by the
-- maintenance lane, the expiry is due work, and a format 3 booking's Sheets row never carries birth
-- details. Earlier migrations and saved records stay unchanged; functions of 001-046 change only by
-- CREATE OR REPLACE, each body copied from its latest migration with only the change named above it,
-- keeping its signature, owner, grants and attributes. v1 and v2 answers are unchanged, except that the
-- rules for `calendar_*` grants (B2b's kept code, B2c's marking and B2d's due row) also apply to version 2's
-- private resource calendars (040), where they only record sooner what the next refresh would find. Lock order (S16):
-- her grant row(s), then public_read_state last; no writer here takes a grant or resource row after it.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- B2a. Her consent finished (body of 001:4730-4749). When a grant was installed for a `calendar_*`
-- resource, the read is refreshed as the last step (a new grant is ready: no error, not revoked). The
-- refresh writes only when the read really changed, so reconnecting a ready calendar changes nothing.
-- It works the same whether booking is on or off.
CREATE OR REPLACE FUNCTION appointment_system.finish_resource_consent(p_authority text, p_parent text, p_csrf text, p_id uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE a appointment_system.google_resource_attempts%ROWTYPE;parent_revision bigint;installed boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO a FROM appointment_system.google_resource_attempts WHERE id=p_id AND authority=p_authority AND parent_digest=p_parent;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','consent_unavailable'); END IF;
 parent_revision:=appointment_system.resource_parent(p_authority,p_parent,p_csrf,a.signin_client,a.resource,true);
 IF a.result='saved' THEN RETURN jsonb_build_object('code','saved','resource',a.resource); END IF;
 IF a.result IS DISTINCT FROM 'pending' OR NOT appointment_system.resource_consent_current(a) THEN RETURN jsonb_build_object('code','consent_changed'); END IF;
 SELECT * INTO a FROM appointment_system.google_resource_attempts WHERE id=p_id FOR UPDATE;
 IF a.result='saved' THEN RETURN jsonb_build_object('code','saved','resource',a.resource); END IF;
 installed:=appointment_system.install_resource_grant(a.resource,a.resource_revision,a.grant_id,a.subject,a.owner_email,
  a.client_id,ARRAY[a.resource],a.scopes,a.encrypted_grant,a.grant_expires_at,'v1');
 UPDATE appointment_system.google_resource_attempts SET result=CASE WHEN installed THEN 'saved' ELSE 'changed' END,
  finished_at=clock_timestamp(),encrypted_grant=NULL WHERE id=p_id;
 IF installed AND a.resource ~ '^calendar_' THEN PERFORM appointment_system.refresh_public_read(); END IF;
 RETURN jsonb_build_object('code',CASE WHEN installed THEN 'saved' ELSE 'consent_changed' END,'resource',a.resource);
END $$;

-- B2b. A token refresh finished (body of 040:220-247). Only `last_error_code` can change her readiness:
-- her readiness before (none or `google_request_failed`) is compared with after; when a `calendar_*`
-- resource moved between ready and not ready, the read is refreshed last. A passing network failure
-- (`google_request_failed`) changes nothing, so the read does not churn (chunk 04 risk 7); on a
-- `calendar_*` grant already marked not ready it also keeps that stronger code, so a retry that only
-- meets a network failure never makes a refused calendar look ready again (session 3.1 review I1). Sheet
-- resources never refresh.
CREATE OR REPLACE FUNCTION appointment_system.finish_google_resource_refresh(p_resource text, p_id uuid, p_revision bigint, p_resource_revision bigint, p_lease uuid, p_encrypted text, p_expires timestamp with time zone, p_scopes jsonb, p_error text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE target appointment_system.google_resources%ROWTYPE;g appointment_system.google_resource_grants%ROWTYPE;was_ready boolean;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['worker','staff','company']);
 IF EXISTS(SELECT 1 FROM appointment_system.caller_logins WHERE login_role=session_user AND purpose='staff')
  AND p_resource NOT IN ('calendar','client_sheet') THEN RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='resource access denied'; END IF;
 SELECT * INTO target FROM appointment_system.google_resources WHERE resource=p_resource AND revision=p_resource_revision AND (grant_id=p_id OR EXISTS(SELECT 1 FROM appointment_system.google_workbook_volumes v WHERE v.grant_id=p_id AND v.role=CASE WHEN p_resource='client_sheet' THEN 'client' WHEN p_resource='agency_sheet' THEN 'agency' ELSE '' END)) FOR SHARE;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT * INTO g FROM appointment_system.google_resource_grants WHERE id=p_id AND revision=p_revision
  AND refresh_revision=p_revision AND refresh_lease=p_lease AND refresh_lease_until>clock_timestamp() AND revoked_at IS NULL FOR UPDATE;
 IF NOT FOUND OR g.owner_email<>target.owner_email OR NOT p_resource=ANY(g.resources) OR NOT g.client_id=ANY(target.retained_clients) THEN RETURN false; END IF;
 was_ready:=g.last_error_code IS NULL OR g.last_error_code='google_request_failed';
 IF p_error IS NOT NULL THEN
  IF p_error NOT IN ('google_reconnect_required','google_request_failed','google_account_mismatch','google_permissions_mismatch','google_token_invalid','google_saved_grant_invalid') THEN RETURN false; END IF;
  UPDATE appointment_system.google_resource_grants SET refresh_lease=NULL,refresh_lease_until=NULL,refresh_revision=NULL,
   last_error_code=CASE WHEN p_resource ~ '^calendar_' AND NOT was_ready AND p_error='google_request_failed' THEN g.last_error_code ELSE p_error END WHERE id=p_id;
  IF p_resource ~ '^calendar_' AND was_ready AND p_error<>'google_request_failed' THEN PERFORM appointment_system.refresh_public_read(); END IF;
  RETURN true;
 END IF;
 IF p_encrypted IS NULL OR length(p_encrypted) NOT BETWEEN 100 AND 32768
  OR NOT coalesce(appointment_system.resource_scopes_valid(g.resources,p_scopes),false)
  OR (SELECT array_agg(CASE WHEN s#>>'{}'='email' THEN 'https://www.googleapis.com/auth/userinfo.email' ELSE s#>>'{}' END ORDER BY CASE WHEN s#>>'{}'='email' THEN 'https://www.googleapis.com/auth/userinfo.email' ELSE s#>>'{}' END) FROM jsonb_array_elements(g.scopes)s)
     IS DISTINCT FROM (SELECT array_agg(s#>>'{}' ORDER BY s#>>'{}') FROM jsonb_array_elements(p_scopes)s)
  OR (p_expires IS NOT NULL AND (NOT isfinite(p_expires) OR p_expires<=clock_timestamp())) THEN RETURN false; END IF;
 UPDATE appointment_system.google_resource_grants SET encrypted_grant=p_encrypted,grant_format='v1',scopes=p_scopes,
  grant_expires_at=p_expires,revision=revision+1,refresh_lease=NULL,refresh_lease_until=NULL,refresh_revision=NULL,last_error_code=NULL WHERE id=p_id;
 IF p_resource ~ '^calendar_' AND NOT was_ready THEN PERFORM appointment_system.refresh_public_read(); END IF;
 RETURN true;
END $$;

-- B2c. An expired connection (PR-1): every current, unrevoked grant of a `calendar_*` resource whose
-- `grant_expires_at` has passed and that is not yet marked becomes `google_reconnect_required`, taken
-- FOR UPDATE SKIP LOCKED in id order. A grant leased by a token refresh in flight (refresh_lease_until
-- ahead) or held by another transaction is skipped and caught next time, so a refresh's own outcome
-- is never overwritten. If any changed, the read is refreshed last. Owner function: no grant; the
-- maintenance wrapper calls it.
CREATE FUNCTION appointment_system.mark_expired_calendar_connections() RETURNS integer
LANGUAGE plpgsql SET search_path TO 'pg_catalog','appointment_system','pg_temp' AS $$
DECLARE marked integer;
BEGIN
 WITH expired AS (
  SELECT g.id FROM appointment_system.google_resource_grants g
  WHERE g.grant_expires_at<=clock_timestamp() AND g.revoked_at IS NULL
   AND g.last_error_code IS DISTINCT FROM 'google_reconnect_required'
   AND coalesce(g.refresh_lease_until<=clock_timestamp(),true)
   AND EXISTS(SELECT 1 FROM appointment_system.google_resources r WHERE r.grant_id=g.id AND r.resource ~ '^calendar_')
  ORDER BY g.id FOR UPDATE OF g SKIP LOCKED
 ) UPDATE appointment_system.google_resource_grants g SET last_error_code='google_reconnect_required'
   FROM expired e WHERE g.id=e.id;
 GET DIAGNOSTICS marked=ROW_COUNT;
 IF marked>0 THEN PERFORM appointment_system.refresh_public_read(); END IF;
 RETURN marked;
END $$;

-- B2d. The maintenance wrapper (body of 001:766-770): the caller check, today's entry first, the marking
-- last, and the entry's answer returned. So public_read_state is never held while the entry deletes
-- old rows (S16: the recompute is each writer's last step).
CREATE OR REPLACE FUNCTION appointment_system.cleanup_temporary_records() RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE result jsonb;
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['worker']); result:=appointment_system.entry_cleanup_temporary_records();
 PERFORM appointment_system.mark_expired_calendar_connections(); RETURN result; END $$;

-- B2e. The expiry is due work (body of 026:198-300, the latest copy, with one more row at the end):
-- lane `maintenance`, resource `temporary`, due = the earliest expiry among current, unrevoked, unmarked
-- grants of `calendar_*` resources (exactly the grants the marking takes), or the end of a refresh
-- lease if later (as every leased row of this view is due when its lease ends), so the worker and its
-- quiet timer run the maintenance lane when her grant expires, even when nothing else is due. Once
-- marked, the row is no longer due. The lane list and the worker contract are unchanged.
CREATE OR REPLACE VIEW appointment_system.recovery_due_work AS
 SELECT
        CASE
            WHEN appointment_system.is_email_job(delivery_jobs.kind, delivery_jobs.recipient_role) THEN 'notification_email'::text
            ELSE 'booking_records'::text
        END AS lane,
        CASE
            WHEN appointment_system.is_email_job(delivery_jobs.kind, delivery_jobs.recipient_role) THEN 'booking'::text
            WHEN ((delivery_jobs.recipient_role = 'calendar'::text) OR (delivery_jobs.kind = 'booking_calendar'::text)) THEN 'calendar'::text
            WHEN (delivery_jobs.kind = 'sheet_booking'::text) THEN delivery_jobs.recipient_role
            ELSE 'calendar'::text
        END AS resource,
    GREATEST(delivery_jobs.next_attempt_at, COALESCE(delivery_jobs.lease_expires_at, delivery_jobs.next_attempt_at)) AS due
   FROM appointment_system.delivery_jobs
  WHERE ((delivery_jobs.state = ANY (ARRAY['pending'::text, 'processing'::text, 'retry_wait'::text, 'delivery_unknown'::text])) AND (appointment_system.is_email_job(delivery_jobs.kind, delivery_jobs.recipient_role) OR (delivery_jobs.kind = ANY (ARRAY['booking_calendar'::text, 'sheet_booking'::text])) OR ((delivery_jobs.kind = 'booking_cancelled'::text) AND (delivery_jobs.recipient_role = 'calendar'::text))))
UNION ALL
 SELECT
        CASE
            WHEN (enquiry_delivery_jobs.kind = 'verification'::text) THEN 'verification_email'::text
            WHEN (enquiry_delivery_jobs.kind = ANY (ARRAY['client_sheet'::text, 'agency_sheet'::text])) THEN 'enquiry_records'::text
            ELSE 'notification_email'::text
        END AS lane,
        CASE
            WHEN (enquiry_delivery_jobs.kind = 'verification'::text) THEN 'enquiry_code'::text
            WHEN (enquiry_delivery_jobs.kind = ANY (ARRAY['client_sheet'::text, 'agency_sheet'::text])) THEN enquiry_delivery_jobs.kind
            ELSE 'enquiry'::text
        END AS resource,
    GREATEST(enquiry_delivery_jobs.next_attempt_at, COALESCE(enquiry_delivery_jobs.lease_expires_at, enquiry_delivery_jobs.next_attempt_at)) AS due
   FROM appointment_system.enquiry_delivery_jobs
  WHERE (enquiry_delivery_jobs.state = ANY (ARRAY['pending'::text, 'processing'::text, 'retry_wait'::text, 'delivery_unknown'::text]))
UNION ALL
 SELECT 'verification_email'::text AS lane,
    'booking_code'::text AS resource,
    GREATEST(booking_verification_mail.next_attempt_at, COALESCE(booking_verification_mail.lease_expires_at, booking_verification_mail.next_attempt_at)) AS due
   FROM appointment_system.booking_verification_mail
  WHERE (booking_verification_mail.state = ANY (ARRAY['pending'::text, 'processing'::text, 'retry_wait'::text, 'delivery_unknown'::text]))
UNION ALL
 SELECT
        CASE
            WHEN (p.provider = 'resend'::text) THEN 'email_events'::text
            ELSE 'payment_events'::text
        END AS lane,
        CASE
            WHEN (p.provider <> 'resend'::text) THEN 'inbox'::text
            WHEN (EXISTS ( SELECT 1
               FROM appointment_system.enquiry_delivery_jobs c
              WHERE ((c.id)::text = (p.payload ->> 'job_id'::text)))) THEN 'enquiry'::text
            WHEN (EXISTS ( SELECT 1
               FROM appointment_system.booking_verification_mail c
              WHERE ((c.id)::text = (p.payload ->> 'job_id'::text)))) THEN 'verification'::text
            ELSE 'booking'::text
        END AS resource,
    GREATEST(p.next_attempt_at, COALESCE(p.lease_expires_at, p.next_attempt_at)) AS due
   FROM appointment_system.provider_inbox p
  WHERE (p.processed_at IS NULL)
UNION ALL
 SELECT 'payment_events'::text AS lane,
    'resource'::text AS resource,
    GREATEST(c.next_check_at, COALESCE(c.financial_lease_until, c.next_check_at)) AS due
   FROM (appointment_system.payment_cases c
     JOIN appointment_system.financial_resource_states f ON (((f.booking_id = c.booking_id) AND (f.resource_id = split_part(c.event_key, ':'::text, 2)))))
  WHERE ((c.resolved_at IS NULL) AND ((NOT f.verified) OR (f.attention_reason IS NOT NULL) OR (f.status = ANY (ARRAY['pending'::text, 'open'::text, 'under_review'::text]))))
UNION ALL
 SELECT 'payment'::text AS lane,
    'order'::text AS resource,
    GREATEST(payment_orders.next_check_at, COALESCE(payment_orders.lease_expires_at, payment_orders.next_check_at),
        CASE
            WHEN (payment_orders.state = 'creating'::text) THEN (payment_orders.attempted_at + '00:00:30'::interval)
            ELSE payment_orders.next_check_at
        END) AS due
   FROM appointment_system.payment_orders
  WHERE ((payment_orders.resolved_at IS NULL) OR (payment_orders.recovery_followup AND (payment_orders.resolution = 'confirmed'::text)))
UNION ALL
 SELECT 'control_publication'::text AS lane,
    'display'::text AS resource,
    (statement_timestamp() + make_interval(secs => (((publication.h ->> 'due'::text))::integer)::double precision)) AS due
   FROM ( SELECT appointment_system.control_publication_schedule() AS h) publication
  WHERE ((publication.h ->> 'due'::text) IS NOT NULL)
UNION ALL
 SELECT 'maintenance'::text AS lane,
    'temporary'::text AS resource,
    (min(google_attempts.expires_at) + '24:00:00'::interval) AS due
   FROM appointment_system.google_attempts
UNION ALL
 SELECT 'maintenance'::text AS lane,
    'temporary'::text AS resource,
    (min(s.expires_at) + '24:00:00'::interval) AS due
   FROM appointment_system.studio_sessions s
  WHERE (NOT (EXISTS ( SELECT 1
           FROM appointment_system.google_attempts a
          WHERE (a.session_digest = s.digest))))
UNION ALL
 SELECT 'maintenance'::text AS lane,
    'temporary'::text AS resource,
    (min(request_limits.expires_at) + '24:00:00'::interval) AS due
   FROM appointment_system.request_limits
UNION ALL
 SELECT 'maintenance'::text AS lane,
    'temporary'::text AS resource,
    min(enquiries.code_expires_at) AS due
   FROM appointment_system.enquiries
  WHERE (enquiries.code_ciphertext IS NOT NULL)
UNION ALL SELECT CASE WHEN record_kind='booking' THEN 'booking_records' ELSE 'enquiry_records' END,role||'_sheet',greatest(due_at,coalesce(lease_until,due_at)) FROM appointment_system.sheet_current_records WHERE NOT attention
UNION ALL SELECT 'maintenance','temporary',min(greatest(g.grant_expires_at,coalesce(g.refresh_lease_until,g.grant_expires_at))) FROM appointment_system.google_resources r
 JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
 WHERE r.resource ~ '^calendar_' AND g.revoked_at IS NULL AND g.last_error_code IS DISTINCT FROM 'google_reconnect_required';

-- B3a. A format 3 booking's Sheets row never carries birth details (Q23, D-104; body of 026:361-392).
-- One more refusal (NULL), after the job check: a layout 3 or 4 row (33 or 36 cells) of a format 3
-- booking whose birth cells (14-16: birth date, time and place) are not all empty strings. Format 3 is
-- recognised from the job's snapshot or the booking's saved policy, as 046 does. v1/v2 rows unchanged.
CREATE OR REPLACE FUNCTION appointment_system.entry_assign_sheet_row(p_role text, p_job uuid, p_values jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE w appointment_system.google_workbooks%ROWTYPE; old jsonb;
BEGIN
 IF p_role IS NULL OR p_role NOT IN ('client','agency') OR p_values IS NULL OR jsonb_typeof(p_values)<>'array'
  OR jsonb_array_length(p_values) NOT IN (12,33,36)
  OR p_values->>1 IS DISTINCT FROM p_job::text THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock(CASE WHEN p_role='client' THEN 4004201 ELSE 4004202 END);
 IF NOT EXISTS(SELECT 1 FROM appointment_system.delivery_jobs j WHERE j.id=p_job AND j.kind='sheet_booking'
  AND j.recipient_role=CASE WHEN p_role='client' THEN 'client_sheet' ELSE 'agency_sheet' END
  AND j.booking_id::text=p_values->>2 AND j.booking_revision::text=p_values->>3) THEN RETURN NULL; END IF;
 IF jsonb_array_length(p_values) IN (33,36)
  AND (p_values->14 IS DISTINCT FROM '""'::jsonb OR p_values->15 IS DISTINCT FROM '""'::jsonb OR p_values->16 IS DISTINCT FROM '""'::jsonb)
  AND EXISTS(SELECT 1 FROM appointment_system.delivery_jobs j JOIN appointment_system.bookings b ON b.id=j.booking_id WHERE j.id=p_job
   AND (j.payload#>'{service_snapshot,settings_version}'='3'::jsonb
    OR EXISTS(SELECT 1 FROM appointment_system.booking_policies p WHERE p.version=b.policy_version AND p.specification->'version'='3'::jsonb)))
 THEN RETURN NULL; END IF;
 old:=appointment_system.mapped_google_row(p_role,p_job,'booking');
 IF old IS NOT NULL THEN
  IF old->'values' IS DISTINCT FROM p_values THEN RETURN NULL; END IF;
  RETURN old;
 END IF;
 SELECT * INTO w FROM appointment_system.google_workbooks WHERE role=p_role AND state='ready' FOR UPDATE;
 IF NOT FOUND OR greatest(w.next_row,w.next_enquiry_row)>=9000 THEN RETURN NULL; END IF;
 IF p_values->>0 IS DISTINCT FROM (SELECT CASE WHEN v.workbook_protocol IN('legacy-sarsa-workbook-v1','legacy-sarsa-workbook-v2')
  THEN '004-sarsa-jyotish-sansthan' ELSE appointment_system.installation_value('project_id') END
  FROM appointment_system.google_workbook_volumes v WHERE v.role=p_role AND v.volume_number=w.volume_number) THEN RETURN NULL;END IF;
 IF (w.layout_version IN (1,2) AND jsonb_array_length(p_values)<>12) OR (w.layout_version=3 AND jsonb_array_length(p_values)<>33) OR (w.layout_version=4 AND jsonb_array_length(p_values)<>36) THEN RETURN NULL; END IF;
 IF w.layout_version=4 AND p_values->>35 IS DISTINCT FROM encode(sha256(convert_to('['||(
  SELECT string_agg(v::text,',' ORDER BY n) FROM jsonb_array_elements(p_values) WITH ORDINALITY x(v,n)
  WHERE n<jsonb_array_length(p_values))||']','UTF8')),'hex') THEN RETURN NULL;END IF;
 INSERT INTO appointment_system.sheet_rows(role,job_id,row_number,values_json,volume_number)
  VALUES(p_role,p_job,w.next_row,p_values,w.volume_number);
 UPDATE appointment_system.google_workbooks SET next_row=next_row+1 WHERE role=p_role;
 RETURN appointment_system.mapped_google_row(p_role,p_job,'booking');
END $$;

-- B3b. The current-record copy of the same row (body of 026:140-167). One more 'invalid', after the
-- shape check: a booking row of a format 3 booking whose birth cells (13-15) are not empty.
CREATE OR REPLACE FUNCTION appointment_system.approve_sheet_projection(p_role text,p_kind text,p_record uuid,p_lease uuid,p_sequence bigint,p_values jsonb,p_digest text,p_observed text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'pg_catalog','appointment_system','pg_temp' AS $$
DECLARE chosen appointment_system.sheet_current_records%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 SELECT * INTO chosen FROM appointment_system.sheet_current_records WHERE role=p_role AND record_kind=p_kind AND record_id=p_record
  AND lease=p_lease AND lease_until>clock_timestamp() AND sequence=p_sequence AND lease_sequence=p_sequence
  AND claim_generation=(SELECT restore_generation FROM appointment_system.control_product_state WHERE singleton)
  AND claim_release=(SELECT release_digest FROM appointment_system.worker_release WHERE singleton) FOR UPDATE;
 IF NOT FOUND THEN RETURN 'changed';END IF;
 IF p_digest IS NULL OR p_digest !~ '^[a-f0-9]{64}$' OR jsonb_typeof(p_values) IS DISTINCT FROM 'array'
  OR jsonb_array_length(p_values)<>(CASE WHEN p_kind='booking' THEN 21 ELSE 14 END)
  OR p_values->>0 IS DISTINCT FROM chosen.snapshot->>'request_id'
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(p_values)v WHERE jsonb_typeof(v)<>'string' OR length(v#>>'{}')>4000)
  OR (p_kind='booking' AND p_values->>20 IS DISTINCT FROM chosen.snapshot->>'revision') THEN RETURN 'invalid';END IF;
 IF p_kind='booking' AND (p_values->>13<>'' OR p_values->>14<>'' OR p_values->>15<>'')
  AND (chosen.snapshot#>'{service_snapshot,settings_version}'='3'::jsonb
   OR EXISTS(SELECT 1 FROM appointment_system.bookings b JOIN appointment_system.booking_policies p ON p.version=b.policy_version
    WHERE b.id=chosen.booking_id AND p.specification->'version'='3'::jsonb)) THEN RETURN 'invalid';END IF;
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
END $$;

REVOKE ALL ON FUNCTION appointment_system.finish_resource_consent(text,text,text,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.finish_google_resource_refresh(text,uuid,bigint,bigint,uuid,text,timestamp with time zone,jsonb,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.mark_expired_calendar_connections() FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.cleanup_temporary_records() FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.entry_assign_sheet_row(text,uuid,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.approve_sheet_projection(text,text,uuid,uuid,bigint,jsonb,text,text) FROM PUBLIC;
RESET ROLE;
