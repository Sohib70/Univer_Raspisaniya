from django.contrib import admin

from .models import CodeRelease, InstanceRegistry, UpgradeRecord

admin.site.register(InstanceRegistry)
admin.site.register(CodeRelease)
admin.site.register(UpgradeRecord)
