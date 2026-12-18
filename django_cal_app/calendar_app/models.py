from django.db import models
from django.contrib.auth.models import User
from django.conf import settings

class Places(models.Model):
    name = models.CharField(max_length=100)
    
    def __str__(self):
        return self.name


class AvailabilityGroup(models.Model):
    name = models.CharField(max_length=100, unique=True)
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="managed_availability_groups"
    )
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="availability_groups"
    )

    def __str__(self):
        return self.name


class Availability(models.Model):
    name_person = models.CharField(max_length=100, blank=True)
    person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name="availabilities",
    )
    start = models.DateTimeField()
    end = models.DateTimeField()
    all_day = models.BooleanField(default=False)
    place = models.ForeignKey(Places, on_delete=models.SET_NULL, null=True, related_name='place')
    notes = models.TextField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="created_availability"
    )
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='deleted_availability')

    @property
    def person_name(self):
        if self.person_id is None:
            return self.name_person
        return self.person.get_full_name() or self.person.get_username()

    def __str__(self):
        return self.person_name
    
class Activity(models.Model):
    name_activity = models.CharField(max_length=200)
    start = models.DateTimeField()
    end = models.DateTimeField(null=True)
    status = models.CharField(choices={"OG": "On Going", "OH": "On hold", "C": "Completed"}, max_length=100)
    telescope = models.CharField(choices={"Common": "Common", "LST1": "LST1", "LST2": "LST2", "LST3": "LST3", "LST4":"LST4"}, max_length=100)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='created_activity')
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='deleted_activity')
    comments = models.TextField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    assignees = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name="assigned_activities",
        blank=True,
        through="ActivityAssignment",
        through_fields=("activity", "user"),
    )
    
    def __str__(self):
        return "["+self.telescope+"] "+self.name_activity+" - "+self.status

class ActivityAssignment(models.Model):
    activity = models.ForeignKey(Activity, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="activity_assignments_made",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("activity", "user")


class UserContact(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="contact")
    phone = models.CharField(max_length=32, blank=True)

    def __str__(self):
        return str(self.user)


class OnCallAssignment(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="on_call_assignments")
    start = models.DateTimeField()
    end = models.DateTimeField()  # Exclusive for full-day assignments.
    all_day = models.BooleanField(default=False)
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="on_call_assignments_made")

    class Meta:
        ordering = ["start", "id"]

    def __str__(self):
        return f"{self.user} ({self.start} - {self.end})"


class MagicSecondFloorRequest(models.Model):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"

    STATUS_CHOICES = {
        PENDING: "Pending",
        APPROVED: "Approved",
        REJECTED: "Rejected",
    }

    name = models.CharField(max_length=100)
    surname = models.CharField(max_length=100)
    institution = models.CharField(max_length=200)
    email = models.EmailField()
    task = models.CharField(max_length=250)
    start = models.DateTimeField()
    end = models.DateTimeField()
    comments = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=PENDING,
    )
    rejection_reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="magic_second_floor_requests_created",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="magic_second_floor_requests_reviewed",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["start", "created_at"]

    def __str__(self):
        return f"{self.name} {self.surname} - {self.task}"
