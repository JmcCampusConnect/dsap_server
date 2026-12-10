from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone
from datetime import timedelta

from apps.accounts.models import UserSession


class Command(BaseCommand):
    help = "Delete expired or retained revoked authentication sessions."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--retention-days", type=int, default=30)

    def handle(self, *args, **options):
        retention_days = options["retention_days"]
        if retention_days < 0:
            self.stderr.write("retention-days must be zero or greater")
            return

        now = timezone.now()
        cutoff = now - timedelta(days=retention_days)
        queryset = UserSession.objects.filter(
            Q(absolute_expires_at__lt=now)
            | Q(revoked_at__isnull=False, revoked_at__lt=cutoff)
        )
        count = queryset.count()

        if options["dry_run"]:
            self.stdout.write(f"Would purge {count} session(s)")
            return

        deleted, _ = queryset.delete()
        self.stdout.write(f"Purged {deleted} session(s)")
