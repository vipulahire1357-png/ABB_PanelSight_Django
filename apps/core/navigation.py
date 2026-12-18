from common.security.permissions import permitted, role_for

PAGES = (
    {"name": "setup", "title": "Inspection Setup", "icon": "sliders",
     "description": "Prepare a reference image for future inspection setup.",
     "empty": "No inspection setup configured"},
    {"name": "inspection", "title": "Inspection", "icon": "scan",
     "description": "Acquire and prepare a device image for inspection.",
     "empty": "No inspections available"},
    {"name": "results", "title": "Inspection Results & Review", "icon": "clipboard",
     "description": "Review inspection results and supporting evidence.",
     "empty": "No results available"},
    {"name": "history", "title": "Inspection History", "icon": "history",
     "description": "Access the administrative record of past inspections.",
     "empty": "No inspection history available"},
)


def navigation(request):
    user = getattr(request, "user", None)
    if user is None:
        return {"navigation_items": [], "application_role": None}
    current = getattr(getattr(request, "resolver_match", None), "url_name", None)
    return {
        "application_role": role_for(user),
        "navigation_items": [
            {**page, "active": page["name"] == current or (
                page["name"] == "setup" and current in {"reference_draft", "reference_detail"}) or (
                page["name"] == "inspection" and current in {"panel_workspace", "panel_progress"})}
            for page in PAGES if permitted(user, page["name"])
        ],
    }
