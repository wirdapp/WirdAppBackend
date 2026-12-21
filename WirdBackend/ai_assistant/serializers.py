from rest_framework import serializers

from ai_assistant.models import AIChatMessage


class AIChatMessageSerializer(serializers.ModelSerializer):
    author = serializers.SerializerMethodField()

    class Meta:
        model = AIChatMessage
        fields = ['id', 'role', 'content', 'created_at', 'author', 'proposal']

    def get_author(self, message):
        person = message.person
        if person is None:
            return None
        return {"person_id": str(person.id), "username": person.username, "first_name": person.first_name,
                "last_name": person.last_name}
