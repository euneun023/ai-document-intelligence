-- Run: psql -v ON_ERROR_STOP=1 -f schema.sql -f test_rls.sql   (on a throwaway database)
\set editor   '''11111111-1111-1111-1111-111111111111'''
\set reviewer '''22222222-2222-2222-2222-222222222222'''
insert into admin_profiles values (:editor, 'editor'), (:reviewer, 'reviewer');
insert into documents (ref, body) values ('OPS-1:1', 'demo text');

-- editor creates a draft
set role authenticated;
select set_config('request.jwt.claim.sub', :editor, false);
insert into annotations (document_id, body, status)
  select id, 'draft note', 'in_review' from documents where ref = 'OPS-1:1';

-- 1) editor cannot publish directly (would succeed with RLS alone)
do $$ begin
  update annotations set status = 'published';
  raise exception 'FAIL: editor was able to publish';
exception when insufficient_privilege then raise notice 'PASS 1: editor publish blocked';
end $$;

-- 2) editor cannot insert an already-published row
do $$ begin
  insert into annotations (document_id, body, status) select id, 'x', 'published' from documents;
  raise exception 'FAIL: editor inserted published row';
exception when insufficient_privilege then raise notice 'PASS 2: editor published insert blocked';
end $$;

-- 3) anon sees nothing before publication
reset role; set role anon; select set_config('request.jwt.claim.sub', '', false);
do $$ begin
  if (select count(*) from annotations) <> 0 then raise exception 'FAIL: anon saw a draft'; end if;
  raise notice 'PASS 3: anon cannot read drafts';
end $$;

-- 4) reviewer publishes; reviewed_by is stamped from the session, not from client input
reset role; set role authenticated;
select set_config('request.jwt.claim.sub', :reviewer, false);
update annotations set status = 'published', reviewed_by = :editor;
do $$ begin
  if (select reviewed_by from annotations) <> '22222222-2222-2222-2222-222222222222' then
    raise exception 'FAIL: reviewed_by spoofed'; end if;
  raise notice 'PASS 4: reviewer publish stamped with reviewer identity';
end $$;

-- 5) anon now sees exactly the published row; activity log has the full trail
reset role; set role anon; select set_config('request.jwt.claim.sub', '', false);
do $$ begin
  if (select count(*) from annotations) <> 1 then raise exception 'FAIL: anon count'; end if;
  raise notice 'PASS 5: anon reads published only';
end $$;
reset role;
do $$ begin
  if (select string_agg(coalesce(before_status,'-')||'>'||after_status, ',' order by id) from annotation_activity)
     <> '->in_review,in_review>published' then raise exception 'FAIL: activity trail'; end if;
  raise notice 'PASS 6: activity trail recorded';
end $$;
