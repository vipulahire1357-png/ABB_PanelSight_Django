from common.security.permissions import permitted, role_for

PAGES = (
    {"name": "setup", "title": "Inspection Setup", "icon": "sliders",
     "description": "Prepare the configuration for future panel inspections.",
     "empty": "No inspection setup configured"},
    {"name": "inspection", "title": "Inspection", "icon": "scan",
     "description": "Access the workspace for electrical panel inspections.",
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
            {**page, "active": page["name"] == current}
            for page in PAGES if permitted(user, page["name"])
        ],
    }
