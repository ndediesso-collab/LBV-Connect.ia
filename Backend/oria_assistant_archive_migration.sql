-- ORIA Assistant: reversible archive (soft delete).
-- Additive and idempotent. No existing row is deleted or rewritten.
BEGIN;

ALTER TABLE public.oria_assistants
    ADD COLUMN IF NOT EXISTS archived_at timestamptz NULL;

CREATE INDEX IF NOT EXISTS oria_assistants_owner_active_created_idx
    ON public.oria_assistants (owner_user_id, created_at DESC)
    WHERE archived_at IS NULL;

CREATE INDEX IF NOT EXISTS oria_assistants_owner_archived_created_idx
    ON public.oria_assistants (owner_user_id, created_at DESC)
    WHERE archived_at IS NOT NULL;

COMMENT ON COLUMN public.oria_assistants.archived_at IS
    'Soft archive timestamp. NULL means active; non-NULL assistants remain stored and can be restored.';

COMMIT;
