-- Security audit 2026-12 (lifecycle pass).
--
-- GoTrue ends a user's sessions only when the user is deleted. An admin
-- password reset, a suspension (ban) or a revoke leaves every refresh token
-- valid, so the old sessions work again after reactivation, and a revoked
-- user keeps the claims of the old access token. The edge functions now call
-- admin_revoke_user_sessions() for suspend, recovery, force sign-out, revoke
-- and organization moves. Only service_role (the edge functions) may call it.
--
-- Moving a user to another organization also left their project and team
-- memberships of the old organization in place; admin_detach_user_from_org()
-- removes them in the same request.

create or replace function public.admin_revoke_user_sessions(p_user_id uuid)
returns integer language plpgsql security definer set search_path = '' as $$
declare n integer;
begin
  delete from auth.refresh_tokens where user_id = p_user_id::text;
  delete from auth.sessions where user_id = p_user_id;
  get diagnostics n = row_count;
  return n;
end;
$$;

create or replace function public.admin_detach_user_from_org(p_user_id uuid, p_org_id text)
returns void language plpgsql security definer set search_path = '' as $$
begin
  if p_org_id is null or p_org_id = '' then
    return;
  end if;
  delete from public.project_memberships pm
   using public.organization_projects p
   where pm.project_id = p.id and p.org_id = p_org_id and pm.user_id = p_user_id;
  delete from public.team_memberships tm
   using public.organization_teams t
   where tm.team_id = t.id and t.org_id = p_org_id and tm.user_id = p_user_id;
end;
$$;

revoke all on function public.admin_revoke_user_sessions(uuid) from public, anon, authenticated;
revoke all on function public.admin_detach_user_from_org(uuid, text) from public, anon, authenticated;
grant execute on function public.admin_revoke_user_sessions(uuid) to service_role;
grant execute on function public.admin_detach_user_from_org(uuid, text) to service_role;
