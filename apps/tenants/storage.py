import mimetypes
import uuid
from urllib.parse import quote

import requests
from django.conf import settings
from django.core.files.storage import Storage


class SupabaseStorage(Storage):
    """Django Storage backend backed by a Supabase Storage bucket (e.g. 'tenant-photos')."""

    def __init__(self, bucket_name=None):
        self.base_url = settings.SUPABASE_URL.rstrip("/")
        self.service_key = settings.SUPABASE_SERVICE_ROLE_KEY
        self.bucket = bucket_name or settings.SUPABASE_STORAGE_BUCKET

    def _headers(self, content_type=None):
        headers = {
            "Authorization": f"Bearer {self.service_key}",
            "apikey": self.service_key,
        }
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def _save(self, name, content):
        clean_name = name.lstrip("/").replace("\\", "/")
        ext = clean_name.rsplit(".", 1)[-1].lower() if "." in clean_name else "jpg"
        unique_path = f"tenants/{uuid.uuid4().hex}.{ext}"
        content_type = getattr(content, "content_type", None) or mimetypes.guess_type(clean_name)[0] or "application/octet-stream"

        data = content.read()
        upload_url = f"{self.base_url}/storage/v1/object/{self.bucket}/{quote(unique_path)}"
        resp = requests.post(
            upload_url,
            headers={**self._headers(content_type), "x-upsert": "true"},
            data=data,
            timeout=20,
        )
        if not resp.ok:
            raise OSError(f"Supabase Storage upload failed ({resp.status_code}): {resp.text}")
        return unique_path

    def exists(self, name):
        return False

    def url(self, name):
        clean_name = (name or "").lstrip("/")
        return f"{self.base_url}/storage/v1/object/public/{self.bucket}/{quote(clean_name)}"

    def delete(self, name):
        if not name:
            return
        clean_name = name.lstrip("/")
        del_url = f"{self.base_url}/storage/v1/object/{self.bucket}/{quote(clean_name)}"
        requests.delete(del_url, headers=self._headers(), timeout=10)
