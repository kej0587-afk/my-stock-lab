-- Adds one private table; existing account/report tables are not modified.
-- App authentication is server verified, NOT a Supabase user JWT.
-- The service client must enforce owner/account filters and response checks.
-- Revision conditional updates prevent stale calculations replacing save/clear.
begin;
create table if not exists public.today_queue_snapshots (
    owner_email text not null check (owner_email <> '' and owner_email = lower(btrim(owner_email))),
    account_key text not null check (account_key ~ '^acc_[a-f0-9]{32}$'),
    revision uuid not null,
    payload jsonb,
    cleared boolean not null default false,
    updated_at timestamptz not null default now(),
    primary key (owner_email, account_key),
    check ((cleared and payload is null) or (not cleared and payload is not null
        and (jsonb_typeof(payload) = 'object')
        and ((payload ->> 'codec') = 'json-gzip-v1') is true
        and ((payload ->> 'sha256') ~ '^[a-f0-9]{64}$') is true
        and ((payload ->> 'raw_bytes')::bigint between 1 and 67108864) is true
        and (jsonb_typeof(payload -> 'data') = 'string') is true
        and octet_length(payload::text) <= 12582912))
);
alter table public.today_queue_snapshots enable row level security;
alter table public.today_queue_snapshots force row level security;
revoke all on table public.today_queue_snapshots from public, anon, authenticated;
grant select, insert, update on table public.today_queue_snapshots to service_role;
commit;
