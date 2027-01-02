-- Deleting a user (Users screen > "Delete user", admin-users Edge Function).
--
-- Before this, removing an account from auth.users would
--   * fail when that admin had ever edited an organization profile, the shared
--     settings or another user's lifecycle (foreign keys with no delete rule),
--   * erase the AI usage they logged, which changes the organization's past
--     usage and cost reports,
--   * leave their saved keys behind in the vault, with no row pointing at them,
--   * leave audit events with no name for who acted and on whom,
--   * keep remote-run access until their last access token expired (up to 1 h).

-- 1. "Who edited this" columns: keep the row, forget the person.
alter table public.org_settings drop constraint if exists org_settings_updated_by_fkey;
alter table public.org_settings add constraint org_settings_updated_by_fkey
  foreign key (updated_by) references auth.users(id) on delete set null;
alter table public.organization_profiles drop constraint if exists organization_profiles_updated_by_fkey;
alter table public.organization_profiles add constraint organization_profiles_updated_by_fkey
  foreign key (updated_by) references auth.users(id) on delete set null;
alter table public.user_lifecycle drop constraint if exists user_lifecycle_suspended_by_fkey;
alter table public.user_lifecycle add constraint user_lifecycle_suspended_by_fkey
  foreign key (suspended_by) references auth.users(id) on delete set null;
alter table public.user_lifecycle drop constraint if exists user_lifecycle_updated_by_fkey;
alter table public.user_lifecycle add constraint user_lifecycle_updated_by_fkey
  foreign key (updated_by) references auth.users(id) on delete set null;

-- 2. AI usage stays in the organization's reports (user_email is on the row).
alter table public.ai_usage_events alter column user_id drop not null;
alter table public.ai_usage_events drop constraint if exists ai_usage_events_user_id_fkey;
alter table public.ai_usage_events add constraint ai_usage_events_user_id_fkey
  foreign key (user_id) references auth.users(id) on delete set null;

-- 3. Saved keys go with the row that points at them, in the same transaction.
create or replace function private.delete_row_secrets()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  delete from vault.secrets s
   where s.id in (select v.value::uuid from jsonb_each_text(to_jsonb(old)) v
                   where v.key like '%\_secret\_id' and v.value is not null);
  return old;
end;
$$;
revoke all on function private.delete_row_secrets() from public, anon, authenticated;

drop trigger if exists user_credentials_delete_secrets on public.user_credentials;
create trigger user_credentials_delete_secrets after delete on public.user_credentials
  for each row execute function private.delete_row_secrets();
drop trigger if exists project_user_credentials_delete_secrets on public.project_user_credentials;
create trigger project_user_credentials_delete_secrets after delete on public.project_user_credentials
  for each row execute function private.delete_row_secrets();
drop trigger if exists user_automation_secrets_delete_secrets on public.user_automation_secrets;
create trigger user_automation_secrets_delete_secrets after delete on public.user_automation_secrets
  for each row execute function private.delete_row_secrets();

-- 4. Called by admin-users just before the delete: the audit log keeps the
-- email of the person, since the directory can no longer name them. Changes
-- nothing else, so a delete that then fails leaves the account as it was.
create or replace function public.admin_prepare_user_delete(p_user_id uuid)
returns void language plpgsql security definer set search_path = '' as $$
declare v_email text;
begin
  select u.email into v_email from auth.users u where u.id = p_user_id;
  if v_email is null then
    return;
  end if;
  update public.admin_audit_events
     set details = details || jsonb_build_object('actor_email', v_email)
   where actor_id = p_user_id;
  update public.admin_audit_events
     set details = details || jsonb_build_object('target_email', v_email)
   where target_user_id = p_user_id or (entity_type = 'user' and entity_id = p_user_id::text);
end;
$$;
revoke all on function public.admin_prepare_user_delete(uuid) from public, anon, authenticated;
grant execute on function public.admin_prepare_user_delete(uuid) to service_role;

-- 5. An access token of a deleted account has no rights, whatever it says.
-- (The old fallback read the role and org from the token itself.)
create or replace function private.current_app_meta()
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce(
    (select u.raw_app_meta_data from auth.users u where u.id = auth.uid()),
    case when auth.uid() is not null
          and not exists (select 1 from auth.users u where u.id = auth.uid())
         then '{"caps": []}'::jsonb end,
    auth.jwt() -> 'app_metadata',
    '{}'::jsonb);
$$;
