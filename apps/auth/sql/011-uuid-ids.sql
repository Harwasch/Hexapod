-- The managed service may key people by uuid. New people need an id it accepts,
-- or they could not go back. The library leaves uuids to the database.
DO $$ DECLARE t regclass;
BEGIN
 FOR t IN SELECT attrelid::regclass FROM pg_attribute JOIN pg_class c ON c.oid=attrelid
   WHERE c.relnamespace='auth'::regnamespace AND c.relkind='r' AND attname='id' AND atttypid='text'::regtype
 LOOP EXECUTE format('ALTER TABLE %s ALTER COLUMN id SET DEFAULT gen_random_uuid()::text',t); END LOOP;
END $$;
