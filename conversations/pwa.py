"""The chat as an app on the phone (DATA_MODEL_MESSAGES.md §32, phase 6):
the web-app manifest ("Add to home screen" opens /chat/ without the
browser's bars) and the service worker that shows the pushes
(`conversations.push`). Both are served from the site's root: a service
worker only controls pages under its own path, and the chat lives at
/chat/. Neither needs a login, and neither holds anything personal."""

import json

from django.http import HttpRequest, HttpResponse
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET


@require_GET
def service_worker(request: HttpRequest) -> HttpResponse:
    response = HttpResponse(render_to_string("conversations/pwa/sw.js"), content_type="text/javascript")
    # A browser checks for a new service worker on every visit; never from a cache.
    response["Cache-Control"] = "no-cache"
    return response


@require_GET
def manifest(request: HttpRequest) -> HttpResponse:
    data = {
        "name": "CoderDojo Belgium",
        "short_name": "CoderDojo",
        "description": _("Chat with your dojo"),
        "lang": get_language(),
        "start_url": reverse("chat_home"),
        "scope": "/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#ffffff",
        "icons": [
            {"src": static("core/img/app/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("core/img/app/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {
                "src": static("core/img/app/icon-maskable-512.png"),
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
    }
    response = HttpResponse(json.dumps(data), content_type="application/manifest+json")
    response["Cache-Control"] = "public, max-age=86400"
    return response
