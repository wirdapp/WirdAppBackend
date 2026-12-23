from django.urls import path

from ai_assistant import views

urlpatterns = [
    path('usage/', views.AIUsageView.as_view(), name='ai_usage'),
    path('messages/', views.AIMessagesView.as_view(), name='ai_messages'),
    path('chat/', views.AIChatView.as_view(), name='ai_chat'),
]
