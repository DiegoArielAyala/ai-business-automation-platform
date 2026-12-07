from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import render


def health(request):
    database_ok = True
    try:
        connection.ensure_connection()
    except Exception:
        database_ok = False

    status = 200 if database_ok else 503
    return JsonResponse(
        {"status": "ok" if database_ok else "error", "database": database_ok}, status=status
    )


@login_required
def dashboard(request):
    return render(request, "core/dashboard.html", {"organization": request.organization})
