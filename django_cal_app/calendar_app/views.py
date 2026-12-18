from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.contrib.admin.views.decorators import staff_member_required
import logging
from .models import Availability, AvailabilityGroup, Places, Activity, ActivityAssignment, MagicSecondFloorRequest, OnCallAssignment, UserContact
from .forms import MagicSecondFloorRequestForm, MagicSecondFloorRejectForm, ContactForm, OnCallAssignmentForm, OnCallDatesForm
from django.contrib import messages
from datetime import datetime, timedelta
from django.contrib.auth import logout, get_user_model, login
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect
from django.urls import reverse_lazy, reverse
from urllib.parse import urlencode
from django.views import View
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode
from django.utils.encoding import force_bytes, force_str
from django.contrib.auth.tokens import default_token_generator
from django.contrib.auth.forms import SetPasswordForm
from django.views.generic import FormView
import json
from django.views.decorators.http import require_POST
from django.db import transaction
from django.db.models import Q
from django.conf import settings
from django.core.mail import EmailMultiAlternatives, send_mail
from django.template.loader import render_to_string
from django.utils import timezone

# Get an instance of a logger
logger = logging.getLogger('calendar_app')


@login_required
def my_profile(request):
    contact, _ = UserContact.objects.get_or_create(user=request.user)
    if request.method == "POST":
        form = ContactForm(request.POST)
        if form.is_valid():
            for field in ("first_name", "last_name", "email"):
                setattr(request.user, field, form.cleaned_data[field])
            request.user.save(update_fields=["first_name", "last_name", "email"])
            contact.phone = form.cleaned_data["phone"]
            contact.save(update_fields=["phone"])
            messages.success(request, "Contact details updated.")
            return redirect("my_profile")
    else:
        form = ContactForm(initial={
            "first_name": request.user.first_name,
            "last_name": request.user.last_name,
            "email": request.user.email,
            "phone": contact.phone,
        })
    return render(request, "my_profile.html", {"form": form})


def on_call_calendar(request):
    form = OnCallAssignmentForm() if request.user.is_authenticated and request.user.is_staff else None
    return render(request, "on_call_calendar.html", {"form": form})


def on_call_events(request):
    events = OnCallAssignment.objects.select_related("user")
    return JsonResponse([{
        "id": assignment.pk,
        "title": assignment.user.get_full_name() or assignment.user.username,
        "start": assignment.start.isoformat(),
        "end": assignment.end.isoformat(),
        "allDay": assignment.all_day,
    } for assignment in events], safe=False)


def on_call_details(request, assignment_id):
    assignment = get_object_or_404(OnCallAssignment.objects.select_related("user", "user__contact"), pk=assignment_id)
    contact = getattr(assignment.user, "contact", None)
    return JsonResponse({
        "name": assignment.user.get_full_name() or assignment.user.username,
        "start": assignment.start.isoformat(),
        "end": assignment.end.isoformat(),
        "all_day": assignment.all_day,
        "email": assignment.user.email,
        "phone": contact.phone if contact else "",
    })


@staff_member_required
@require_POST
def create_on_call_assignment(request):
    form = OnCallAssignmentForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
    assignment = OnCallAssignment.objects.create(
        user=form.cleaned_data["user"],
        start=form.cleaned_data["start_datetime"],
        end=form.cleaned_data["end_datetime"],
        all_day=form.cleaned_data["all_day"],
        assigned_by=request.user,
    )
    return JsonResponse({"id": assignment.pk}, status=201)


@staff_member_required
@require_POST
def update_on_call_assignment(request, assignment_id):
    assignment = get_object_or_404(OnCallAssignment, pk=assignment_id)
    form = OnCallDatesForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
    assignment.start = form.cleaned_data["start_datetime"]
    assignment.end = form.cleaned_data["end_datetime"]
    assignment.all_day = form.cleaned_data["all_day"]
    assignment.save(update_fields=["start", "end", "all_day"])
    return JsonResponse({"id": assignment.pk})


@staff_member_required
@require_POST
def delete_on_call_assignment(request, assignment_id):
    assignment = get_object_or_404(OnCallAssignment, pk=assignment_id)
    assignment.delete()
    return JsonResponse({"id": assignment_id})


def _is_lst_user(user):
    return user.is_authenticated and user.username == "lst"


def _lst_forbidden_response():
    return JsonResponse(
        {'status': 'forbidden', 'message': 'The lst user cannot perform this action'},
        status=403,
    )


def _parse_dt_local(value):
    if not value:
        return None
    value = value.strip()
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(value, fmt)
            if settings.USE_TZ:
                return timezone.make_aware(dt, timezone.get_current_timezone())
            return dt
        except ValueError:
            continue
    raise ValueError("Invalid datetime format")


def _first_form_error(form):
    errors = form.errors.get_json_data()
    for field_errors in errors.values():
        if field_errors:
            return field_errors[0].get("message", "Invalid request")
    return "Invalid request"


def _format_magic_request(request_obj):
    return {
        "id": request_obj.id,
        "name": request_obj.name,
        "surname": request_obj.surname,
        "institution": request_obj.institution,
        "email": request_obj.email,
        "task": request_obj.task,
        "start": timezone.localtime(request_obj.start).strftime("%Y-%m-%d %H:%M"),
        "end": timezone.localtime(request_obj.end).strftime("%Y-%m-%d %H:%M"),
        "comments": request_obj.comments,
        "status": request_obj.status,
        "status_display": request_obj.get_status_display(),
    }


def _magic_overlaps(request_obj):
    return MagicSecondFloorRequest.objects.filter(
        status__in=[
            MagicSecondFloorRequest.PENDING,
            MagicSecondFloorRequest.APPROVED,
        ],
        start__lt=request_obj.end,
        end__gt=request_obj.start,
    ).exclude(pk=request_obj.pk).order_by("start")


def _magic_event_color(request_obj):
    palette = [
        "#0f766e",
        "#2563eb",
        "#7c3aed",
        "#c2410c",
        "#be123c",
        "#15803d",
        "#b45309",
        "#4338ca",
        "#0e7490",
        "#a21caf",
    ]
    return palette[request_obj.id % len(palette)]


def _magic_overlap_group_color(group_index):
    palette = [
        "#f59e0b",
        "#2563eb",
        "#dc2626",
        "#16a34a",
        "#7c3aed",
        "#0891b2",
        "#db2777",
        "#65a30d",
    ]
    return palette[group_index % len(palette)]


def _send_magic_request_email(request_obj, approved, reason=""):
    full_name = f"{request_obj.name} {request_obj.surname}".strip()
    if approved:
        subject = "Magic 2nd Floor Usage request approved"
        message = (
            f"Dear {full_name},\n\n"
            "Your Magic 2nd Floor Usage request has been approved.\n\n"
            f"Task: {request_obj.task}\n"
            f"Start: {timezone.localtime(request_obj.start).strftime('%Y-%m-%d %H:%M')}\n"
            f"End: {timezone.localtime(request_obj.end).strftime('%Y-%m-%d %H:%M')}\n\n"
            "Best regards,\nLST onsite coordination"
        )
    else:
        subject = "Magic 2nd Floor Usage request rejected"
        message = (
            f"Dear {full_name},\n\n"
            "Your Magic 2nd Floor Usage request has been rejected.\n\n"
            f"Reason: {reason}\n\n"
            "Best regards,\nLST onsite coordination"
        )

    send_mail(
        subject,
        message,
        settings.DEFAULT_FROM_EMAIL,
        [request_obj.email],
        fail_silently=False,
    )


def _send_magic_request_notification_email(request_obj):
    subject = "New Magic 2nd Floor Usage request"
    start_display = timezone.localtime(request_obj.start).strftime("%Y-%m-%d %H:%M")
    end_display = timezone.localtime(request_obj.end).strftime("%Y-%m-%d %H:%M")
    html_content = render_to_string("emails/magic_request_notification.html", {
        "subject": subject,
        "request_obj": request_obj,
        "start_display": start_display,
        "end_display": end_display,
    })
    body = (
        "A new Magic 2nd Floor Usage request has been submitted and is waiting for review.\n\n"
        f"Name: {request_obj.name} {request_obj.surname}\n"
        f"Institution: {request_obj.institution}\n"
        f"Email: {request_obj.email}\n"
        f"Task: {request_obj.task}\n"
        f"Start: {start_display}\n"
        f"End: {end_display}\n"
        f"Comments: {request_obj.comments or 'No comments provided.'}"
    )

    msg = EmailMultiAlternatives(
        subject=subject,
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=settings.MAGIC_REQUEST_NOTIFICATION_TO,
        cc=settings.MAGIC_REQUEST_NOTIFICATION_CC,
    )
    msg.attach_alternative(html_content, "text/html")
    msg.send()

def logout_user(request):
    logout(request)
    url = reverse('calendar')
    qs = urlencode({'toast': 'Logged out successfully', 'toast_type': 'success'})
    return redirect(f'{url}?{qs}')

class CustomLoginView(LoginView):
    def form_valid(self, form):
        user = form.get_user()
        logger.info(user)
        if not user.last_login:
            self.request.session["first_login_user_id"] = user.id
            return redirect('first_login_change_password')
        else:
            # Log in the user first
            response = super().form_valid(form)
            user = self.request.user
            return response

UserModel = get_user_model()

class FirstLoginPasswordChangeView(FormView):
    template_name = 'registration/first_login_password_change.html'
    form_class = SetPasswordForm
    success_url = reverse_lazy('calendar')

    def dispatch(self, request, *args, **kwargs):
        user_id = request.session.get("first_login_user_id")
        if not user_id:
            return redirect("login")

        self.user = UserModel.objects.filter(id=user_id).first()
        if not self.user:
            return redirect("login")

        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.user
        return kwargs

    def form_valid(self, form):
        form.save()
        login(self.request, self.user)  # Re-log user with new credentials
        del self.request.session["first_login_user_id"]
        return super().form_valid(form)

def _can_write_availability(user):
    return user.is_authenticated and user.is_active and not _is_lst_user(user)


def _availability_targets(user):
    users = get_user_model().objects
    if not _can_write_availability(user):
        return users.none()
    return users.filter(is_active=True).filter(
        Q(pk=user.pk) | Q(availability_groups__manager=user)
    ).distinct()


def _can_manage_availability(user, event):
    if not _can_write_availability(user) or event.person_id is None:
        return False
    return event.person_id == user.pk or AvailabilityGroup.objects.filter(
        manager=user, members=event.person_id,
    ).exists()


def calendar_view(request):
    places = Places.objects.all().order_by('name')
    magic_pending_count = 0
    if request.user.is_authenticated and request.user.is_staff:
        magic_pending_count = MagicSecondFloorRequest.objects.filter(
            status=MagicSecondFloorRequest.PENDING,
        ).count()

    context = {
        "availability_targets": _availability_targets(request.user).exclude(pk=request.user.pk)
        .order_by("first_name", "last_name", "username"),
        "can_create_availability": _can_write_availability(request.user),
        "places": places,
        "magic_pending_count": magic_pending_count,
    }
    return render(request, 'calendar.html', context)

@login_required
def add_event(request):
    if _is_lst_user(request.user):
        return _lst_forbidden_response()

    if request.method != 'POST':
        return JsonResponse({'status': 'fail', 'message': 'Invalid request method'}, status=405)

    try:
        event_id = request.POST.get('id')
        if event_id:
            event = Availability.objects.filter(pk=event_id).first()
            if event is None:
                return JsonResponse({'status': 'error', 'message': 'Availability not found'}, status=404)
            if not _can_manage_availability(request.user, event):
                return JsonResponse({'status': 'forbidden', 'message': 'You cannot edit this availability'}, status=403)
            if 'person' in request.POST and request.POST['person'] != str(event.person_id):
                return JsonResponse({'status': 'error', 'message': 'The person cannot be changed'}, status=400)
        else:
            person_id = request.POST.get('person', '')
            if not person_id.isascii() or not person_id.isdecimal() or len(person_id) > 19:
                return JsonResponse({'status': 'error', 'message': 'Select a valid person'}, status=400)
            person = _availability_targets(request.user).filter(pk=person_id).first()
            if person is None:
                return JsonResponse({'status': 'forbidden', 'message': 'You cannot create availability for this person'}, status=403)
            event = Availability(person=person, created_by=request.user)

        full_day = request.POST.get('full_day') == 'on'
        place = request.POST.get('place')
        notes = request.POST.get('notes')

        if full_day:
            start_date = request.POST.get('start_date')
            end_date = request.POST.get('end_date')
            start = datetime.strptime(start_date, '%Y-%m-%d')
            if end_date:
                end = datetime.strptime(end_date, '%Y-%m-%d') + timedelta(days=1)
            else:
                end = start + timedelta(days=1)
        else:
            start_date = request.POST.get('start_date')
            start_time = request.POST.get('start_time')
            end_date = request.POST.get('end_date')
            end_time = request.POST.get('end_time')

            start = datetime.combine(
                datetime.strptime(start_date, '%Y-%m-%d').date(),
                datetime.strptime(start_time, '%H:%M').time()
            )

            if end_date and end_time:
                end = datetime.combine(
                    datetime.strptime(end_date, '%Y-%m-%d').date(),
                    datetime.strptime(end_time, '%H:%M').time()
                )
            else:
                end = start

        if settings.USE_TZ:
            start = timezone.make_aware(start, timezone.get_default_timezone())
            end = timezone.make_aware(end, timezone.get_default_timezone())
        event.start = start
        event.end = end
        event.all_day = full_day
        event.place = Places.objects.get(pk=place)
        event.notes = notes
        if event_id:
            event.save(update_fields=["start", "end", "all_day", "place", "notes"])
            action = "updated"
        else:
            event.save()
            action = "added"
        logger.info("Availability %s by %s: ID %s", action, request.user, event.pk)
        return JsonResponse({'status': 'success', 'message': f'Availability {action} successfully!', 'id': event.id})

    except Exception as e:
        logger.error(f'Error adding/updating event: {e}')
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)

def all_events(request):
    events = Availability.objects.select_related("person", "place")
    events_list = []

    # color map for places
    color_map = {
        'Calp': '#002642',
        'ORM Day': '#840032',
        'ORM Night': '#45001a',
        'Remote': '#e59500',
        'Remote - Off the Island': '#8c5b00',
        'Holiday': '#7600d1',
        'Holiday - Off the Island': '#4f008c',
        'Mirca': '#008000',
        'El Paso': "#19D300"
    }

    for event in events:
        place_name = event.place.name if event.place else ""
        person_name = event.person_name
        place_color = color_map.get(place_name, '#000000')
        events_list.append({
            'id': event.id,
            'title': f"{person_name} - {place_name}",
            'name_person': person_name,
            'start': event.start.isoformat(),
            'end': event.end.isoformat(),
            'allDay': event.all_day,
            'place': place_name,
            'notes': event.notes,
            'color': place_color,
        })
    return JsonResponse(events_list, safe=False)

def event_details(request, event_id):
    event = get_object_or_404(Availability.objects.select_related("person", "place"), id=event_id)
    date_format = "%Y-%m-%d" if event.all_day else "%Y-%m-%d %H:%M"
    return JsonResponse({
        'id': event.pk,
        'title': event.person_name,
        'start': event.start.strftime(date_format),
        'end': event.end.strftime(date_format),
        'place': event.place.name if event.place else "",
        'notes': event.notes,
        'all_day': event.all_day,
        'can_manage': _can_manage_availability(request.user, event),
    })

@login_required
def remove_event(request):
    if _is_lst_user(request.user):
        return _lst_forbidden_response()

    if request.method != 'POST':
        return JsonResponse(
            {'status': 'fail', 'message': 'Invalid request method'},
            status=405
        )

    event_id = request.POST.get('id')
    if not event_id:
        return JsonResponse(
            {'status': 'error', 'message': 'Missing event id'},
            status=400
        )

    try:
        event = get_object_or_404(Availability, id=event_id)
        if not _can_manage_availability(request.user, event):
            return JsonResponse(
                {'status': 'forbidden', 'message': 'You cannot delete this availability'},
                status=403
            )

        event_info = (
            f'Availability ID: {event.id}, Name: {event.person_name}, '
            f'Start: {event.start}, End: {event.end}, All day: {event.all_day}, '
            f'Place: {event.place}, Notes: {event.notes}'
        )

        event.delete()

        logger.info(f'Availability deleted by {request.user}: {event_info}')
        return JsonResponse(
            {'status': 'success', 'message': 'Availability deleted successfully!', 'id': event_id},
            status=200
        )

    except Exception as e:
        logger.error(f'Error deleting event with ID {event_id}: {e}')
        return JsonResponse(
            {'status': 'error', 'message': str(e)},
            status=400
        )

# -------------------------
# Activities endpoints
# -------------------------

def _parse_d_local(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except ValueError:
        return datetime.strptime(value, '%Y-%m-%d').date()


def _activity_calendar_dates(activity):
    start_date = activity.start.date().isoformat()

    if not activity.end:
        return start_date, None

    # Activities are edited as inclusive date ranges, but FullCalendar expects
    # all-day event ends to be exclusive.
    end_date = (activity.end.date() + timedelta(days=1)).isoformat()
    return start_date, end_date

@login_required
def add_activity(request):
    if _is_lst_user(request.user):
        return _lst_forbidden_response()

    if request.method != 'POST':
        return JsonResponse({'status': 'fail', 'message': 'Invalid request method'}, status=405)

    try:
        logger.info(request.POST)

        name_activity = request.POST.get('name_activity')
        start_raw = request.POST.get('start')
        end_raw = request.POST.get('end')
        status_val = request.POST.get('status')
        telescope = request.POST.get('telescope')
        comments = request.POST.get('comments')
        description = request.POST.get('description')

        start = _parse_d_local(start_raw)
        end = _parse_d_local(end_raw)

        if not start:
            raise ValueError("Start date is required")

        if end and end < start:
            raise ValueError("End must be greater than Start")

        is_update = bool(request.POST.get('id'))

        if not is_update:
            logger.info('Creating the activity')
            activity = Activity(
                name_activity=name_activity,
                start=start,
                end=end,
                status=status_val,
                telescope=telescope,
                comments=comments,
                description=description,
                created_by=request.user
            )
        else:
            logger.info('Updating the activity')
            activity = Activity.objects.get(pk=request.POST.get('id'))
            activity.name_activity = name_activity
            activity.start = start
            activity.end = end
            activity.status = status_val
            activity.telescope = telescope
            activity.comments = comments
            activity.description = description

        activity.save()

        activity_info = f'Activity ID: {activity.id}, Name: {activity.name_activity}, Start: {activity.start}, End: {activity.end}, Status: {activity.status}, Telescope: {activity.telescope}'

        if not is_update:
            logger.info(f'Activity added by {request.user}: {activity_info}')
            return JsonResponse({'status': 'success', 'message': 'Activity added successfully!', 'id': activity.id})
        else:
            logger.info(f'Activity updated by {request.user}: {activity_info}')
            return JsonResponse({'status': 'success', 'message': 'Activity updated successfully!', 'id': activity.id})

    except Exception as e:
        logger.error(f'Error adding/updating activity: {e}')
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)

def all_activities(request):
    activities = Activity.objects.all()
    activities_list = []

    status_color_map = {
        'C': '#2E7D32',
        'OG': '#1565C0',
        'OH': '#616161', 
    }

    status_label_map = {
        'C': 'Completed',
        'OG': 'On going',
        'OH': 'On hold',
    }

    for activity in activities:
        status_color = status_color_map.get(activity.status, '#000000')  # Default to black
        status_label = status_label_map.get(activity.status, activity.status)
        activity_start, activity_end = _activity_calendar_dates(activity)
        activities_list.append({
            "id": activity.id,
            "title": f"[{activity.telescope}] {activity.name_activity} - {status_label}",
            "start": activity_start,
            "end": activity_end,
            "allDay": True,
            "color": status_color,
            "classNames": ["activity-event"],
        })

    return JsonResponse(activities_list, safe=False)

def activity_details(request, activity_id):
    activity = get_object_or_404(Activity, id=activity_id)

    assignees = list(
        activity.assignees.all()
        .order_by("first_name", "last_name", "username")
        .values("id", "username", "first_name", "last_name")
    )

    def label(u):
        full = (f"{u['first_name']} {u['last_name']}").strip()
        return full or u["username"]

    return JsonResponse({
        "id": activity.id,
        "name_activity": activity.name_activity,
        "description": activity.description,
        "start": activity.start.strftime("%Y-%m-%d"),
        "end": activity.end.strftime("%Y-%m-%d") if activity.end else None,
        "status": activity.status,
        "status_display": activity.get_status_display(),
        "telescope": activity.telescope,
        "telescope_display": activity.get_telescope_display(),
        "comments": activity.comments,
        "can_manage": request.user.is_authenticated and not _is_lst_user(request.user) and (
            request.user.is_staff or activity.created_by_id == request.user.id
        ),
        "assignees": [{"id": u["id"], "label": label(u), "username": u["username"]} for u in assignees],
    })

@login_required
def remove_activity(request):
    if _is_lst_user(request.user):
        return _lst_forbidden_response()

    if request.method != 'POST':
        return JsonResponse(
            {'status': 'fail', 'message': 'Invalid request method'},
            status=405
        )

    activity_id = request.POST.get('id')
    if not activity_id:
        return JsonResponse(
            {'status': 'error', 'message': 'Missing activity id'},
            status=400
        )

    try:
        activity = get_object_or_404(Activity, id=activity_id)
        if not request.user.is_staff and activity.created_by_id != request.user.id:
            return JsonResponse(
                {'status': 'forbidden', 'message': 'Only the creator or an administrator can delete this activity'},
                status=403,
            )

        activity_info = (
            f'Activity ID: {activity.id}, Name: {activity.name_activity}, '
            f'Start: {activity.start}, End: {activity.end}, '
            f'Status: {activity.status}, Telescope: {activity.telescope}'
        )

        activity.delete()

        logger.info(f'Activity deleted by {request.user}: {activity_info}')

        return JsonResponse(
            {'status': 'success', 'message': 'Activity deleted successfully!', 'id': activity_id},
            status=200
        )

    except Exception as e:
        logger.error(f'Error deleting activity with ID {activity_id}: {e}')
        return JsonResponse(
            {'status': 'error', 'message': str(e)},
            status=400
        )

@login_required
@require_POST
def set_activity_assignees(request, activity_id):
    if _is_lst_user(request.user):
        return _lst_forbidden_response()

    activity = get_object_or_404(Activity, id=activity_id)
    if not request.user.is_staff and activity.created_by_id != request.user.id:
        return JsonResponse(
            {'status': 'forbidden', 'message': 'Only the creator or an administrator can change assignees'},
            status=403,
        )

    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
        user_ids = payload.get("user_ids", [])
        desired_ids = {int(x) for x in user_ids}
    except Exception as e:
        return JsonResponse({"status": "error", "message": f"Bad payload: {e}"}, status=400)

    existing_ids = set(activity.assignees.values_list("id", flat=True))
    to_add = desired_ids - existing_ids
    to_remove = existing_ids - desired_ids

    User = get_user_model()

    with transaction.atomic():
        if to_remove:
            ActivityAssignment.objects.filter(activity=activity, user_id__in=to_remove).delete()

        if to_add:
            valid_ids = set(User.objects.filter(id__in=to_add).values_list("id", flat=True))
            ActivityAssignment.objects.bulk_create(
                [
                    ActivityAssignment(activity=activity, user_id=uid, assigned_by=request.user)
                    for uid in valid_ids
                ],
                ignore_conflicts=True,
            )

    assignees = activity.assignees.all().order_by("first_name", "last_name", "username")
    return JsonResponse({
        "status": "success",
        "message": "Assignees updated",
        "assignees": [
            {"id": u.id, "name": (u.get_full_name() or u.username), "username": u.username}
            for u in assignees
        ]
    })

@login_required
def search_users(request):
    q = (request.GET.get("q") or "").strip()
    User = get_user_model()

    qs = User.objects.all()
    if q:
        qs = qs.filter(
            Q(username__icontains=q) |
            Q(first_name__icontains=q) |
            Q(last_name__icontains=q) |
            Q(email__icontains=q)
        )

    qs = qs.order_by("first_name", "last_name")[:20]

    return JsonResponse([{
        "id": u.id,
        "label": (u.get_full_name() or u.username),
        "username": u.username
    } for u in qs], safe=False)


def magic_second_floor_view(request):
    pending_count = 0
    if request.user.is_staff:
        pending_count = MagicSecondFloorRequest.objects.filter(
            status=MagicSecondFloorRequest.PENDING,
        ).count()

    return render(request, "magic_second_floor.html", {
        "pending_count": pending_count,
    })


def magic_second_floor_events(request):
    requests_qs = MagicSecondFloorRequest.objects.filter(
        status=MagicSecondFloorRequest.APPROVED,
    )
    events_list = []

    for request_obj in requests_qs:
        events_list.append({
            "id": request_obj.id,
            "title": f"{request_obj.name} {request_obj.surname} - {request_obj.task}",
            "start": request_obj.start.isoformat(),
            "end": request_obj.end.isoformat(),
            "allDay": False,
            "color": _magic_event_color(request_obj),
        })

    return JsonResponse(events_list, safe=False)


def magic_second_floor_request_details(request, request_id):
    request_obj = get_object_or_404(
        MagicSecondFloorRequest,
        id=request_id,
        status=MagicSecondFloorRequest.APPROVED,
    )
    return JsonResponse(_format_magic_request(request_obj))


@login_required
@require_POST
def create_magic_second_floor_request(request):
    data = request.POST.copy()
    try:
        data["start"] = _parse_dt_local(data.get("start")).isoformat()
        data["end"] = _parse_dt_local(data.get("end")).isoformat()
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=400)

    form = MagicSecondFloorRequestForm(data)
    if not form.is_valid():
        return JsonResponse(
            {"status": "error", "message": _first_form_error(form), "errors": form.errors},
            status=400,
        )

    request_obj = form.save(commit=False)
    request_obj.created_by = request.user
    request_obj.status = MagicSecondFloorRequest.PENDING
    request_obj.save()
    _send_magic_request_notification_email(request_obj)

    return JsonResponse({
        "status": "success",
        "message": "Request submitted successfully. It will be reviewed by an administrator.",
        "id": request_obj.id,
    })


@staff_member_required
def magic_second_floor_pending_requests(request):
    pending_requests = MagicSecondFloorRequest.objects.filter(
        status=MagicSecondFloorRequest.PENDING,
    ).order_by("start", "created_at")

    pending_list = list(pending_requests)
    pending_ids = [request_obj.id for request_obj in pending_list]
    pending_by_id = {request_obj.id: request_obj for request_obj in pending_list}
    adjacency = {request_obj.id: set() for request_obj in pending_list}
    overlap_by_id = {}

    for request_obj in pending_list:
        overlaps = list(_magic_overlaps(request_obj))
        overlap_by_id[request_obj.id] = overlaps
        for overlap in overlaps:
            if overlap.id in pending_by_id:
                adjacency[request_obj.id].add(overlap.id)
                adjacency[overlap.id].add(request_obj.id)

    overlap_color_by_id = {}
    seen = set()
    group_index = 0
    for request_id in pending_ids:
        if request_id in seen:
            continue

        stack = [request_id]
        component = []
        seen.add(request_id)
        while stack:
            current_id = stack.pop()
            component.append(current_id)
            for related_id in adjacency[current_id]:
                if related_id not in seen:
                    seen.add(related_id)
                    stack.append(related_id)

        has_external_overlap = any(
            overlap.status == MagicSecondFloorRequest.APPROVED
            for component_id in component
            for overlap in overlap_by_id[component_id]
        )
        if len(component) > 1 or has_external_overlap:
            color = _magic_overlap_group_color(group_index)
            group_index += 1
            for component_id in component:
                if overlap_by_id[component_id]:
                    overlap_color_by_id[component_id] = color

    pending_items = []
    for request_obj in pending_list:
        overlaps = overlap_by_id[request_obj.id]
        pending_items.append({
            "request": request_obj,
            "overlaps": overlaps,
            "overlap_color": overlap_color_by_id.get(request_obj.id),
        })

    return render(request, "magic_second_floor_pending.html", {
        "pending_items": pending_items,
    })


@staff_member_required
@require_POST
def approve_magic_second_floor_request(request, request_id):
    request_obj = get_object_or_404(
        MagicSecondFloorRequest,
        id=request_id,
        status=MagicSecondFloorRequest.PENDING,
    )

    request_obj.status = MagicSecondFloorRequest.APPROVED
    request_obj.reviewed_by = request.user
    request_obj.reviewed_at = timezone.now()
    request_obj.rejection_reason = ""
    request_obj.save()

    _send_magic_request_email(request_obj, approved=True)

    messages.success(request, "Request approved and email sent.")
    return redirect("magic_second_floor_pending")


@staff_member_required
@require_POST
def reject_magic_second_floor_request(request, request_id):
    request_obj = get_object_or_404(
        MagicSecondFloorRequest,
        id=request_id,
        status=MagicSecondFloorRequest.PENDING,
    )
    form = MagicSecondFloorRejectForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Rejection reason is required.")
        return redirect("magic_second_floor_pending")

    reason = form.cleaned_data["rejection_reason"]
    request_obj.status = MagicSecondFloorRequest.REJECTED
    request_obj.reviewed_by = request.user
    request_obj.reviewed_at = timezone.now()
    request_obj.rejection_reason = reason
    request_obj.save()

    _send_magic_request_email(request_obj, approved=False, reason=reason)

    messages.success(request, "Request rejected and email sent.")
    return redirect("magic_second_floor_pending")
