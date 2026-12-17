

"""
CivicTrack complaint service.
Validation and employee workflow rules.
"""

from models.complaint import (
    create_complaint,
    get_all_complaints,
    get_user_complaints,
    get_user_complaint,
    get_user_complaint_updates,
    get_complaint_image as get_complaint_image_record,
    get_complaint_statistics,
    get_employee_dashboard,
    get_complaint_updates,
    perform_employee_action,
    get_public_complaint_tracking,
)

from services import geocoding_service, image_service

ALLOWED_CATEGORIES = {
    "Road Damage",
    "Streetlight",
    "Water Leakage",
    "Drainage",
    "Women's Safety",
    "Garbage",
    "Other",
}


def validate_text(data, field, max_length):

    value = data.get(field)

    if not isinstance(value, str):
        raise ValueError(f"{field} must be text.")

    value = value.strip()

    if not value:
        raise ValueError(f"{field} is required.")

    if len(value) > max_length:
        raise ValueError(
            f"{field} must not exceed {max_length} characters."
        )

    return value


def _submitted_coordinates(data):
    """Validated map-picked coordinates, or None when not supplied."""

    raw_latitude = data.get("latitude")
    raw_longitude = data.get("longitude")

    if raw_latitude in (None, "") and raw_longitude in (None, ""):
        return None

    coordinates = geocoding_service.valid_coordinates(
        raw_latitude,
        raw_longitude,
    )

    if coordinates is None:
        raise ValueError(
            "Invalid map coordinates. Select the location on the map again."
        )

    return coordinates


def submit_complaint(data, user_id=None):

    if not isinstance(data, dict):
        raise ValueError("Invalid complaint data.")

    title = validate_text(data, "title", 80)
    category = validate_text(data, "category", 40)
    location = validate_text(data, "location", 120)
    description = validate_text(data, "description", 1000)

    if category not in ALLOWED_CATEGORIES:
        raise ValueError("Invalid complaint category.")

    # Validate/decode evidence before touching the filesystem. The
    # original filenames are display metadata only; storage names are
    # generated server-side.
    processed_images = image_service.process_photos(
        data.get("photos")
    )

    complaint_data = {
        "title": title,
        "category": category,
        "location": location,
        "description": description,
    }

    coordinates = _submitted_coordinates(data)

    if coordinates is not None:
        # The citizen picked the point on the map: that is the most
        # precise location available.
        complaint_data.update({
            "latitude": coordinates[0],
            "longitude": coordinates[1],
            "location_accuracy": "coordinates",
            "location_source": "map-picker",
        })

    elif geocoding_service.geocoding_enabled():
        # Best effort. Geocoding failures (offline, rate limited, no
        # match) leave the complaint unmapped but must never prevent
        # the citizen from submitting it.
        try:
            resolved = geocoding_service.geocode_location(location)
        except Exception:
            resolved = None

        if resolved:
            complaint_data.update({
                "latitude": resolved["latitude"],
                "longitude": resolved["longitude"],
                "location_accuracy": resolved["accuracy"],
                "location_source": resolved["source"],
            })

    stored_paths = []

    if processed_images:
        stored_paths = image_service.store_images(processed_images)

    try:
        return create_complaint(
            complaint_data,
            user_id=user_id,
            images=image_service.metadata_for_database(
                processed_images
            ),
        )
    except Exception:
        # Never leave orphaned evidence files when the DB insert fails.
        image_service.remove_images(stored_paths)
        raise


def list_complaints():
    return get_all_complaints()


def get_citizen_complaints(user_id):
    return get_user_complaints(user_id)


def get_citizen_complaint(user_id, complaint_id):
    return get_user_complaint(user_id, complaint_id)


def get_citizen_complaint_updates(user_id, complaint_id):
    return get_user_complaint_updates(user_id, complaint_id)


def get_dashboard_statistics():
    return get_complaint_statistics()


def get_employee_data(department):
    return get_employee_dashboard(department)


def get_employee_history(complaint_id, department):
    return get_complaint_updates(complaint_id, department)


def employee_action(
    complaint_id,
    action,
    employee_name,
    department,
    message="",
):

    if not isinstance(message, str):
        raise ValueError("Message must be text.")

    if len(message) > 1000:
        raise ValueError("Message must not exceed 1000 characters.")

    return perform_employee_action(
        complaint_id,
        action,
        employee_name,
        department,
        message,
    )


def get_public_tracking(reference):

    return get_public_complaint_tracking(reference)


def get_complaint_image(reference, image_id):

    return get_complaint_image_record(reference, image_id)
