-- Confirmation reads the originating session again, even on another device.
-- Drop obsolete verifications on an address change as well as on erasure.
CREATE FUNCTION forget_address() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='DELETE' OR lower(OLD.email)<>lower(NEW.email) THEN
    DELETE FROM auth.verification WHERE strpos(lower(identifier),lower(OLD.email))>0
      OR strpos(lower(value),lower(OLD.email))>0;
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER forget_address AFTER UPDATE OF email OR DELETE ON "user"
 FOR EACH ROW EXECUTE FUNCTION forget_address();
