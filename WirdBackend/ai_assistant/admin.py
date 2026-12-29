from django.contrib import admin
from django.utils.text import Truncator

from ai_assistant.models import AIChatMessage


@admin.register(AIChatMessage)
class AIChatMessageAdmin(admin.ModelAdmin):
    list_display = ('contest', 'role', 'person', 'short_content', 'created_at', 'counts_toward_quota')
    list_filter = ('role', 'counts_toward_quota', ('contest', admin.RelatedOnlyFieldListFilter))
    list_select_related = ('contest', 'person')
    search_fields = ('content', 'contest__name', 'contest__contest_id', 'person__username')
    ordering = ('-created_at',)
    readonly_fields = ('contest', 'person', 'role', 'content', 'proposal', 'created_at')

    def has_add_permission(self, request):
        return False

    @admin.display(description='content')
    def short_content(self, message):
        return Truncator(message.content).chars(80)
