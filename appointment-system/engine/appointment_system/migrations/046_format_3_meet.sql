-- Google Meet on her own calendar under format 3 (specification 04, S5, S12, S16; P2, chunk 04
-- part A; decision D-69). Format 3 never records a Meet outcome without her declared calendar: the
-- owner's calendar is never a fallback (factory rule 8.1). Earlier migrations and saved records stay
-- unchanged; functions of 001-045 change only by CREATE OR REPLACE, each keeping its signature, owner,
-- grants and attributes, with v1 and v2 answers unchanged.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- A1a. The private calendar map on format 3 (D2, D3, D15, D17). Body of 041:683-703. An empty map
-- stays valid and version 2 keeps exactly its rule (in person, ids from `resources`). On version 3
-- each key is a provider id of the document being judged, in any status (draft, active or archived,
-- because providers are never removed, S5, a saved map stays valid after every later save), and each
-- value is a lowercase address equal to her `resource_notifications` entry, all values unique, by the
-- same rules as version 2. The meeting kind is not checked. Every caller (configure_installation,
-- configure_resource_calendars and both owner saves) judges against the document it is given or the
-- saved one, so this is the only check of provider membership.
CREATE OR REPLACE FUNCTION appointment_system.resource_calendar_map_valid(p_manifest jsonb,p_business jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path TO pg_catalog,appointment_system,pg_temp AS $$
DECLARE item record; calendars jsonb:=coalesce(p_manifest->'resource_calendars','{}'::jsonb);
BEGIN
 IF jsonb_typeof(calendars) IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_each(calendars))>100 THEN RETURN false;END IF;
 IF calendars='{}'::jsonb THEN RETURN true;END IF;
 IF p_business->'version'='3'::jsonb THEN
  IF jsonb_typeof(p_business->'providers') IS DISTINCT FROM 'array' THEN RETURN false;END IF;
 ELSIF p_business->'version' IS DISTINCT FROM '2'::jsonb OR p_business->>'meeting' IS DISTINCT FROM 'in_person'
  OR jsonb_typeof(p_business->'resources') IS DISTINCT FROM 'array' THEN RETURN false;END IF;
 FOR item IN SELECT * FROM jsonb_each(calendars) LOOP
  IF item.key !~ '^[a-z0-9][a-z0-9-]{0,79}$' OR jsonb_typeof(item.value) IS DISTINCT FROM 'string'
   OR length(item.value#>>'{}') NOT BETWEEN 3 AND 254
   OR item.value#>>'{}' IS DISTINCT FROM lower(item.value#>>'{}')
   OR item.value#>>'{}' !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$'
   OR item.value IS DISTINCT FROM p_manifest#>ARRAY['resource_notifications',item.key]
   OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN p_business->'version'='3'::jsonb THEN p_business->'providers' ELSE p_business->'resources' END) r WHERE r->>'id'=item.key)
  THEN RETURN false;END IF;
 END LOOP;
 RETURN (SELECT count(*)=count(DISTINCT value) FROM jsonb_each(calendars));
END $$;

-- A1b. A format 3 calendar outcome needs her declared calendar (D4). Body of 040:363-419 with one
-- more guard, after the in-person one. It applies to every calendar job of a format 3 booking that is
-- not in person (every such job the engine queues is a Google Meet one), recognising format 3 from the
-- job's snapshot or the booking's saved policy. For `done`, `waiting` and `obsolete` the job's
-- resource must be the booking's own provider (the snapshot's `resource_id`, the service snapshot's
-- and the row's agree) and her calendar must be declared in the map; otherwise false and nothing is
-- written. `attention` and `failed` stay open, so a missing calendar ends in attention. The event id
-- is the same on any calendar, so the database proves the declared map entry, not which calendar
-- Python used; the dispatch tests prove the latter.
CREATE OR REPLACE FUNCTION appointment_system.entry_finish_google_delivery(p_job uuid, p_lease uuid, p_state text, p_provider text, p_meet text, p_error text, p_delay integer) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $_$
DECLARE j appointment_system.delivery_jobs%ROWTYPE; b appointment_system.bookings%ROWTYPE; booking uuid; stale boolean; expected_event text;in_person boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
    IF p_state IS NULL OR p_state NOT IN ('done','waiting','failed','attention','obsolete') OR p_delay IS NULL OR p_delay NOT BETWEEN 15 AND 3600
       OR (p_error IS NOT NULL AND p_error !~ '^[a-z_]{1,80}$') THEN RETURN false; END IF;
    SELECT booking_id INTO booking FROM appointment_system.delivery_jobs WHERE id=p_job;
    SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR SHARE;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=p_job FOR UPDATE;
    IF NOT FOUND OR j.lease_token IS DISTINCT FROM p_lease OR p_lease IS NULL OR j.state<>'processing'
       OR j.lease_expires_at<=clock_timestamp() OR NOT appointment_system.transport_claim_current(to_jsonb(j)) THEN RETURN false; END IF;
    IF j.kind NOT IN ('booking_calendar','sheet_booking') AND NOT(j.kind='booking_cancelled' AND j.recipient_role='calendar') THEN RETURN false; END IF;
    in_person:=j.kind<>'sheet_booking' AND coalesce(j.payload#>>'{service_snapshot,meeting}'='in_person',false);
    IF in_person AND (p_meet IS NOT NULL OR p_state='waiting'
      OR j.payload->>'resource_id' IS DISTINCT FROM j.payload#>>'{service_snapshot,resource_id}'
      OR appointment_system.google_resource_owner('calendar_'||(j.payload->>'resource_id')) IS NULL) THEN RETURN false;END IF;
    IF j.kind<>'sheet_booking' AND NOT in_person AND p_state IN ('done','waiting','obsolete')
      AND (j.payload#>'{service_snapshot,settings_version}'='3'::jsonb
       OR EXISTS(SELECT 1 FROM appointment_system.booking_policies WHERE version=b.policy_version AND specification->'version'='3'::jsonb))
      AND (j.payload->>'resource_id' IS DISTINCT FROM j.payload#>>'{service_snapshot,resource_id}'
       OR j.payload->>'resource_id' IS DISTINCT FROM b.resource_id
       OR appointment_system.google_resource_owner('calendar_'||(j.payload->>'resource_id')) IS NULL) THEN RETURN false;END IF;
    stale:=b.state<>'confirmed' OR b.revision<>j.booking_revision;
    IF p_state='obsolete' THEN
      IF j.kind<>'booking_calendar' OR NOT stale THEN RETURN false; END IF;
      IF NOT in_person THEN UPDATE appointment_system.meeting_events SET state='cancelled',meet_url=NULL WHERE booking_id=b.id AND booking_revision=j.booking_revision;END IF;
    ELSIF j.kind='booking_calendar' AND p_state IN ('done','waiting') THEN
      expected_event:=appointment_system.calendar_event_identity(b.id,j.booking_revision,b.calendar_protocol);
      IF p_provider IS DISTINCT FROM expected_event THEN RETURN false; END IF;
      IF NOT in_person THEN
      INSERT INTO appointment_system.meeting_events(booking_id,booking_revision,event_id,state,meet_url)
        VALUES(b.id,j.booking_revision,p_provider,CASE WHEN p_state='done' THEN 'ready' ELSE 'waiting' END,p_meet)
        ON CONFLICT(booking_id,booking_revision) DO UPDATE SET state=excluded.state,meet_url=excluded.meet_url;
      END IF;
      IF stale THEN
        INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
          VALUES(gen_random_uuid(),b.id,'booking_cancelled','calendar',j.booking_revision,j.payload)
          ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO UPDATE
          SET state='pending',next_attempt_at=clock_timestamp(),lease_token=NULL,lease_expires_at=NULL;
      ELSIF p_state='done' AND NOT in_person THEN
        INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,event_key,payload) SELECT gen_random_uuid(),b.id,'sheet_booking',destination,j.booking_revision,'meeting-ready',appointment_system.booking_snapshot(b.id) FROM unnest(ARRAY['client_sheet','agency_sheet'])destination ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
        IF b.email IS NOT NULL THEN
         INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision)
          VALUES(gen_random_uuid(),b.id,'booking_details','customer',j.booking_revision)
          ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
        END IF;
      END IF;
    ELSIF j.kind='booking_cancelled' AND p_state='done' AND NOT in_person THEN
      UPDATE appointment_system.meeting_events SET state='cancelled',meet_url=NULL
        WHERE booking_id=b.id AND booking_revision=j.booking_revision;
    END IF;
    UPDATE appointment_system.delivery_jobs SET state=CASE WHEN p_state='obsolete' THEN 'suppressed' WHEN stale AND j.kind='booking_calendar' AND p_state IN ('done','waiting') THEN 'suppressed'
      WHEN p_state='done' THEN 'completed' WHEN p_state='attention' THEN 'needs_review' WHEN p_state='waiting' THEN 'retry_wait' ELSE 'retry_wait' END,
      provider_id=coalesce(p_provider,provider_id),last_error_code=p_error,
      next_attempt_at=clock_timestamp()+make_interval(secs=>p_delay),lease_token=NULL,lease_expires_at=NULL WHERE id=p_job;
    RETURN true;
END
$_$;

-- A1c. The owner's Google status names her from the saved document (D16). Body of 001:5497-5510.
-- When the saved document (current_business()) is version 3, each `calendar_<id>` item also carries
-- `provider_id` and her `names` from that document (JSON null when she is not in it). Every other
-- item, and every item under a version 1 or 2 document, is unchanged; staff still see only
-- `calendar` and `client_sheet`.
CREATE OR REPLACE FUNCTION appointment_system.resource_connection_status(p_authority text, p_parent text, p_signin_client text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 PERFORM appointment_system.resource_parent(p_authority,p_parent,NULL,p_signin_client,'client_sheet',false);
 RETURN (SELECT coalesce(jsonb_agg(jsonb_build_object('resource',r.resource,'connected',g.id IS NOT NULL AND g.revoked_at IS NULL,
  'reconnect_required',coalesce(g.last_error_code='google_reconnect_required' OR g.revoked_at IS NOT NULL OR g.grant_expires_at<=clock_timestamp(),false),
  'spreadsheet_id',CASE WHEN w.subject=g.subject AND w.client_id=g.client_id AND w.state='ready' THEN w.spreadsheet_id ELSE NULL END)
  ||CASE WHEN r.resource ~ '^calendar_' AND appointment_system.current_business()->'version'='3'::jsonb THEN jsonb_build_object('provider_id',substr(r.resource,10),
   'names',(SELECT p->'names' FROM jsonb_array_elements(appointment_system.current_business()->'providers') p WHERE p->>'id'=substr(r.resource,10))) ELSE '{}'::jsonb END
  ORDER BY r.resource),'[]'::jsonb) FROM appointment_system.google_resources r
  LEFT JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
  LEFT JOIN appointment_system.google_workbooks w ON w.role=CASE WHEN r.resource='agency_sheet' THEN 'agency' WHEN r.resource='client_sheet' THEN 'client' ELSE '' END
  WHERE p_authority='company' OR r.resource IN ('calendar','client_sheet'));
END $$;

REVOKE ALL ON FUNCTION appointment_system.resource_calendar_map_valid(jsonb,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.entry_finish_google_delivery(uuid,uuid,text,text,text,text,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.resource_connection_status(text,text,text) FROM PUBLIC;
RESET ROLE;
