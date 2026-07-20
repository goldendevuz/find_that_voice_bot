from django.core.management.base import BaseCommand
from django.db import transaction

from voices.models import Voice  # <-- app nomingizga moslang


class Command(BaseCommand):
    help = "Marks all voices as public (is_public=True)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--active-only",
            action="store_true",
            help="Only affect voices where is_active=True (skip archived/inactive).",
        )

    def handle(self, *args, **options):
        qs = Voice.objects.all()

        if options["active_only"]:
            qs = qs.filter(is_active=True, is_archived=False)

        with transaction.atomic():
            updated = qs.exclude(is_public=True).update(is_public=True)

        total = qs.count()
        self.stdout.write(
            self.style.SUCCESS(
                f"Done. {updated} voice(s) updated to public "
                f"(total matching: {total})."
            )
        )
