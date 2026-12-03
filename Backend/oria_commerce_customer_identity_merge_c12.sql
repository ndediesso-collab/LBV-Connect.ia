-- ORIA Commerce C12: make CRM identity merging idempotent when the
-- current provisional customer has already been merged by the duplicate scan.
begin;

create or replace function public.oria_commerce_customer_resolve_identity_internal_v1(
    p_business_id uuid,
    p_current_customer_id uuid,
    p_channel text,
    p_identity_type text,
    p_value text,
    p_display_name text,
    p_created_by_user_id uuid
) returns uuid
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_normalized text;
    v_target uuid;
    v_customer_id uuid;
    v_created_by uuid;
begin
    if p_business_id is null or p_channel not in ('manual','web','whatsapp','instagram','tiktok','phone','email','in_person','other')
       or p_identity_type not in ('email','phone') then
        raise exception 'Invalid CRM identity resolution parameters' using errcode='22023';
    end if;

    v_normalized:=case when p_identity_type='email'
        then lower(btrim(coalesce(p_value,'')))
        else regexp_replace(btrim(coalesce(p_value,'')),'[() .-]','','g')
    end;

    if p_identity_type='email' then
        if char_length(v_normalized) not between 6 and 254
           or v_normalized !~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$' then
            raise exception 'Invalid CRM email identity' using errcode='22023';
        end if;
    else
        if v_normalized !~ '^[+][1-9][0-9]{7,14}$' then
            raise exception 'Phone identity must use international format' using errcode='22023';
        end if;
    end if;

    perform pg_advisory_xact_lock(hashtext(p_business_id::text),hashtext(p_identity_type||':'||v_normalized));

    v_target:=null;
    for v_customer_id in
        select distinct i.customer_id
          from public.oria_commerce_customer_identities i
          join public.oria_commerce_customers c
            on c.id=i.customer_id and c.business_id=i.business_id
         where i.business_id=p_business_id
           and i.identity_type=p_identity_type
           and i.value_normalized=v_normalized
           and c.status<>'archived'
         order by i.customer_id
    loop
        if v_target is null then
            v_target:=v_customer_id;
        elsif v_customer_id<>v_target then
            -- A single verified identity already attached to multiple records
            -- is itself a duplicate. Consolidate it deterministically.
            perform public.oria_commerce_customer_merge_internal_v1(
                p_business_id,v_customer_id,v_target
            );
        end if;
    end loop;

    if v_target is null then
        v_target:=p_current_customer_id;
    elsif p_current_customer_id is not null
       and p_current_customer_id<>v_target
       and exists (
           select 1 from public.oria_commerce_customers current_customer
            where current_customer.id=p_current_customer_id
              and current_customer.business_id=p_business_id
              and current_customer.status<>'archived'
       ) then
        -- The loop above may already have merged and deleted the current
        -- provisional customer when it was one of several duplicate matches.
        -- Only merge it again when the source row still exists.
        perform public.oria_commerce_customer_merge_internal_v1(
            p_business_id,p_current_customer_id,v_target
        );
    end if;

    if v_target is null then
        select b.owner_user_id into v_created_by
          from public.oria_commerce_businesses b where b.id=p_business_id;
        v_created_by:=coalesce(p_created_by_user_id,v_created_by);
        if v_created_by is null then raise exception 'Cannot create CRM identity without owner' using errcode='42501'; end if;

        insert into public.oria_commerce_customers
            (business_id,display_name,source_channel,created_by_user_id)
        values
            (p_business_id,coalesce(nullif(btrim(p_display_name),''),'Client'),'web',v_created_by)
        returning id into v_target;
    end if;

    if not exists (
        select 1 from public.oria_commerce_customer_identities i
         where i.business_id=p_business_id and i.customer_id=v_target
           and i.channel=p_channel and i.identity_type=p_identity_type
           and i.value_normalized=v_normalized
    ) then
        insert into public.oria_commerce_customer_identities (
            business_id,customer_id,channel,identity_type,value_display,value_normalized,
            is_primary,created_by_user_id
        )
        values (
            p_business_id,v_target,p_channel,p_identity_type,btrim(p_value),v_normalized,
            not exists (
                select 1 from public.oria_commerce_customer_identities i
                 where i.business_id=p_business_id and i.customer_id=v_target
                   and i.identity_type=p_identity_type and i.is_primary=true
            ),
            coalesce(p_created_by_user_id,
                (select b.owner_user_id from public.oria_commerce_businesses b where b.id=p_business_id))
        )
        on conflict (business_id,channel,identity_type,value_normalized) do nothing;
    end if;

    update public.oria_commerce_customers
       set display_name=case
           when display_name in ('','Visiteur ORIA') and nullif(btrim(coalesce(p_display_name,'')),'') is not null
           then left(btrim(p_display_name),160) else display_name end,
           updated_at=now()
     where id=v_target and business_id=p_business_id;

    return v_target;
end;
$function$;

revoke all on function public.oria_commerce_customer_resolve_identity_internal_v1(uuid,uuid,text,text,text,text,uuid)
    from public,anon,authenticated,service_role;

commit;
