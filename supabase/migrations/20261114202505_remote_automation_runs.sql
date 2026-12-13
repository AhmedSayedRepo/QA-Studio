-- Automation runs started from the app (phone): run options in remote_runs.params,
-- secrets (Git token, test-account password, authenticator secret) in Vault.
alter table public.remote_runs add column if not exists params jsonb not null default '{}'::jsonb;
alter table public.remote_runs drop constraint if exists remote_runs_kind_check;
alter table public.remote_runs add constraint remote_runs_kind_check
  check (kind = any (array['titles'::text, 'steps'::text, 'automation'::text]));

create table if not exists public.user_automation_secrets (
  user_id uuid primary key references auth.users(id) on delete cascade,
  git_token_secret_id uuid,
  app_pass_secret_id uuid,
  otp_secret_secret_id uuid,
  updated_at timestamptz not null default now(),
  last_used_at timestamptz
);
alter table public.user_automation_secrets enable row level security;
revoke all on table public.user_automation_secrets from public, anon, authenticated;

create or replace function public.set_my_automation_secrets(
  p_git_token text default null, p_app_pass text default null, p_otp_secret text default null)
returns void language plpgsql security definer set search_path to 'public' as $$
declare
  v_uid uuid := auth.uid();
  v_sid uuid;
begin
  if v_uid is null then raise exception 'not authenticated'; end if;
  insert into public.user_automation_secrets (user_id) values (v_uid) on conflict (user_id) do nothing;
  if p_git_token is not null and length(trim(p_git_token)) > 0 then
    select git_token_secret_id into v_sid from public.user_automation_secrets where user_id = v_uid;
    if v_sid is null then
      v_sid := vault.create_secret(trim(p_git_token), 'auto_git_token:' || v_uid::text);
      update public.user_automation_secrets set git_token_secret_id = v_sid where user_id = v_uid;
    else perform vault.update_secret(v_sid, trim(p_git_token)); end if;
  end if;
  if p_app_pass is not null and length(p_app_pass) > 0 then
    select app_pass_secret_id into v_sid from public.user_automation_secrets where user_id = v_uid;
    if v_sid is null then
      v_sid := vault.create_secret(p_app_pass, 'auto_app_pass:' || v_uid::text);
      update public.user_automation_secrets set app_pass_secret_id = v_sid where user_id = v_uid;
    else perform vault.update_secret(v_sid, p_app_pass); end if;
  end if;
  if p_otp_secret is not null and length(trim(p_otp_secret)) > 0 then
    select otp_secret_secret_id into v_sid from public.user_automation_secrets where user_id = v_uid;
    if v_sid is null then
      v_sid := vault.create_secret(trim(p_otp_secret), 'auto_otp_secret:' || v_uid::text);
      update public.user_automation_secrets set otp_secret_secret_id = v_sid where user_id = v_uid;
    else perform vault.update_secret(v_sid, trim(p_otp_secret)); end if;
  end if;
  update public.user_automation_secrets set updated_at = now() where user_id = v_uid;
end $$;

create or replace function public.get_my_automation_secrets_status()
returns table(has_git_token boolean, has_app_pass boolean, has_otp_secret boolean, updated_at timestamptz)
language sql security definer set search_path to 'public' as $$
  select s.git_token_secret_id is not null, s.app_pass_secret_id is not null,
         s.otp_secret_secret_id is not null, s.updated_at
  from public.user_automation_secrets s where s.user_id = auth.uid();
$$;

create or replace function public.worker_get_automation_secrets(p_user_id uuid)
returns table(git_token text, app_pass text, otp_secret text)
language plpgsql security definer set search_path to 'public', 'vault' as $$
begin
  update public.user_automation_secrets set last_used_at = now() where user_id = p_user_id;
  return query
    select coalesce((select ds.decrypted_secret from vault.decrypted_secrets ds where ds.id = s.git_token_secret_id), ''),
           coalesce((select ds.decrypted_secret from vault.decrypted_secrets ds where ds.id = s.app_pass_secret_id), ''),
           coalesce((select ds.decrypted_secret from vault.decrypted_secrets ds where ds.id = s.otp_secret_secret_id), '')
    from public.user_automation_secrets s where s.user_id = p_user_id;
end $$;

revoke all on function public.set_my_automation_secrets(text, text, text) from public, anon;
grant execute on function public.set_my_automation_secrets(text, text, text) to authenticated;
revoke all on function public.get_my_automation_secrets_status() from public, anon;
grant execute on function public.get_my_automation_secrets_status() to authenticated;
revoke all on function public.worker_get_automation_secrets(uuid) from public, anon, authenticated;
grant execute on function public.worker_get_automation_secrets(uuid) to service_role;;
