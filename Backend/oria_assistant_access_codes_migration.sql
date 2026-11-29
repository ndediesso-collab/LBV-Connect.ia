-- ORIA Assistant — codes uniques de réservation et contrôle d'entrée.
-- À exécuter une seule fois dans Supabase SQL Editor.

ALTER TABLE public.oria_assistant_requests
    ADD COLUMN IF NOT EXISTS access_code text,
    ADD COLUMN IF NOT EXISTS access_validated_at timestamptz;

-- Un code ne peut appartenir qu'à une seule demande, sans distinction de casse.
CREATE UNIQUE INDEX IF NOT EXISTS oria_assistant_requests_access_code_uidx
    ON public.oria_assistant_requests (lower(btrim(access_code)))
    WHERE access_code IS NOT NULL AND btrim(access_code) <> '';

COMMENT ON COLUMN public.oria_assistant_requests.access_code IS
    'Code d’accès unique attribué manuellement à la réservation par le propriétaire de l’assistant.';
COMMENT ON COLUMN public.oria_assistant_requests.access_validated_at IS
    'Date de validation de l’entrée. Non nul signifie que le code a déjà été utilisé.';
