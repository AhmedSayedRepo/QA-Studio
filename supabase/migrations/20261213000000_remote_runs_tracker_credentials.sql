-- Remote runs on non-Azure trackers (Jira + Zephyr Scale first).
--
-- Each user's tracker choice + non-secret settings (site URL, account email,
-- host-allow flags) live in user_credentials.tracker_*; the tokens themselves
-- (Jira API token, Zephyr token, ...) are ONE Vault secret holding a JSON
-- object, exactly like the Azure PAT / AI key. Existing functions keep their
-- signatures; everything here is additive.

alter table public.user_credentials
  add column if not exists tracker_backend text,
  add column if not exists tracker_config jsonb not null default '{}'::jsonb,
  add column if not exists tracker_secrets_secret_id uuid;

-- Only these keys are accepted, so a client can't park arbitrary data here.
create or replace function private.tracker_filter(p jsonb, p_allowed text[])
returns jsonb language sql immutable set search_path = '' as $$
  select coalesce(jsonb_object_agg(k, v), '{}'::jsonb)
  from jsonb_each(coalesce(p, '{}'::jsonb)) as e(k, v)
  where k = any (p_allowed) and jsonb_typeof(v) in ('string', 'boolean')
$$;

create or replace function public.set_my_tracker_credentials(
  p_backend text, p_config jsonb default '{}'::jsonb, p_secrets jsonb default null)
returns void
language plpgsql security definer set search_path = public, vault, private as $$
declare
  v_uid uuid := auth.uid();
  v_sid uuid;
  v_secrets jsonb;
  v_backend text := lower(trim(coalesce(p_backend, '')));
begin
  if v_uid is null then
    raise exception 'not authenticated';
  end if;
  if v_backend not in ('azure', 'jira_zephyr', 'jira_xray', 'testrail',
                       'azure_testrail', 'jira_testrail') then
    raise exception 'unsupported tracker backend';
  end if;
  insert into public.user_credentials (user_id) values (v_uid)
  on conflict (user_id) do nothing;

  update public.user_credentials set
    tracker_backend = v_backend,
    tracker_config  = private.tracker_filter(p_config, array[
      'jira_site', 'jira_email', 'jira_allow_any_host',
      'testrail_url', 'testrail_email', 'testrail_allow_any_host',
      'xray_base', 'xray_client_id']),
    updated_at      = now()
  where user_id = v_uid;

  v_secrets := private.tracker_filter(p_secrets, array[
    'jira_token', 'zephyr_token', 'testrail_key', 'xray_client_secret']);
  -- Merge with what is stored, so syncing one token never erases another.
  if v_secrets <> '{}'::jsonb then
    select tracker_secrets_secret_id into v_sid
      from public.user_credentials where user_id = v_uid;
    if v_sid is null then
      v_sid := vault.create_secret(v_secrets::text, 'tracker:' || v_uid::text);
      update public.user_credentials set tracker_secrets_secret_id = v_sid
       where user_id = v_uid;
    else
      perform vault.update_secret(v_sid, (
        coalesce((select ds.decrypted_secret::jsonb from vault.decrypted_secrets ds
                   where ds.id = v_sid), '{}'::jsonb) || v_secrets)::text);
    end if;
  end if;
end $$;

-- Status for the app: never returns a secret, only which ones are present.
create or replace function public.get_my_tracker_status()
returns table(tracker_backend text, tracker_config jsonb, secret_keys text[],
              updated_at timestamptz)
language sql security definer set search_path = public, vault as $$
  select c.tracker_backend, c.tracker_config,
         coalesce((select array_agg(k order by k)
                     from jsonb_object_keys(coalesce((select ds.decrypted_secret::jsonb
                       from vault.decrypted_secrets ds
                      where ds.id = c.tracker_secrets_secret_id), '{}'::jsonb)) as k),
                  array[]::text[]),
         c.updated_at
    from public.user_credentials c
   where c.user_id = auth.uid();
$$;

-- Worker only (service role): the user's tracker settings + decrypted tokens.
create or replace function public.worker_get_tracker_credentials(p_user_id uuid)
returns table(tracker_backend text, tracker_config jsonb, tracker_secrets jsonb)
language sql security definer set search_path = public, vault as $$
  select c.tracker_backend, c.tracker_config,
         coalesce((select ds.decrypted_secret::jsonb from vault.decrypted_secrets ds
                    where ds.id = c.tracker_secrets_secret_id), '{}'::jsonb)
    from public.user_credentials c
   where c.user_id = p_user_id;
$$;

revoke all on function public.set_my_tracker_credentials(text, jsonb, jsonb) from public, anon;
revoke all on function public.get_my_tracker_status() from public, anon;
revoke all on function public.worker_get_tracker_credentials(uuid) from public, anon, authenticated;
revoke all on function private.tracker_filter(jsonb, text[]) from public, anon, authenticated;
grant execute on function public.set_my_tracker_credentials(text, jsonb, jsonb) to authenticated, service_role;
grant execute on function public.get_my_tracker_status() to authenticated, service_role;
grant execute on function public.worker_get_tracker_credentials(uuid) to service_role;
