-- QA Studio in Claude on the phone: one row per user who turned it on.
--
-- run holds the summary of the user's last test run (claude_phone.py builds
-- it: no screenshots, passwords, typed values or folder names). key_hash is
-- the SHA-256 of the key pasted into Claude's connector; the key itself is
-- shown once and never stored. Turning it off deletes the row.
--
-- No client may touch the table: only the claude-phone Edge Function
-- (service_role) reads and writes it.
create table public.claude_phone (
  user_id uuid primary key references auth.users(id) on delete cascade,
  key_hash text not null unique check (key_hash ~ '^[0-9a-f]{64}$'),
  run jsonb,
  uploaded_at timestamptz,
  created_at timestamptz not null default now(),
  last_used_at timestamptz
);

alter table public.claude_phone enable row level security;
revoke all on table public.claude_phone from public, anon, authenticated;
grant select, insert, update, delete on table public.claude_phone to service_role;
