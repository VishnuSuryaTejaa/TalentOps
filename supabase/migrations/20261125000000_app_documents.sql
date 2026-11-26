-- TalentOps: document store for staff accounts, hiring requests, jobs, applications and
-- job-board connections (app/services/doc_store.py). Run once in the Supabase SQL editor.
create table if not exists public.app_documents (
  namespace  text        not null default 'prod',   -- 'prod' (deployed site) or 'dev' (local)
  collection text        not null,                   -- staff_users, requisitions, jobs, applications, integrations
  id         text        not null,
  data       jsonb       not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (namespace, collection, id)
);
create index if not exists app_documents_collection_idx on public.app_documents (namespace, collection, created_at);

-- Row-level security with NO policies: only the server's service-role key can read or write.
-- The public anon key gets nothing (this table holds password hashes and job-board tokens).
alter table public.app_documents enable row level security;
revoke all on public.app_documents from anon, authenticated;
