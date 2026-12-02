import requests
from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Create the Supabase Storage bucket (default: tenant-photos) for tenant profile pictures."

    def handle(self, *args, **options):
        if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
            self.stdout.write(
                self.style.WARNING(
                    "Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in .env first, "
                    "or run scripts/supabase_bucket.sql in the Supabase SQL Editor."
                )
            )
            return

        bucket = settings.SUPABASE_STORAGE_BUCKET
        url = f"{settings.SUPABASE_URL.rstrip('/')}/storage/v1/bucket"
        headers = {
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Content-Type": "application/json",
        }
        payload = {
            "id": bucket,
            "name": bucket,
            "public": True,
            "file_size_limit": 5242880,
            "allowed_mime_types": ["image/jpeg", "image/png", "image/webp", "image/gif"],
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=15)
        if resp.status_code in (200, 201):
            self.stdout.write(self.style.SUCCESS(f"Created Supabase Storage bucket '{bucket}'."))
        elif resp.status_code == 409 or "already exists" in resp.text.lower():
            self.stdout.write(self.style.SUCCESS(f"Supabase Storage bucket '{bucket}' already exists."))
        else:
            self.stderr.write(f"Failed ({resp.status_code}): {resp.text}")
