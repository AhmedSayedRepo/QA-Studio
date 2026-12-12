-- Security audit 2026-12 (remote runs).
--
-- 1. A run with no project_id was readable by every active member of the org:
--    the read policies reused current_user_has_project_access(), which returns
--    true for a NULL project (it means "no project restriction" on insert).
--    A run without a project is now readable by its creator only.
-- 2. A soft-revoked account (app_metadata.caps = []), an account whose
--    custom caps list grants no run capability, and a Viewer could still
--    queue runs, which dispatch the GitHub workflow, and read project run
--    logs. The live caps (auth.users, not the possibly stale JWT) are now
--    checked on insert, update and read.

-- Capabilities are read from the LIVE auth.users row, not the JWT: a JWT keeps
-- its old app_metadata until it expires (up to an hour), so a revoke or a
-- capability removal would otherwise not take effect until then.
create or replace function private.current_app_meta()
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce(
    (select u.raw_app_meta_data from auth.users u where u.id = auth.uid()),
    auth.jwt() -> 'app_metadata',
    '{}'::jsonb);
$$;

-- Run capability for a kind of run ('automation' or anything else = act.run).
create or replace function private.current_user_can_run_kind(p_kind text)
returns boolean language sql stable security definer set search_path = '' as $$
  -- A caps list (including the empty list of a revoked account) is the truth.
  -- No caps list: the role preset applies, and the Viewer preset (also the
  -- default for an account with no role) grants no run capability.
  with m as (select private.current_app_meta() as am)
  select case
    when jsonb_typeof(m.am -> 'caps') = 'array' then
      case when p_kind is null
        then (m.am -> 'caps') ?| array['act.run', 'act.automation']
        else (m.am -> 'caps') ? (case when p_kind = 'automation' then 'act.automation' else 'act.run' end)
      end
    else coalesce(m.am ->> 'role', 'Viewer') in ('SuperAdmin', 'Admin', 'OrgManager', 'Member')
  end
  from m;
$$;

create or replace function private.current_user_can_run()
returns boolean language sql stable security definer set search_path = '' as $$
  select private.current_user_can_run_kind(null);
$$;

create or replace function private.current_user_is_revoked()
returns boolean language sql stable security definer set search_path = '' as $$
  select jsonb_typeof(private.current_app_meta() -> 'caps') = 'array'
     and jsonb_array_length(private.current_app_meta() -> 'caps') = 0;
$$;

revoke all on function private.current_app_meta() from public, anon, authenticated;
revoke all on function private.current_user_can_run_kind(text) from public, anon, authenticated;
grant execute on function private.current_app_meta() to authenticated, service_role;
grant execute on function private.current_user_can_run_kind(text) to authenticated, service_role;
revoke all on function private.current_user_can_run() from public, anon, authenticated;
revoke all on function private.current_user_is_revoked() from public, anon, authenticated;
grant execute on function private.current_user_can_run() to authenticated, service_role;
grant execute on function private.current_user_is_revoked() to authenticated, service_role;

create or replace function public.enforce_remote_run_scope()
returns trigger language plpgsql security definer set search_path = public as $$
declare v_org text := private.current_org_id();
begin
  if not private.current_user_is_active() then
    raise exception 'account access is inactive or expired';
  end if;
  if not private.current_user_can_run() then
    raise exception 'your account is not allowed to start runs';
  end if;
  -- The capability must match the kind of run: automation runs need
  -- act.automation, title/step generation needs act.run.
  if not private.current_user_can_run_kind(new.kind) then
    raise exception 'your account is not allowed to start this kind of run';
  end if;
  if new.created_by is distinct from auth.uid()::text then
    raise exception 'remote run owner must match authenticated user';
  end if;
  if v_org is null then raise exception 'organization assignment is required'; end if;
  new.org_id := v_org;
  if new.project_id is not null and not private.current_user_has_project_access(new.project_id) then
    raise exception 'no membership for this project';
  end if;
  return new;
end;
$$;

drop policy if exists remote_runs_insert on public.remote_runs;
drop policy if exists remote_runs_select on public.remote_runs;
drop policy if exists remote_runs_update_control on public.remote_runs;
create policy remote_runs_insert on public.remote_runs for insert to authenticated
  with check (created_by = auth.uid()::text and org_id = private.current_org_id()
              and private.current_user_is_active()
              and (select private.current_user_can_run())
              and private.current_user_has_project_access(project_id));
create policy remote_runs_select on public.remote_runs for select to authenticated
  using (org_id = private.current_org_id() and private.current_user_is_active()
         and not (select private.current_user_is_revoked())
         and (created_by = auth.uid()::text
              or (project_id is not null and private.current_user_has_project_access(project_id))));
create policy remote_runs_update_control on public.remote_runs for update to authenticated
  using (created_by = auth.uid()::text and org_id = private.current_org_id()
         and private.current_user_is_active() and (select private.current_user_can_run()))
  with check (created_by = auth.uid()::text and org_id = private.current_org_id());

drop policy if exists remote_run_events_select on public.remote_run_events;
create policy remote_run_events_select on public.remote_run_events for select to authenticated
  using (exists (
    select 1 from public.remote_runs r where r.id = remote_run_events.run_id
      and r.org_id = private.current_org_id() and private.current_user_is_active()
      and not (select private.current_user_is_revoked())
      and (r.created_by = auth.uid()::text
           or (r.project_id is not null and private.current_user_has_project_access(r.project_id)))
  ));
