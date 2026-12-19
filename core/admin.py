# Повноцінна адмінка — окремий етап. Поки що зареєстровано лише базові таблиці,
# щоб можна було керувати користувачами й переглядати дані через стандартну /admin/.
from django.contrib import admin

from .models import Category, Interaction, SyncLog


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active")
    search_fields = ("name",)


@admin.register(Interaction)
class InteractionAdmin(admin.ModelAdmin):
    list_display = ("created_at", "source", "channel", "manager", "customer_phone", "status", "category")
    list_filter = ("source", "direction", "status", "category")
    search_fields = ("external_id", "customer_name", "customer_phone", "customer_org", "question")
    date_hierarchy = "created_at"


@admin.register(SyncLog)
class SyncLogAdmin(admin.ModelAdmin):
    list_display = ("started_at", "source", "status", "created_count", "updated_count", "finished_at")
    list_filter = ("source", "status")
    readonly_fields = [f.name for f in SyncLog._meta.fields]
