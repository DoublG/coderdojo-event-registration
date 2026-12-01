from django.urls import path

from . import manage, views

urlpatterns = [
    path("chat/", views.chat_home, name="chat_home"),
    path("chat/settings/", views.chat_settings, name="chat_settings"),
    path("chat/saved/", views.chat_saved, name="chat_saved"),
    path("chat/leaving/", views.chat_leaving, name="chat_leaving"),
    path("chat/file/<int:attachment_id>/", views.chat_file, name="chat_file"),
    path("chat/<int:conversation_id>/", views.chat_conversation, name="chat_conversation"),
    path("chat/<int:conversation_id>/send/", views.chat_send, name="chat_send"),
    path("chat/<int:conversation_id>/done/", views.chat_mark_done, name="chat_mark_done"),
    path("chat/<int:conversation_id>/mute/", views.chat_mute, name="chat_mute"),
    path("chat/<int:conversation_id>/report/", views.chat_report, name="chat_report"),
    path("chat/dojo/<int:dojo_id>/", views.chat_with_dojo, name="chat_with_dojo"),
    path("chat/dojo/<int:dojo_id>/family/<int:family_id>/", views.chat_with_family, name="chat_with_family"),
    path("chat/dojo/<int:dojo_id>/child/<int:ninja_id>/", views.chat_with_child, name="chat_with_child"),
    path("chat/dojo/<int:dojo_id>/new/", views.chat_new, name="chat_new"),
    path("chat/dojo/<int:dojo_id>/session/<int:event_id>/team/", views.chat_session_team, name="chat_session_team"),
    path("chat/<int:conversation_id>/info/", views.chat_info, name="chat_info"),
    path("chat/<int:conversation_id>/thread/<int:message_id>/", views.chat_thread, name="chat_thread"),
    path("chat/message/<int:message_id>/pin/", views.chat_message_pin, name="chat_message_pin"),
    path("chat/message/<int:message_id>/cancel/", views.chat_message_cancel, name="chat_message_cancel"),
    path("chat/message/<int:message_id>/save/", views.chat_message_save, name="chat_message_save"),
    path("chat/<int:conversation_id>/poll/new/", views.chat_poll_new, name="chat_poll_new"),
    path("chat/poll/<int:poll_id>/vote/", views.chat_poll_vote, name="chat_poll_vote"),
    path("chat/poll/<int:poll_id>/add-to-team/", views.chat_poll_add_team, name="chat_poll_add_team"),
    path("chat/message/<int:message_id>/edit/", views.chat_message_edit, name="chat_message_edit"),
    path("chat/message/<int:message_id>/delete/", views.chat_message_delete, name="chat_message_delete"),
    path("chat/message/<int:message_id>/react/", views.chat_message_react, name="chat_message_react"),
    path("manage/chats/reported/", manage.reported_chats, name="manage_reported_chats"),
    path("manage/chats/reported/<int:conversation_id>/", manage.reported_chat, name="manage_reported_chat"),
]
