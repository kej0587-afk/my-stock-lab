-- PREPARED ONLY: run once in the Supabase SQL editor; the app never creates schema.
-- Keeps the last successful PUBLIC Yahoo metadata per (operation, ticker) so a reboot
-- or a Yahoo rate limit does not turn every value into 미확인. The app serves these rows
-- only as labelled stale data ("이전 자료 · 재조회 필요"), never as fresh values, and they
-- are not used for buy decisions. No account data, holdings, credentials or reports.
-- Existing tables are not modified. Until this runs, the app reports
-- store_status=schema_unavailable and keeps its previous behaviour.

begin;

create table public.yahoo_metadata_snapshots (
    operation text not null check (operation in ('info', 'analyst_direct', 'analyst_targets')),
    ticker text not null check (ticker ~ '^[A-Z0-9.\-^=]{1,20}$'),
    fetched_at timestamptz not null,
    payload jsonb not null
        check (jsonb_typeof(payload) = 'object')
        check (octet_length(payload::text) <= 131072),
    saved_at timestamptz not null default now(),
    primary key (operation, ticker)
);

alter table public.yahoo_metadata_snapshots enable row level security;
alter table public.yahoo_metadata_snapshots force row level security;
create policy yahoo_metadata_snapshots_no_client_access
    on public.yahoo_metadata_snapshots as restrictive for all to anon, authenticated
    using (false) with check (false);

revoke all on table public.yahoo_metadata_snapshots from public, anon, authenticated;
revoke all on table public.yahoo_metadata_snapshots from service_role;
-- One row per (operation, ticker), replaced after each successful live fetch.
grant select, insert, update on table public.yahoo_metadata_snapshots to service_role;

commit;
