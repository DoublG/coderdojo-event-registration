from django.urls import path

from . import consumers

websocket_urlpatterns = [
    path("ws/chat/", consumers.ChatConsumer.as_asgi()),
    path("ws/chat/<int:conversation_id>/", consumers.ChatConsumer.as_asgi()),
    path("ws/chat/<int:conversation_id>/thread/<int:thread_id>/", consumers.ChatConsumer.as_asgi()),
]
