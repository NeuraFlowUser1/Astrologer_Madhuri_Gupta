-- Chunk 04 item D3 (plan `chunk-04-every-websites-needs.md` section 12 D3): changing a website's address after
-- installation, through one checked, maintenance-only database function (RD-64's pattern; RD-65, least access).
--
-- operator_change_address(p_old, p_origin, p_aliases) replaces the stored installation with the copy `p_old` whose
-- `origin` and `aliases` alone are the new ones, in one transaction:
--   1. the caller is the maintenance login (require_registered_caller, which takes 83124/5 shared first);
--   2. the new copy passes the first installation's own checks (configure_installation_checks, 066 5a, against the
--      saved settings document), and the new address and every alias pass address_origin_valid (below), the database's
--      twin of the installer's rule (`settings.origin`, Python): `https://` and a lower-case host, a port only outside
--      production, `http://` only for localhost outside production; at most 20 aliases, each different and none the
--      address itself (`Installation.parse`);
--   3. under 83124/4 (the lock order of control_command_body: 83124/5 shared, then 83124/4), the stored copy must
--      exist, belong to the same installation and environment as `p_old`, and be exactly `p_old` (a stale copy is
--      refused). The same change again (the stored copy is already the new one) answers `changed: false` and changes
--      nothing;
--   4. the stored installation becomes the new copy and the product state's own `origin` (control_product_state, which
--      control_snapshot() signs into the worker's published state) follows it;
--   5. because the published state names the address, the switch's current request is published again through
--      control_command_body (061, called by name, as operator_booking_switch does), so the worker can sign the state
--      with the new address once its own `BOOKING_PUBLIC_ORIGIN` follows; admission follows that publication, as for
--      any switch (booking that was off stays off). Nothing requires booking to be off first (RD-75);
--   6. last, the public read is refreshed (S16, refresh_public_read, 042).
-- The Python twin is `appointment_system.address_change.address_change` (shared vectors
-- `tests/fixtures/change-of-address/cases.json`); the operator's command is `tools/setup.py change-address`; the
-- runbook `docs/change-of-address.md` lists everything else that follows the address.
--
-- Only new functions: nothing here re-makes a function, adds a table, a timer, a schedule or a due row, and nothing
-- names who changed something (RD-49). Grants: both functions closed to PUBLIC; the maintenance login calls
-- operator_change_address; address_origin_valid is an owner-only helper.
SET LOCAL ROLE appointment_system_owner;

-- 1. The installer's address rule (`settings.origin`, Python), for the new address and each alias. Python's parser
-- also lets through an empty port (`https://host:`) or an empty query or fragment mark; this rule refuses them.
CREATE FUNCTION appointment_system.address_origin_valid(p_value text, p_environment text) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT coalesce(length(p_value) BETWEEN 8 AND 512
  AND p_value ~ '^https?://[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]+)?$'
  AND coalesce(substring(p_value FROM ':([0-9]+)$')::numeric<=65535,true)
  AND CASE WHEN p_environment='production'
   THEN p_value ~ '^https://[^:]+$' AND p_value<>'https://localhost'
   ELSE p_value LIKE 'https://%' OR p_value ~ '^http://(localhost|127\.0\.0\.1)(:[0-9]+)?$' END,false)
$function$;

-- 2. The change itself (maintenance login only).
CREATE FUNCTION appointment_system.operator_change_address(p_old jsonb, p_origin text, p_aliases jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
DECLARE next jsonb; saved appointment_system.installation%ROWTYPE; product appointment_system.control_product_state%ROWTYPE;
 operation uuid:=gen_random_uuid(); reason text:='Website address changed';
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 -- The new copy: `p_old` with only the address and the aliases changed.
 IF jsonb_typeof(p_old) IS DISTINCT FROM 'object' OR jsonb_typeof(p_aliases) IS DISTINCT FROM 'array' THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid installation settings'; END IF;
 next:=p_old||jsonb_build_object('origin',p_origin,'aliases',p_aliases);
 -- The first installation's checks (066 5a), then the installer's address rule for the address and each alias.
 PERFORM appointment_system.configure_installation_checks(next,appointment_system.current_business(),true);
 IF NOT appointment_system.address_origin_valid(p_origin,next->>'environment')
  OR jsonb_array_length(p_aliases)>20
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(p_aliases) alias WHERE jsonb_typeof(alias) IS DISTINCT FROM 'string'
   OR NOT appointment_system.address_origin_valid(alias#>>'{}',next->>'environment') OR alias#>>'{}'=p_origin)
  OR (SELECT count(DISTINCT alias) FROM jsonb_array_elements(p_aliases) alias)<>jsonb_array_length(p_aliases) THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid installation settings'; END IF;
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO saved FROM appointment_system.installation WHERE singleton FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='installation is missing'; END IF;
 -- Same installation and environment: a copy of another installation is never this one's.
 IF saved.installation_id::text IS DISTINCT FROM p_old->>'installation_id' OR saved.environment IS DISTINCT FROM p_old->>'environment' THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='installation identity cannot be replaced'; END IF;
 IF saved.specification=next THEN
  RETURN jsonb_build_object('installation_id',saved.installation_id,'changed',false,'origin',p_origin); END IF;
 IF saved.specification IS DISTINCT FROM p_old THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='installation changed'; END IF;
 SELECT * INTO product FROM appointment_system.control_product_state WHERE singleton FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='control state changed'; END IF;
 UPDATE appointment_system.installation SET specification=next WHERE singleton;
 UPDATE appointment_system.control_product_state SET origin=p_origin WHERE singleton;
 -- The worker's published state names the address (control_snapshot): publish the current request again, under the
 -- switch's current generation and revision, with the body digest operator_booking_switch makes (061 4d).
 PERFORM appointment_system.control_command_body('operator',NULL,NULL,operation,product.restore_generation,
  product.revision,product.requested_enabled,reason,encode(sha256(convert_to(jsonb_build_object('operation_id',operation::text,
  'generation',product.restore_generation::text,'revision',product.revision::text,'enabled',product.requested_enabled,
  'reason',reason)::text,'UTF8')),'hex'));
 -- S16, last (042).
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('installation_id',saved.installation_id,'changed',true,'origin',p_origin,
  'publication',operation,'booking_requested',product.requested_enabled);
END $function$;

-- 3. Grants (RD-65): closed to PUBLIC; the maintenance login calls the change; the rule is an owner-only helper.
REVOKE ALL ON FUNCTION appointment_system.address_origin_valid(text,text),
 appointment_system.operator_change_address(jsonb,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.operator_change_address(jsonb,text,jsonb) TO appointment_system_maintenance_access;
RESET ROLE;
