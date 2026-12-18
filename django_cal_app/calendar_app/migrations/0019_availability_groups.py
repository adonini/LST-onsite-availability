import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("calendar_app", "0018_alter_activity_assignees"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AvailabilityGroup",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=100, unique=True)),
                ("manager", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="managed_availability_groups", to=settings.AUTH_USER_MODEL,
                )),
                ("members", models.ManyToManyField(
                    blank=True, related_name="availability_groups", to=settings.AUTH_USER_MODEL,
                )),
            ],
        ),
        migrations.AddField(
            model_name="availability",
            name="person",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="availabilities", to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="availability",
            name="name_person",
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AlterField(
            model_name="availability",
            name="created_by",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="created_availability", to=settings.AUTH_USER_MODEL,
            ),
        ),
        # Leave historical creation timestamps unknown.
        migrations.AddField(
            model_name="availability", name="created_at", field=models.DateTimeField(null=True),
        ),
        migrations.AlterField(
            model_name="availability", name="created_at", field=models.DateTimeField(auto_now_add=True, null=True),
        ),
    ]
