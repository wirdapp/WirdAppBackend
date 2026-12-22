from django.contrib import admin

from ai_assistant.models import AIChatMessage


@admin.register(AIChatMessage)
class AIChatMessageAdmin(admin.ModelAdmin):
    """The tokens of the AI answers per contest and day, to watch the consumption (read only, without the texts)"""
    fields = list_display = ('created_at', 'contest', 'person', 'role', 'model_calls', 'prompt_tokens', 'cached_tokens',
                             'completion_tokens')
    list_filter = ('role', 'created_at')
    list_select_related = ('contest', 'person')
    search_fields = ('contest__name',)
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
