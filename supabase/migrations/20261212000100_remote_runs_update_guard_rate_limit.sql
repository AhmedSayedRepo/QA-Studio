-- Security audit 2026-12 (remote runs, part 2).
--
-- 1. The owner's UPDATE policy allowed every column, so a user could rewrite
--    project_id, status, story_ids or email_recipients of their own run after
--    the insert checks had passed. Signed-in users may now change only
--    "control" (pause / resume / stop). The worker (service_role) and the
--    dispatch trigger (runs as the table owner) are not affected.
-- 2. Every insert dispatches a GitHub Actions workflow with the shared PAT and
--    nothing limited how many. A user may now have at most 5 active runs
--    (queued / running / paused, started in the last 6 hours) and may create
--    at most 30 runs per hour. Change the numbers below if needed.

create or replace function public.guard_remote_run_update()
returns trigger language plpgsql set search_path = public as $$
begin
  -- Not SECURITY DEFINER on purpose: current_user is the caller's role here.
  if current_user in ('authenticated', 'anon')
     and (to_jsonb(new) - 'control') is distinct from (to_jsonb(old) - 'control') then
    raise exception 'only the run control (pause, resume, stop) can be changed';
  end if;
  return new;
end;
$$;

drop trigger if exists remote_runs_guard_update on public.remote_runs;
create trigger remote_runs_guard_update before update on public.remote_runs
  for each row execute function public.guard_remote_run_update();

create or replace function public.limit_remote_run_rate()
returns trigger language plpgsql security definer set search_path = public as $$
declare
  v_uid text := auth.uid()::text;
  v_active int;
  v_hour int;
begin
  if v_uid is null then
    return new;                      -- service_role / internal inserts
  end if;
  -- The client must not choose created_at: a back-dated row would fall
  -- outside both windows below.
  new.created_at := now();
  -- Serialize one user's inserts so two parallel requests can't both pass.
  perform pg_advisory_xact_lock(hashtext('remote_runs_rate:' || v_uid));
  select count(*) filter (where status in ('queued', 'running', 'paused')
                            and created_at > now() - interval '6 hours'),
         count(*) filter (where created_at > now() - interval '1 hour')
    into v_active, v_hour
    from public.remote_runs
   where created_by = v_uid
     and created_at > now() - interval '6 hours';
  if v_active >= 5 then
    raise exception 'you already have 5 runs in progress; wait for one to finish';
  end if;
  if v_hour >= 30 then
    raise exception 'too many runs started in the last hour; try again later';
  end if;
  return new;
end;
$$;

revoke all on function public.limit_remote_run_rate() from public, anon, authenticated;
revoke all on function public.guard_remote_run_update() from public, anon;

drop trigger if exists remote_runs_rate_limit on public.remote_runs;
create trigger remote_runs_rate_limit before insert on public.remote_runs
  for each row execute function public.limit_remote_run_rate();

create index if not exists remote_runs_created_by_created_at_idx
  on public.remote_runs (created_by, created_at desc);
