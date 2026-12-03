-- ORIA Collaboratif P9 — suppression des groupes/messages et galerie média.
-- Appliquer dans Supabase SQL Editor avant d'activer les nouveaux boutons.
-- Suppressions logiques : conserve l'audit et évite toute suppression Storage non atomique.
BEGIN;

-- Les fonctions SQL existantes contiennent leur propre plafond de sièges.
-- On synchronise TOUS les RPC Collaboratif, y compris les invitations SMS/e-mail,
-- les liens d'invitation, la création d'espace et le contexte/directory.
-- Le plafond représente le nombre total de profils, propriétaire compris :
-- Pro = 4 (propriétaire + 3 invités), Business = 6 (valeur existante).
DO $oria_collab_pack_seats$
DECLARE
  v_function record;
  v_definition text;
  v_updated text;
  v_changed integer := 0;
BEGIN
  FOR v_function IN
    SELECT p.oid
    FROM pg_catalog.pg_proc p
    JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public'
      AND p.prokind = 'f'
      AND p.proname LIKE 'oria_collab%'
      AND pg_catalog.pg_get_functiondef(p.oid)
          LIKE '%WHEN ''pro_pack'' THEN 3%'
  LOOP
    v_definition := pg_catalog.pg_get_functiondef(v_function.oid);
    v_updated := replace(
      v_definition,
      'WHEN ''pro_pack'' THEN 3',
      'WHEN ''pro_pack'' THEN 4'
    );
    IF v_updated <> v_definition THEN
      EXECUTE v_updated;
      v_changed := v_changed + 1;
    END IF;
  END LOOP;

  IF EXISTS (
    SELECT 1
    FROM pg_catalog.pg_proc p
    JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public'
      AND p.prokind = 'f'
      AND p.proname LIKE 'oria_collab%'
      AND pg_catalog.pg_get_functiondef(p.oid)
          LIKE '%WHEN ''pro_pack'' THEN 3%'
  ) THEN
    RAISE EXCEPTION 'oria_collab_pack_seat_limit_sync_incomplete';
  END IF;

  RAISE NOTICE 'ORIA Collaboratif pack seat functions updated: %', v_changed;
END;
$oria_collab_pack_seats$;

-- Ne pas laisser les salons supprimés occuper les 50 entrées de la liste workspace.
DO $oria_collab_group_list$
DECLARE
  v_oid oid;
  v_definition text;
  v_updated text;
BEGIN
  SELECT p.oid INTO v_oid
  FROM pg_catalog.pg_proc p
  JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
  WHERE n.nspname = 'public'
    AND p.proname = 'oria_collab_workspace_groups_v3'
    AND p.prokind = 'f'
  LIMIT 1;

  IF v_oid IS NULL THEN
    RAISE EXCEPTION 'oria_collab_workspace_groups_v3_not_found';
  END IF;

  v_definition := pg_catalog.pg_get_functiondef(v_oid);
  v_updated := replace(
    v_definition,
    'WHERE g.workspace_id=p_workspace_id AND (',
    'WHERE g.workspace_id=p_workspace_id AND g.deleted_at IS NULL AND ('
  );
  IF v_updated <> v_definition THEN
    EXECUTE v_updated;
  ELSIF v_definition NOT LIKE '%g.deleted_at IS NULL%' THEN
    RAISE EXCEPTION 'oria_collab_group_list_soft_delete_filter_failed';
  END IF;
END;
$oria_collab_group_list$;

ALTER TABLE public.oria_collab_groups
  ADD COLUMN IF NOT EXISTS deleted_at timestamptz,
  ADD COLUMN IF NOT EXISTS deleted_by_user_id uuid;

ALTER TABLE public.oria_collab_group_messages
  ADD COLUMN IF NOT EXISTS deleted_at timestamptz,
  ADD COLUMN IF NOT EXISTS deleted_by_user_id uuid;

ALTER TABLE public.oria_collab_chat_files
  ADD COLUMN IF NOT EXISTS deleted_at timestamptz;

CREATE INDEX IF NOT EXISTS oria_collab_groups_active_workspace_idx
  ON public.oria_collab_groups(workspace_id, updated_at DESC)
  WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS oria_collab_group_messages_active_idx
  ON public.oria_collab_group_messages(group_id, created_at DESC)
  WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS oria_collab_chat_files_active_group_idx
  ON public.oria_collab_chat_files(workspace_id, group_message_id)
  WHERE deleted_at IS NULL;

-- Suppression logique d'un salon, réservée au propriétaire de l'espace.
CREATE OR REPLACE FUNCTION public.oria_collab_chat_group_delete_v1(
  p_actor_user_id uuid,
  p_workspace_id uuid,
  p_group_id uuid
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
AS $function$
DECLARE
  v_auth jsonb;
  v_owner uuid;
  v_group public.oria_collab_groups%ROWTYPE;
  v_now timestamptz := now();
BEGIN
  IF p_actor_user_id IS NULL OR p_workspace_id IS NULL OR p_group_id IS NULL
  THEN RAISE EXCEPTION 'collab_group_delete_invalid_input'; END IF;

  v_auth := public.oria_collab_scope_write_auth_v5(
    p_actor_user_id, p_workspace_id, false
  );
  IF v_auth->>'success' IS DISTINCT FROM 'true'
     OR v_auth->>'member_user_id' IS DISTINCT FROM p_actor_user_id::text
     OR v_auth->>'workspace_id' IS DISTINCT FROM p_workspace_id::text
  THEN RAISE EXCEPTION 'collab_group_delete_forbidden'; END IF;

  SELECT owner_user_id INTO v_owner
  FROM public.oria_collab_workspaces
  WHERE id = p_workspace_id
  FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'collab_group_delete_not_found'; END IF;
  IF v_owner IS DISTINCT FROM p_actor_user_id
  THEN RAISE EXCEPTION 'collab_group_delete_forbidden'; END IF;

  SELECT * INTO v_group
  FROM public.oria_collab_groups
  WHERE id = p_group_id AND workspace_id = p_workspace_id
  FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'collab_group_delete_not_found'; END IF;

  IF v_group.deleted_at IS NOT NULL THEN
    RETURN jsonb_build_object(
      'success', true, 'workspace_id', p_workspace_id,
      'group_id', p_group_id, 'already_deleted', true
    );
  END IF;

  -- Ne pas supprimer un salon pendant une génération IA en cours ou à rapprocher.
  -- Les générations terminales conservent leur historique de facturation.
  IF EXISTS (
    SELECT 1 FROM public.oria_collab_group_ai_jobs
    WHERE group_id = p_group_id
      AND state NOT IN ('settled', 'released', 'failed')
  ) THEN
    RAISE EXCEPTION 'collab_group_delete_ai_pending';
  END IF;

  UPDATE public.oria_collab_groups
  SET archived = true, deleted_at = v_now, deleted_by_user_id = p_actor_user_id,
      updated_at = v_now
  WHERE id = p_group_id AND workspace_id = p_workspace_id;

  UPDATE public.oria_collab_group_messages
  SET deleted_at = v_now, deleted_by_user_id = p_actor_user_id
  WHERE group_id = p_group_id AND deleted_at IS NULL;

  UPDATE public.oria_collab_chat_files
  SET deleted_at = v_now
  WHERE workspace_id = p_workspace_id AND group_message_id IN (
    SELECT id FROM public.oria_collab_group_messages WHERE group_id = p_group_id
  ) AND deleted_at IS NULL;

  RETURN jsonb_build_object(
    'success', true, 'workspace_id', p_workspace_id,
    'group_id', p_group_id, 'deleted_at', v_now
  );
END;
$function$;

-- Suppression logique de 1 à 50 messages humains dans une seule transaction.
-- Un membre supprime ses propres messages ; le propriétaire peut modérer tout le salon.
-- Les messages @ORIA et les réponses facturées restent immuables.
CREATE OR REPLACE FUNCTION public.oria_collab_chat_group_messages_delete_v1(
  p_actor_user_id uuid,
  p_workspace_id uuid,
  p_group_id uuid,
  p_message_ids uuid[]
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
AS $function$
DECLARE
  v_auth jsonb;
  v_read jsonb;
  v_owner uuid;
  v_role text;
  v_message_id uuid;
  v_message public.oria_collab_group_messages%ROWTYPE;
  v_count integer := 0;
  v_unique_count integer;
  v_now timestamptz := now();
BEGIN
  IF p_actor_user_id IS NULL OR p_workspace_id IS NULL OR p_group_id IS NULL
     OR p_message_ids IS NULL OR cardinality(p_message_ids) NOT BETWEEN 1 AND 50
  THEN RAISE EXCEPTION 'collab_message_delete_invalid_input'; END IF;

  SELECT count(DISTINCT x) INTO v_unique_count
  FROM unnest(p_message_ids) AS x;
  IF v_unique_count <> cardinality(p_message_ids)
  THEN RAISE EXCEPTION 'collab_message_delete_invalid_input'; END IF;

  v_auth := public.oria_collab_scope_write_auth_v5(
    p_actor_user_id, p_workspace_id, false
  );
  IF v_auth->>'success' IS DISTINCT FROM 'true'
     OR v_auth->>'member_user_id' IS DISTINCT FROM p_actor_user_id::text
     OR v_auth->>'workspace_id' IS DISTINCT FROM p_workspace_id::text
  THEN RAISE EXCEPTION 'collab_message_delete_forbidden'; END IF;

  v_read := public.oria_collab_workspace_group_messages_v3(
    p_actor_user_id, p_workspace_id, p_group_id, NULL::uuid, 1
  );
  IF v_read->>'success' IS DISTINCT FROM 'true'
     OR v_read->>'group_id' IS DISTINCT FROM p_group_id::text
     OR v_read->>'workspace_id' IS DISTINCT FROM p_workspace_id::text
  THEN RAISE EXCEPTION 'collab_message_delete_forbidden'; END IF;

  SELECT owner_user_id INTO v_owner
  FROM public.oria_collab_workspaces WHERE id = p_workspace_id;
  SELECT role INTO v_role
  FROM public.oria_collab_members
  WHERE workspace_id = p_workspace_id AND user_id = p_actor_user_id
    AND status = 'active';
  IF v_owner IS NULL OR v_role IS NULL
  THEN RAISE EXCEPTION 'collab_message_delete_forbidden'; END IF;

  FOREACH v_message_id IN ARRAY p_message_ids
  LOOP
    SELECT * INTO v_message
    FROM public.oria_collab_group_messages
    WHERE id = v_message_id AND group_id = p_group_id
    FOR UPDATE;

    IF NOT FOUND THEN RAISE EXCEPTION 'collab_message_delete_not_found'; END IF;
    IF v_message.deleted_at IS NOT NULL THEN CONTINUE; END IF;
    IF v_message.sender_kind = 'oria' OR v_message.ai_request_id IS NOT NULL
       OR v_message.content ~* '(^|[^[:alnum:]_])@oria([^[:alnum:]_]|$)'
    THEN RAISE EXCEPTION 'collab_message_delete_ai_forbidden'; END IF;
    IF v_message.sender_user_id IS DISTINCT FROM p_actor_user_id
       AND NOT (v_owner = p_actor_user_id AND v_role = 'owner')
    THEN RAISE EXCEPTION 'collab_message_delete_forbidden'; END IF;

    UPDATE public.oria_collab_group_messages
    SET content = 'Ce message a été supprimé.',
        deleted_at = v_now, deleted_by_user_id = p_actor_user_id
    WHERE id = v_message_id AND group_id = p_group_id;

    UPDATE public.oria_collab_chat_files
    SET deleted_at = v_now
    WHERE workspace_id = p_workspace_id AND group_message_id = v_message_id
      AND deleted_at IS NULL;

    v_count := v_count + 1;
  END LOOP;

  RETURN jsonb_build_object(
    'success', true, 'workspace_id', p_workspace_id,
    'group_id', p_group_id, 'deleted_count', v_count,
    'message_ids', to_jsonb(p_message_ids)
  );
END;
$function$;

REVOKE ALL ON FUNCTION public.oria_collab_chat_group_delete_v1(uuid,uuid,uuid)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.oria_collab_chat_group_delete_v1(uuid,uuid,uuid)
  TO service_role;

REVOKE ALL ON FUNCTION public.oria_collab_chat_group_messages_delete_v1(uuid,uuid,uuid,uuid[])
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.oria_collab_chat_group_messages_delete_v1(uuid,uuid,uuid,uuid[])
  TO service_role;

-- Permet les courtes vidéos partageables dans les groupes.
UPDATE storage.buckets
SET allowed_mime_types = (
  SELECT array_agg(DISTINCT x) FROM unnest(
    coalesce(allowed_mime_types, ARRAY[]::text[]) ||
    ARRAY['video/mp4','video/quicktime']::text[]
  ) AS x
)
WHERE id = 'oria-collab-private';

COMMIT;

-- Smoke checks : aucun mouvement de crédits, réservations ou paiement.
SELECT
  to_regprocedure('public.oria_collab_chat_group_delete_v1(uuid,uuid,uuid)') IS NOT NULL
    AS suppression_groupe_installee,
  to_regprocedure('public.oria_collab_chat_group_messages_delete_v1(uuid,uuid,uuid,uuid[])') IS NOT NULL
    AS suppression_messages_installee;
