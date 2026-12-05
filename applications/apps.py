from django.apps import AppConfig


class ApplicationsConfig(AppConfig):
    name = "applications"

    def ready(self) -> None:
        from mailing import secret_links

        # The background-check upload works without a login (mailing.secret_links).
        secret_links.register("upload_background_check")
