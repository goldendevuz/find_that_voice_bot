from django.db import models
from django.utils import timezone
import uuid


class TimestampBase(models.Model):
    """
    Abstract base model with timestamps and common utilities.
    """

    created = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Created At",
        help_text="Timestamp when the object was created",
    )

    modified = models.DateTimeField(
        auto_now=True,
        verbose_name="Modified At",
        help_text="Timestamp when the object was last modified",
    )

    class Meta:
        abstract = True
        ordering = ["-created"]
        get_latest_by = "created"

    @property
    def age_seconds(self):
        """
        Returns object age in seconds.
        """
        return (timezone.now() - self.created).total_seconds()


class UUIDBase(models.Model):
    """
    Abstract base model with UUID primary key.
    """

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        unique=True,
    )

    class Meta:
        abstract = True


class BotUser(TimestampBase):
    """
    Telegram user model.
    Telegram ID is used as the primary key because it is already globally unique.
    """

    telegram_id = models.BigIntegerField(primary_key=True)

    language = models.CharField(
        max_length=5,
        default="uz",
    )

    username = models.CharField(
        max_length=255,
        null=True,
        blank=True,
    )

    first_name = models.CharField(
        max_length=255,
        null=True,
        blank=True,
    )

    joined_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta(TimestampBase.Meta):
        db_table = "voices_botuser"

    def __str__(self):
        return self.username or self.first_name or str(self.telegram_id)


class Voice(UUIDBase, TimestampBase):
    """
    Stored Telegram voice/audio reference.
    """

    owner = models.ForeignKey(
        BotUser,
        on_delete=models.CASCADE,
        related_name="voices",
    )

    file_id = models.CharField(
        max_length=255,
    )

    file_unique_id = models.CharField(
        max_length=255,
    )

    # No index here on purpose: the only lookup is ``icontains``, which a btree
    # cannot serve, and indexing a TextField trips Postgres' index row size
    # limit once a description gets long.
    description = models.TextField()

    usage_count = models.PositiveIntegerField(
        default=0,
    )
    is_public = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    is_archived = models.BooleanField(default=False)

    class Meta(TimestampBase.Meta):
        db_table = "voices_voice"

        constraints = [
            models.UniqueConstraint(
                fields=["owner", "file_unique_id"],
                name="unique_voice_per_user",
            )
        ]

        # Partial indexes matching the inline search: the visible rows are
        # always active and unarchived, and always ranked the same way.
        indexes = [
            models.Index(fields=["file_unique_id"]),
            models.Index(
                fields=["-usage_count", "-created"],
                condition=models.Q(is_active=True, is_archived=False, is_public=True),
                name="voice_public_ranked_idx",
            ),
            models.Index(
                fields=["owner", "-usage_count", "-created"],
                condition=models.Q(is_active=True, is_archived=False),
                name="voice_owner_ranked_idx",
            ),
        ]

    def __str__(self):
        return f"{self.owner} - {self.description[:30]}"
