-- ORIA Collaboratif P17 : suppression des messages/groupes et galerie sécurisée.
-- À appliquer dans Supabase SQL Editor AVANT d'activer les nouveaux boutons du chat.
-- Aucun crédit, job IA ou historique financier n'est modifié.
-- Les fonctions SECURITY DEFINER conservent leurs privilèges existants via CREATE OR REPLACE.

BEGIN;

-- Les messages supprimés restent des tombstones dans le fil, mais n'exposent plus leur ancien contenu.
CREATE OR REPLACE FUNCTION public.oria_collab_workspace_group_messages_v3(
  p_actor_user_id uuid,
  p_workspace_id uuid,
  p_group_id uuid,
  p_before_message_id uuid DEFAULT NULL::uuid,
  p_limit integer DEFAULT 50
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $function$
DECLARE
  v_ctx jsonb;
  v_g public.oria_collab_groups%ROWTYPE;
  v_cursor timestamptz;
  v_rows jsonb;
BEGIN
  IF p_group_id IS NULL OR p_limit NOT BETWEEN 1 AND 100 OR p_limit IS NULL THEN
    RAISE EXCEPTION 'collab_scope_invalid';
  END IF;

  v_ctx := public.oria_collab_workspace_context_v3(p_actor_user_id, p_workspace_id);
  SELECT * INTO v_g
  FROM public.oria_collab_groups
  WHERE id = p_group_id AND workspace_id = p_workspace_id;

  IF NOT FOUND OR (
    NOT (v_ctx->>'is_owner')::boolean
    AND NOT EXISTS (
      SELECT 1 FROM public.oria_collab_group_participants
      WHERE group_id = p_group_id AND member_user_id = p_actor_user_id
    )
  ) THEN
    RAISE EXCEPTION 'collab_scope_forbidden';
  END IF;

  IF p_before_message_id IS NOT NULL THEN
    SELECT created_at INTO v_cursor
    FROM public.oria_collab_group_messages
    WHERE id = p_before_message_id AND group_id = p_group_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'collab_scope_invalid_cursor'; END IF;
  END IF;

  SELECT COALESCE(jsonb_agg(to_jsonb(q) ORDER BY q.created_at ASC, q.id ASC), '[]'::jsonb)
  INTO v_rows
  FROM (
    SELECT m.id, m.sender_user_id, m.sender_kind, m.content, m.created_at, m.deleted_at
    FROM public.oria_collab_group_messages m
    WHERE m.group_id = p_group_id AND (
      p_before_message_id IS NULL OR m.created_at < v_cursor
      OR (m.created_at = v_cursor AND m.id < p_before_message_id)
    )
    ORDER BY m.created_at DESC, m.id DESC
    LIMIT p_limit
  ) q;

  RETURN jsonb_build_object(
    'success', true,
    'workspace_id', p_workspace_id,
    'group_id', p_group_id,
    'messages', v_rows,
    'message_count', v_g.message_count,
    'message_limit', v_g.message_limit
  );
END;
$function$;

-- La galerie ne liste que les pièces jointes réellement actives.
CREATE OR REPLACE FUNCTION public.oria_collab_chat_files_v1(
  p_actor_user_id uuid,
  p_workspace_id uuid,
  p_room_type text,
  p_room_id uuid
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $function$
DECLARE
  v_ctx jsonb;
  v_rows jsonb;
BEGIN
  v_ctx := public.oria_collab_workspace_context_v3(p_actor_user_id, p_workspace_id);

  IF p_room_type = 'group' THEN
    IF NOT EXISTS (
      SELECT 1
      FROM public.oria_collab_groups g
      WHERE g.id = p_room_id AND g.workspace_id = p_workspace_id
        AND (
          (v_ctx->>'is_owner')::boolean
          OR EXISTS (
            SELECT 1 FROM public.oria_collab_group_participants gp
            WHERE gp.group_id = g.id AND gp.member_user_id = p_actor_user_id
          )
        )
    ) THEN
      RAISE EXCEPTION 'collab_file_forbidden';
    END IF;

    SELECT COALESCE(jsonb_agg(to_jsonb(q) ORDER BY q.created_at), '[]'::jsonb)
    INTO v_rows
    FROM (
      SELECT f.id, f.group_message_id AS message_id, f.original_name,
             f.mime_type, f.size_bytes, f.created_at
      FROM public.oria_collab_chat_files f
      JOIN public.oria_collab_group_messages m ON m.id = f.group_message_id
      WHERE m.group_id = p_room_id
        AND f.workspace_id = p_workspace_id
        AND f.deleted_at IS NULL
        AND m.deleted_at IS NULL
      ORDER BY f.created_at DESC
      LIMIT 150
    ) q;

  ELSIF p_room_type = 'direct' THEN
    IF NOT EXISTS (
      SELECT 1
      FROM public.oria_collab_chat_direct_threads t
      WHERE t.id = p_room_id AND t.workspace_id = p_workspace_id
        AND (
          (v_ctx->>'is_owner')::boolean
          OR t.user_a = p_actor_user_id
          OR t.user_b = p_actor_user_id
        )
    ) THEN
      RAISE EXCEPTION 'collab_file_forbidden';
    END IF;

    SELECT COALESCE(jsonb_agg(to_jsonb(q) ORDER BY q.created_at), '[]'::jsonb)
    INTO v_rows
    FROM (
      SELECT f.id, f.direct_message_id AS message_id, f.original_name,
             f.mime_type, f.size_bytes, f.created_at
      FROM public.oria_collab_chat_files f
      JOIN public.oria_collab_chat_direct_messages m ON m.id = f.direct_message_id
      WHERE m.thread_id = p_room_id
        AND f.workspace_id = p_workspace_id
        AND f.deleted_at IS NULL
      ORDER BY f.created_at DESC
      LIMIT 150
    ) q;
  ELSE
    RAISE EXCEPTION 'collab_file_invalid';
  END IF;

  RETURN jsonb_build_object(
    'success', true, 'workspace_id', p_workspace_id,
    'room_id', p_room_id, 'files', v_rows
  );
END;
$function$;

-- Un fichier supprimé ne doit plus pouvoir obtenir un nouveau lien signé.
CREATE OR REPLACE FUNCTION public.oria_collab_chat_file_access_v1(
  p_actor_user_id uuid,
  p_workspace_id uuid,
  p_file_id uuid
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $function$
DECLARE
  v_ctx jsonb;
  v_f public.oria_collab_chat_files%ROWTYPE;
  v_allowed boolean := false;
BEGIN
  v_ctx := public.oria_collab_workspace_context_v3(p_actor_user_id, p_workspace_id);

  SELECT * INTO v_f
  FROM public.oria_collab_chat_files
  WHERE id = p_file_id
    AND workspace_id = p_workspace_id
    AND deleted_at IS NULL;

  IF NOT FOUND THEN RAISE EXCEPTION 'collab_file_forbidden'; END IF;

  IF v_f.group_message_id IS NOT NULL THEN
    SELECT EXISTS (
      SELECT 1
      FROM public.oria_collab_group_messages m
      JOIN public.oria_collab_groups g ON g.id = m.group_id
      WHERE m.id = v_f.group_message_id
        AND m.deleted_at IS NULL
        AND g.workspace_id = p_workspace_id
        AND (
          (v_ctx->>'is_owner')::boolean
          OR EXISTS (
            SELECT 1 FROM public.oria_collab_group_participants gp
            WHERE gp.group_id = g.id AND gp.member_user_id = p_actor_user_id
          )
        )
    ) INTO v_allowed;
  ELSE
    SELECT EXISTS (
      SELECT 1
      FROM public.oria_collab_chat_direct_messages m
      JOIN public.oria_collab_chat_direct_threads t ON t.id = m.thread_id
      WHERE m.id = v_f.direct_message_id
        AND t.workspace_id = p_workspace_id
        AND (
          (v_ctx->>'is_owner')::boolean
          OR t.user_a = p_actor_user_id
          OR t.user_b = p_actor_user_id
        )
    ) INTO v_allowed;
  END IF;

  IF NOT v_allowed THEN RAISE EXCEPTION 'collab_file_forbidden'; END IF;

  RETURN jsonb_build_object(
    'success', true, 'workspace_id', p_workspace_id,
    'file_id', v_f.id, 'storage_path', v_f.storage_path,
    'original_name', v_f.original_name
  );
END;
$function$;

-- Un message supprimé ne peut pas être modifié ensuite.
CREATE OR REPLACE FUNCTION public.oria_collab_chat_group_edit_v1(
  p_actor_user_id uuid,
  p_workspace_id uuid,
  p_group_id uuid,
  p_message_id uuid,
  p_content text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $function$
DECLARE
  v_grant jsonb;
  v_write jsonb;
  v_row public.oria_collab_group_messages%ROWTYPE;
  v_edited_at timestamptz;
  v_content text;
BEGIN
  v_content := btrim(coalesce(p_content, ''));
  IF p_actor_user_id IS NULL OR p_workspace_id IS NULL OR p_group_id IS NULL
     OR p_message_id IS NULL OR length(v_content) NOT BETWEEN 1 AND 4000
  THEN
    RAISE EXCEPTION 'collab_edit_invalid_input';
  END IF;

  IF v_content ~* '(^|[^[:alnum:]_])@oria([^[:alnum:]_]|$)'
  THEN
    RAISE EXCEPTION 'collab_edit_ai_prompt_forbidden';
  END IF;

  v_write := public.oria_collab_scope_write_auth_v5(
    p_actor_user_id, p_workspace_id, false
  );
  IF v_write->>'success' IS DISTINCT FROM 'true'
     OR v_write->>'member_user_id' IS DISTINCT FROM p_actor_user_id::text
     OR v_write->>'workspace_id' IS DISTINCT FROM p_workspace_id::text
  THEN
    RAISE EXCEPTION 'collab_edit_write_forbidden';
  END IF;

  v_grant := public.oria_collab_workspace_group_messages_v3(
    p_actor_user_id, p_workspace_id, p_group_id, NULL::uuid, 1
  );
  IF v_grant->>'success' IS DISTINCT FROM 'true'
     OR v_grant->>'group_id' IS DISTINCT FROM p_group_id::text
     OR v_grant->>'workspace_id' IS DISTINCT FROM p_workspace_id::text
  THEN
    RAISE EXCEPTION 'collab_edit_group_forbidden';
  END IF;

  SELECT m.* INTO v_row
  FROM public.oria_collab_group_messages m
  JOIN public.oria_collab_groups g ON g.id = m.group_id
  WHERE m.id = p_message_id
    AND m.group_id = p_group_id
    AND g.workspace_id = p_workspace_id
  FOR UPDATE OF m;

  IF NOT FOUND THEN RAISE EXCEPTION 'collab_edit_message_missing'; END IF;

  IF v_row.deleted_at IS NOT NULL
     OR v_row.sender_user_id IS DISTINCT FROM p_actor_user_id
     OR v_row.sender_kind = 'oria'
     OR v_row.ai_request_id IS NOT NULL
     OR v_row.content ~* '(^|[^[:alnum:]_])@oria([^[:alnum:]_]|$)'
  THEN
    RAISE EXCEPTION 'collab_edit_not_owner_or_ai_message';
  END IF;

  IF EXISTS (
    SELECT 1 FROM public.oria_collab_chat_files f
    WHERE f.group_message_id = p_message_id AND f.deleted_at IS NULL
  ) THEN
    RAISE EXCEPTION 'collab_edit_attachment_message';
  END IF;

  IF v_row.content = v_content THEN
    RETURN jsonb_build_object(
      'success', true, 'workspace_id', p_workspace_id,
      'group_id', p_group_id, 'message_id', p_message_id,
      'content', v_content, 'edited_at', v_row.edited_at
    );
  END IF;

  v_edited_at := now();
  UPDATE public.oria_collab_group_messages
  SET content = v_content, edited_at = v_edited_at
  WHERE id = p_message_id;

  INSERT INTO public.oria_collab_group_message_edits
    (message_id, group_id, workspace_id, actor_user_id,
     previous_content, updated_content, edited_at)
  VALUES
    (p_message_id, p_group_id, p_workspace_id, p_actor_user_id,
     v_row.content, v_content, v_edited_at);

  RETURN jsonb_build_object(
    'success', true, 'workspace_id', p_workspace_id,
    'group_id', p_group_id, 'message_id', p_message_id,
    'content', v_content, 'edited_at', v_edited_at
  );
END;
$function$;

-- Le salon général ne peut jamais être supprimé, même si l'API est appelée directement.
CREATE OR REPLACE FUNCTION public.oria_collab_chat_group_delete_v1(
  p_actor_user_id uuid,
  p_workspace_id uuid,
  p_group_id uuid
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $function$
DECLARE
  v_auth jsonb;
  v_owner uuid;
  v_group public.oria_collab_groups%ROWTYPE;
  v_now timestamptz := now();
BEGIN
  IF p_actor_user_id IS NULL OR p_workspace_id IS NULL OR p_group_id IS NULL
  THEN
    RAISE EXCEPTION 'collab_group_delete_invalid_input';
  END IF;

  v_auth := public.oria_collab_scope_write_auth_v5(
    p_actor_user_id, p_workspace_id, false
  );
  IF v_auth->>'success' IS DISTINCT FROM 'true'
     OR v_auth->>'member_user_id' IS DISTINCT FROM p_actor_user_id::text
     OR v_auth->>'workspace_id' IS DISTINCT FROM p_workspace_id::text
  THEN
    RAISE EXCEPTION 'collab_group_delete_forbidden';
  END IF;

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

  IF EXISTS (
    SELECT 1 FROM public.oria_collab_chat_general
    WHERE workspace_id = p_workspace_id AND group_id = p_group_id
  ) THEN
    RAISE EXCEPTION 'collab_group_delete_general_forbidden';
  END IF;

  IF v_group.deleted_at IS NOT NULL THEN
    RETURN jsonb_build_object(
      'success', true, 'workspace_id', p_workspace_id,
      'group_id', p_group_id, 'already_deleted', true
    );
  END IF;

  -- Ne jamais supprimer un groupe pendant une génération IA non terminale.
  IF EXISTS (
    SELECT 1 FROM public.oria_collab_group_ai_jobs
    WHERE group_id = p_group_id
      AND state NOT IN ('settled', 'released', 'failed')
  ) THEN
    RAISE EXCEPTION 'collab_group_delete_ai_pending';
  END IF;

  UPDATE public.oria_collab_groups
  SET archived = true,
      deleted_at = v_now,
      deleted_by_user_id = p_actor_user_id,
      updated_at = v_now
  WHERE id = p_group_id AND workspace_id = p_workspace_id;

  UPDATE public.oria_collab_group_messages
  SET deleted_at = v_now,
      deleted_by_user_id = p_actor_user_id
  WHERE group_id = p_group_id AND deleted_at IS NULL;

  UPDATE public.oria_collab_chat_files
  SET deleted_at = v_now
  WHERE workspace_id = p_workspace_id
    AND group_message_id IN (
      SELECT id FROM public.oria_collab_group_messages WHERE group_id = p_group_id
    )
    AND deleted_at IS NULL;

  RETURN jsonb_build_object(
    'success', true, 'workspace_id', p_workspace_id,
    'group_id', p_group_id, 'deleted_at', v_now
  );
END;
$function$;

COMMIT;

-- Contrôles non destructifs : fonctions présentes et bucket toujours privé.
SELECT
  to_regprocedure('public.oria_collab_chat_group_delete_v1(uuid,uuid,uuid)') IS NOT NULL AS group_delete_installed,
  to_regprocedure('public.oria_collab_chat_group_messages_delete_v1(uuid,uuid,uuid,uuid[])') IS NOT NULL AS message_delete_installed,
  to_regprocedure('public.oria_collab_chat_files_v1(uuid,uuid,text,uuid)') IS NOT NULL AS gallery_query_installed,
  to_regprocedure('public.oria_collab_chat_file_access_v1(uuid,uuid,uuid)') IS NOT NULL AS private_file_access_installed,
  (SELECT public FROM storage.buckets WHERE id = 'oria-collab-private') AS bucket_public;
