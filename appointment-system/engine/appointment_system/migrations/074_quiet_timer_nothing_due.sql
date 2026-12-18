-- Chunk 03, lane T1 (build map 10 section 15 request T1-1, the main agent's ruling MR-23): the quiet timer never wakes
-- the database when nothing is due.
--
-- entry_control_publication_schedule (001, never re-made since; control_publication_schedule is its caller-checking
-- wrapper and is unchanged) answers `due`, the seconds until the next control publication is due, capped at 900. With no
-- pending publication and no published one whose command is still published, the minimum it takes is NULL; PostgreSQL's
-- least() ignores NULL arguments, so least(900,NULL) is 900 and `due` was never NULL. recovery_due_work's
-- control_publication arm (`WHERE ... 'due' IS NOT NULL`, last made in 065) therefore always listed one due 15 minutes
-- ahead, every worker plan carried it, and the quiet timer ran at every tick with nothing to publish (the factory's
-- background timers on Neon's free plan). Now `due` is NULL when nothing is pending or published, so the arm drops it.
--
-- Re-made from its running definition (pg_get_functiondef on a database migrated to 071). Changed: only `due`, through
-- a scalar subquery that answers no row (NULL) when the minimum is NULL. Unchanged: the rows it reads, the cap, the
-- rounding, `attention`, the language, SECURITY DEFINER, the search path, the owner and the grants (CREATE OR REPLACE
-- keeps them; the function has no grant to any login). No table, view, lock order or caller changes.
SET LOCAL ROLE appointment_system_owner;

CREATE OR REPLACE FUNCTION appointment_system.entry_control_publication_schedule()
 RETURNS jsonb
 LANGUAGE sql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT jsonb_build_object('due',
  (SELECT greatest(0,least(900,ceil(extract(epoch FROM w.next_at-statement_timestamp()))))::integer
   FROM (SELECT min(greatest(p.next_attempt_at,coalesce(p.lease_until,p.next_attempt_at))) AS next_at
    FROM appointment_system.control_publications p JOIN appointment_system.control_command_progress c USING(operation_id)
    WHERE p.state='pending' OR p.state='published' AND c.state='published') w
   WHERE w.next_at IS NOT NULL),
  'attention',EXISTS(SELECT 1 FROM appointment_system.control_publications p
   JOIN appointment_system.control_command_progress c USING(operation_id)
   WHERE p.state='attention' OR p.state IN ('pending','published') AND c.state<>'effective'
    AND p.last_error IS NOT NULL AND p.next_attempt_at<statement_timestamp()-interval '5 minutes'))
$function$;

RESET ROLE;
