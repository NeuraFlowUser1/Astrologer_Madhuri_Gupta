-- Session 07, lane F (plan `chunk-07-check-and-seal.md` sections 6.5 and 7; the outsider's finding L-3; decision
-- RD-143): one re-made function, from its running definition (pg_get_functiondef on a database migrated 001-083), with
-- only the change named above it.
--
--   address_origin_valid (the database's twin of the installer's address rule, `settings.origin`): in production the
--   address must be a dotted name whose last label is not a number as browsers read one (all digits, which covers
--   octal, or `0x` and hex digits), so an IP address or a single label is refused (security review 04 N6).
--
-- Nothing else changes: no table, column, timer, schedule or grant (CREATE OR REPLACE keeps the function's grants; it
-- stays closed to PUBLIC), and nothing names who changed something (RD-49).
SET LOCAL ROLE appointment_system_owner;

-- Re-made from its running definition (082_change_of_address.sql, section 1). Change, marked "084": in production,
-- a dotted name whose last label is not numeric.
CREATE OR REPLACE FUNCTION appointment_system.address_origin_valid(p_value text, p_environment text)
 RETURNS boolean
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT coalesce(length(p_value) BETWEEN 8 AND 512
  AND p_value ~ '^https?://[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]+)?$'
  AND coalesce(substring(p_value FROM ':([0-9]+)$')::numeric<=65535,true)
  AND CASE WHEN p_environment='production'
   THEN p_value ~ '^https://[^:]+$' AND p_value<>'https://localhost'
    -- 084: a dotted name, its last label not a number as browsers read one (digits, or 0x and hex digits).
    AND p_value ~ '[.][^.]+$' AND substring(p_value FROM '[.]([^.]+)$') !~ '^([0-9]+|0x[0-9a-f]*)$'
   ELSE p_value LIKE 'https://%' OR p_value ~ '^http://(localhost|127\.0\.0\.1)(:[0-9]+)?$' END,false)
$function$;

REVOKE ALL ON FUNCTION appointment_system.address_origin_valid(text,text) FROM PUBLIC;
