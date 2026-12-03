from django.urls import path

from . import views

app_name = "notifications"

urlpatterns = [
    path("emails/", views.email_center_view, name="emails"),
    path("emails/<uuid:pk>/send/", views.send_draft_email_view, name="send_draft"),
    path("emails/<uuid:pk>/delete/", views.delete_draft_email_view, name="delete_draft"),
    path("activity/", views.my_activity_view, name="my_activity"),
    path("messages/", views.messaging_portal_view, name="messages"),
    path("messages/<uuid:msg_pk>/react/", views.react_message_view, name="react_message"),
    path("messages/unread/<uuid:partner_pk>/", views.mark_thread_unread_view, name="mark_thread_unread"),
    path("notifications/poll/", views.notifications_poll_view, name="poll"),
    path("notifications/push/subscribe/", views.push_subscribe_view, name="push_subscribe"),
    path("notifications/push/unsubscribe/", views.push_unsubscribe_view, name="push_unsubscribe"),
]
