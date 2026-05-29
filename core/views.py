from django.http import JsonResponse


def home(request):
    """Simple landing endpoint to confirm the ARGOS project is running."""
    return JsonResponse({"project": "ARGOS", "status": "ok"})
