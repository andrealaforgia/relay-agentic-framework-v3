-- A turn recorded with no deadline of its own is given one as it is recorded: thirty-one
-- minutes from when it started, as the turns the build before left open were given. A
-- session of that build may still be at its prompt when the installation is upgraded
-- under it, and its next turn is recorded as that build recorded one. Without this it
-- would be a turn nobody ever gives up on.
CREATE FUNCTION conversation_turns_have_a_deadline() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.gives_up_at IS NULL AND NEW.state = 'intended' THEN
        NEW.gives_up_at := NEW.started_at + interval '31 minutes';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER conversation_turns_have_a_deadline
    BEFORE INSERT ON conversation_turns
    FOR EACH ROW EXECUTE FUNCTION conversation_turns_have_a_deadline();
