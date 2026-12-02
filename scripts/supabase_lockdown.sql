-- Run in Supabase SQL Editor after running `python manage.py migrate`
-- Enables Row Level Security with no public policies on all public tables
-- so Supabase's PostgREST anon/authenticated keys cannot bypass Django Auth.
DO $$
DECLARE
    tbl RECORD;
BEGIN
    FOR tbl IN
        SELECT tablename FROM pg_tables WHERE schemaname = 'public'
    LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', tbl.tablename);
    END LOOP;
END $$;
