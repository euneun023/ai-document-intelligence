-- Generic review-workflow schema (demo pattern, not a production schema):
--   * public (anon) users read only published annotations
--   * staff (editor/reviewer) read and write drafts
--   * ONLY reviewers can move an annotation into published / changes_requested, enforced in the DB
--     as well as in application code, so a direct database API call cannot skip the review step
-- Supabase provides auth.uid() and the anon/authenticated roles; they are emulated here so the
-- file runs on plain PostgreSQL for testing.

create schema if not exists auth;
create or replace function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid
$$;
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon nologin; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated nologin; end if;
end $$;

create table documents (
  id uuid primary key default gen_random_uuid(),
  ref text unique not null,
  body text not null
);

create table admin_profiles (
  id uuid primary key,
  role text not null check (role in ('editor', 'reviewer'))
);

create table annotations (
  id uuid primary key default gen_random_uuid(),
  document_id uuid not null references documents(id) on delete cascade,
  body text not null,
  status text not null default 'draft' check (status in
    ('draft','dismissed','editing','in_review','changes_requested','published')),
  reviewed_by uuid references admin_profiles(id),
  updated_at timestamptz not null default now()
);

create table annotation_activity (
  id bigserial primary key,
  annotation_id uuid not null references annotations(id) on delete cascade,
  actor uuid,
  before_status text,
  after_status text not null,
  at timestamptz not null default now()
);

create or replace function is_admin(uid uuid) returns boolean
  language sql stable security definer set search_path = public
  as $$ select exists (select 1 from admin_profiles where id = uid) $$;
create or replace function is_reviewer(uid uuid) returns boolean
  language sql stable security definer set search_path = public
  as $$ select exists (select 1 from admin_profiles where id = uid and role = 'reviewer') $$;

alter table documents enable row level security;
alter table annotations enable row level security;
alter table annotation_activity enable row level security;
alter table admin_profiles enable row level security;

create policy documents_public_read on documents for select using (true);
create policy annotations_public_read on annotations for select using (status = 'published');
create policy annotations_admin_all on annotations for all
  using (is_admin(auth.uid())) with check (is_admin(auth.uid()));
create policy activity_admin_read on annotation_activity for select using (is_admin(auth.uid()));
create policy admin_profiles_self on admin_profiles for select using (id = auth.uid() or is_reviewer(auth.uid()));

-- Review-state guard: RLS decides WHO may write a row; this trigger decides WHICH transitions they may make.
create or replace function annotations_guard_review_transition() returns trigger
  language plpgsql security definer set search_path = public as $$
begin
  if new.status in ('published', 'changes_requested')
     and (tg_op = 'INSERT' or new.status is distinct from old.status)
     and not is_reviewer(auth.uid()) then
    raise exception 'only reviewers can set status %', new.status using errcode = '42501';
  end if;
  if new.status = 'published' then
    new.reviewed_by := auth.uid();
  end if;
  new.updated_at := now();
  return new;
end $$;

create trigger annotations_guard_review_transition
  before insert or update on annotations
  for each row execute function annotations_guard_review_transition();

-- Activity is written AFTER the row exists (FK) and only when the status actually changes.
create or replace function annotations_log_activity() returns trigger
  language plpgsql security definer set search_path = public as $$
begin
  if tg_op = 'INSERT' or new.status is distinct from old.status then
    insert into annotation_activity (annotation_id, actor, before_status, after_status)
    values (new.id, auth.uid(), case when tg_op = 'UPDATE' then old.status end, new.status);
  end if;
  return null;
end $$;

create trigger annotations_log_activity
  after insert or update on annotations
  for each row execute function annotations_log_activity();

grant usage on schema public, auth to anon, authenticated;
grant select on documents, annotations to anon, authenticated;
grant insert, update on annotations to authenticated;
grant select on annotation_activity, admin_profiles to authenticated;
grant usage on sequence annotation_activity_id_seq to authenticated;
