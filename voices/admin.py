from django.contrib import admin
from .models import BotUser, Report, Speaker, Voice


class BaseAdmin(admin.ModelAdmin):
    list_per_page = 10

    class Meta:
        abstract = True

@admin.register(BotUser)
class BotUserAdmin(BaseAdmin):
    list_display = ('telegram_id', 'username', 'first_name', 'joined_at')
    search_fields = ('telegram_id', 'username', 'first_name')

@admin.register(Voice)
class VoiceAdmin(BaseAdmin):
    list_display = ('id', 'owner', 'description', 'usage_count', 'created', 'is_active', 'is_archived', 'is_public')
    search_fields = ('description', 'owner__username', 'owner__telegram_id')
    list_filter = ('created', 'is_active', 'is_archived', 'is_public')
    readonly_fields = ('file_id', 'file_unique_id')


@admin.register(Speaker)
class SpeakerAdmin(BaseAdmin):
    list_display = ('name', 'username', 'kind', 'tg_id', 'owner')
    search_fields = ('name', 'username', 'tg_id')
    list_filter = ('kind',)


@admin.register(Report)
class ReportAdmin(BaseAdmin):
    list_display = ('created', 'kind', 'status', 'owner', 'comment')
    list_filter = ('status', 'kind', 'created')
    search_fields = ('comment', 'machine_text', 'owner_text', 'owner__username')
    readonly_fields = ('owner', 'voice', 'kind', 'comment', 'machine_text', 'owner_text', 'file_id', 'media_type', 'ai_file_id')
