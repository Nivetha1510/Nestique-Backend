"""Copy your local media folder to the S3-compatible bucket (Cloudflare R2), keeping the same paths.

Usage:  python manage.py upload_media_to_s3 --dry-run     show what would be copied
        python manage.py upload_media_to_s3               copy new and changed files
        python manage.py upload_media_to_s3 --force       copy everything again

The paths stay the same (media/site/hero.jpg becomes site/hero.jpg in the bucket), so the addresses saved in your
content (/media/site/hero.jpg) keep working. Files already in the bucket with the same size are skipped, so it is
safe to run again. Needs USE_S3=true and the AWS_* settings.
"""
import mimetypes
from pathlib import Path

from django.conf import settings
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError

CACHE = "public, max-age=86400"


class Command(BaseCommand):
    help = "Upload the local media folder to the S3/R2 bucket, same paths"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="only list what would be uploaded")
        parser.add_argument("--force", action="store_true", help="upload files even if the bucket already has them")
        parser.add_argument("--source", help="folder to upload (default: the MEDIA_ROOT folder)")

    def remote_size(self, client, bucket, key):
        from botocore.exceptions import ClientError
        try:
            return client.head_object(Bucket=bucket, Key=key)["ContentLength"]
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def handle(self, *args, **opts):
        if not settings.USE_S3:
            raise CommandError("Set USE_S3=true and the AWS_* settings first (see DEPLOY.md).")
        source = Path(opts["source"] or settings.MEDIA_ROOT)
        if not source.is_dir():
            raise CommandError(f"Folder not found: {source}")
        client = default_storage.connection.meta.client
        bucket = default_storage.bucket_name
        sent = skipped = failed = 0
        for path in sorted(p for p in source.rglob("*") if p.is_file()):
            key = path.relative_to(source).as_posix()
            size = path.stat().st_size
            try:
                if not opts["force"] and self.remote_size(client, bucket, key) == size:
                    skipped += 1
                    continue
                if opts["dry_run"]:
                    self.stdout.write(f"would upload {key} ({size / 1024:.0f} KB)")
                    sent += 1
                    continue
                kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                client.upload_file(str(path), bucket, key, ExtraArgs={"ContentType": kind, "CacheControl": CACHE})
                self.stdout.write(f"uploaded {key}")
                sent += 1
            except Exception as e:  # keep going: one bad file must not stop the rest
                failed += 1
                self.stderr.write(f"FAILED {key}: {e.__class__.__name__}")
        verb = "would upload" if opts["dry_run"] else "uploaded"
        message = f"Done: {verb} {sent}, already there {skipped}" + (f", failed {failed}" if failed else "") + "."
        self.stdout.write(self.style.WARNING(message) if failed else self.style.SUCCESS(message))
        if failed:
            raise CommandError("Some files failed. Run the command again.")
