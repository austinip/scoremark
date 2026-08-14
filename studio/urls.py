from django.urls import path

from . import views

app_name = "studio"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("login/", views.secure_login, name="login"),
    path("logout/", views.secure_logout, name="logout"),
    path("security/enroll/", views.enroll_totp, name="enroll_totp"),
    path("generate/", views.generate, name="generate"),
    path("copies/", views.sold_copies, name="sold_copies"),
    path("copies/export.csv", views.export_sold_copies, name="export_sold_copies"),
    path("copies/<uuid:copy_id>/delete/", views.delete_copy, name="delete_copy"),
    path("investigate/", views.investigate, name="investigate"),
    path("jobs/<uuid:job_id>/", views.job_detail, name="job_detail"),
    path("jobs/<uuid:job_id>/preview/", views.preview, name="preview"),
    path("jobs/<uuid:job_id>/preview.png", views.preview_image, name="preview_image"),
    path("jobs/<uuid:job_id>/approve/", views.approve_preview, name="approve_preview"),
    path("jobs/<uuid:job_id>/download/", views.download, name="download"),
]
