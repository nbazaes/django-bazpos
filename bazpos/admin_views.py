from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.contrib import admin
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.shortcuts import render

from gerenteApp.models import RequestLog, StoreConfig

WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def _store_zone():
    tz_name = StoreConfig.current().timezone or "America/Santiago"
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def admin_logs(request):
    if not request.user.is_superuser:
        return HttpResponseForbidden("Solo superusuarios.")

    query = request.GET.get("q", "").strip()
    method = request.GET.get("method", "").strip().upper()
    status_filter = request.GET.get("status", "").strip().lower()

    qs = RequestLog.objects.all()

    if query:
        qs = qs.filter(
            Q(path__icontains=query)
            | Q(query_string__icontains=query)
            | Q(username__icontains=query)
            | Q(ip__icontains=query)
        )

    if method == "WRITES":
        qs = qs.filter(method__in=WRITE_METHODS)
    elif method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        qs = qs.filter(method=method)
    else:
        method = ""

    if status_filter == "2xx":
        qs = qs.filter(status_code__gte=200, status_code__lt=300)
    elif status_filter == "4xx":
        qs = qs.filter(status_code__gte=400, status_code__lt=500)
    elif status_filter == "5xx":
        qs = qs.filter(status_code__gte=500)
    elif status_filter == "errors":
        qs = qs.filter(status_code__gte=400)
    else:
        status_filter = ""

    paginator = Paginator(qs, 50)
    page_obj = paginator.get_page(request.GET.get("page"))

    tz = _store_zone()
    logs = []
    for entry in page_obj.object_list:
        local_dt = entry.timestamp.astimezone(tz)
        full_path = f"{entry.path}?{entry.query_string}" if entry.query_string else entry.path
        logs.append({
            "time": local_dt.strftime("%d/%m/%Y %H:%M:%S"),
            "username": entry.username or "—",
            "method": entry.method,
            "path": full_path,
            "status": entry.status_code,
            "elapsed_ms": entry.elapsed_ms,
            "size": entry.response_size,
            "ip": entry.ip or "—",
        })

    return render(request, "admin/logs.html", {
        **admin.site.each_context(request),
        "logs": logs,
        "page_obj": page_obj,
        "total_count": paginator.count,
        "query": query,
        "method": method,
        "status_filter": status_filter,
        "title": "Logs de solicitudes",
    })
