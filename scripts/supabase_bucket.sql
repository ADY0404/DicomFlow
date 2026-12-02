-- Run in Supabase SQL Editor to create the public 'tenant-photos' storage bucket
-- (5 MB limit, image MIME types only)
INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES (
    'tenant-photos',
    'tenant-photos',
    true,
    5242880,
    ARRAY['image/jpeg', 'image/png', 'image/webp', 'image/gif']
)
ON CONFLICT (id) DO NOTHING;

-- Allow public read access to profile pictures inside 'tenant-photos'
DROP POLICY IF EXISTS "Public read tenant-photos" ON storage.objects;
CREATE POLICY "Public read tenant-photos"
ON storage.objects FOR SELECT
USING (bucket_id = 'tenant-photos');
