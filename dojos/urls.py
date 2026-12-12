from django.urls import path

from . import manage, views

urlpatterns = [
    # The organisation dashboard's Dojos pages (dojos/manage.py, DATA_MODEL.md §34).
    path("manage/dojos/", manage.manage_dojo_list, name="manage_dojo_list"),
    path("manage/dojos/<int:dojo_id>/", manage.manage_dojo_detail, name="manage_dojo_detail"),
    path(
        "manage/dojos/<int:dojo_id>/access/<int:grant_id>/end/",
        manage.manage_dojo_access_end,
        name="manage_dojo_access_end",
    ),
    path("dojos/", views.dojo_list, name="dojo_list"),
    path("dojos/finder-widget/", views.dojo_finder_widget, name="dojo_finder_widget"),
    path("dojos/new/", views.dojo_create, name="dojo_create"),
    path("dojos/<int:dojo_id>/", views.dojo_detail, name="dojo_detail"),
    path("dojos/<int:dojo_id>/team/", views.dojo_team, name="dojo_team"),
    path("dojos/<int:dojo_id>/join/", views.dojo_join_request, name="dojo_join_request"),
    path("dojos/<int:dojo_id>/dashboard/", views.dojo_dashboard, name="dojo_dashboard"),
    path("dojos/<int:dojo_id>/attendance/", views.dojo_attendance, name="dojo_attendance"),
    path("dojos/<int:dojo_id>/manage/", views.dojo_manage, name="dojo_manage"),
    path("dojos/<int:dojo_id>/manage/lifecycle/", views.dojo_set_lifecycle, name="dojo_set_lifecycle"),
    path("dojos/<int:dojo_id>/manage/team/", views.dojo_team_manage, name="dojo_team_manage"),
    path("dojos/<int:dojo_id>/manage/team/action/", views.dojo_team_action, name="dojo_team_action"),
    path("dojos/<int:dojo_id>/manage/members/", views.dojo_members, name="dojo_members"),
    path("dojos/<int:dojo_id>/manage/updates/", views.dojo_updates, name="dojo_updates"),
    path(
        "dojos/<int:dojo_id>/manage/updates/<int:announcement_id>/delete/",
        views.dojo_update_delete,
        name="dojo_update_delete",
    ),
    path("dojos/<int:dojo_id>/events/", views.dojo_event_list, name="dojo_event_list"),
    path("dojos/<int:dojo_id>/events/new/", views.dojo_event_create, name="dojo_event_create"),
    path("dojos/<int:dojo_id>/events/<int:event_id>/", views.dojo_event_detail, name="dojo_event_detail"),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/notify/",
        views.dojo_event_notify,
        name="dojo_event_notify",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/cancel/",
        views.dojo_event_cancel,
        name="dojo_event_cancel",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/registrations/",
        views.dojo_event_registrations,
        name="dojo_event_registrations",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/registrations/<int:registration_id>/remove/",
        views.dojo_event_registration_remove,
        name="dojo_event_registration_remove",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/registrations/<int:registration_id>/give-place/",
        views.dojo_event_give_place,
        name="dojo_event_give_place",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/registrations.csv",
        views.dojo_event_registrations_csv,
        name="dojo_event_registrations_csv",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/team/<str:action>/",
        views.dojo_event_team_self,
        name="dojo_event_team_self",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/attendance/",
        views.dojo_event_attendance,
        name="dojo_event_attendance",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/attendance/add/",
        views.dojo_event_attendance_add,
        name="dojo_event_attendance_add",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/attendance/mark-all/",
        views.dojo_event_attendance_mark_all,
        name="dojo_event_attendance_mark_all",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/attendance/<int:registration_id>/belt/",
        views.dojo_event_award_belt,
        name="dojo_event_award_belt",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/attendance/<int:registration_id>/badge/",
        views.dojo_event_award_badge,
        name="dojo_event_award_badge",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/attendance/<int:registration_id>/pathways/",
        views.dojo_event_registration_pathways,
        name="dojo_event_registration_pathways",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/attendance/<int:registration_id>/answers/",
        views.dojo_event_registration_answers,
        name="dojo_event_registration_answers",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/attendance/team/<int:membership_id>/",
        views.dojo_event_team_attendance_mark,
        name="dojo_event_team_attendance_mark",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/attendance/<int:registration_id>/",
        views.dojo_event_attendance_mark,
        name="dojo_event_attendance_mark",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/questions/",
        views.dojo_event_question_add,
        name="dojo_event_question_add",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/questions/<int:question_id>/",
        views.dojo_event_question_edit,
        name="dojo_event_question_edit",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/questions/<int:question_id>/remove/",
        views.dojo_event_question_remove,
        name="dojo_event_question_remove",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/questions/<int:question_id>/move/",
        views.dojo_event_question_move,
        name="dojo_event_question_move",
    ),
    path(
        "dojos/<int:dojo_id>/manage/questions/",
        views.dojo_default_question_add,
        name="dojo_default_question_add",
    ),
    path(
        "dojos/<int:dojo_id>/manage/questions/<int:question_id>/",
        views.dojo_default_question_edit,
        name="dojo_default_question_edit",
    ),
    path(
        "dojos/<int:dojo_id>/manage/questions/<int:question_id>/remove/",
        views.dojo_default_question_remove,
        name="dojo_default_question_remove",
    ),
    path(
        "dojos/<int:dojo_id>/manage/questions/<int:question_id>/move/",
        views.dojo_default_question_move,
        name="dojo_default_question_move",
    ),
    path(
        "dojos/<int:dojo_id>/events/<int:event_id>/status/",
        views.dojo_event_set_status,
        name="dojo_event_set_status",
    ),
    path(
        "dojos/<int:dojo_id>/notifications/<int:notification_id>/open/",
        views.open_notification,
        name="open_notification",
    ),
    path(
        "dojos/<int:dojo_id>/notifications/mark-all-read/",
        views.mark_all_notifications_read,
        name="mark_all_notifications_read",
    ),
    path("team/<int:member_id>/", views.team_member_detail, name="team_member_detail"),
]
