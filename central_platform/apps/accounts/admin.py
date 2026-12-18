from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import PlatformAdmin

admin.site.register(PlatformAdmin, UserAdmin)
