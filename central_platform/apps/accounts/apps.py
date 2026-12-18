from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in, user_logged_out

        from apps.audit.services import record
        from config.i18n import translate_field_labels

        translate_field_labels()          # form labels / table headers of every model follow the interface language

        user_logged_in.connect(lambda sender, request, user, **kw: record("login", actor=user, request=request, target=user.get_username()),
                               dispatch_uid="central-audit-login", weak=False)
        user_logged_out.connect(lambda sender, request, user, **kw: record("logout", actor=user, request=request, target=getattr(user, "username", "")),
                                dispatch_uid="central-audit-logout", weak=False)
