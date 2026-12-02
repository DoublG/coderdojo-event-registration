{% load static %}// The chat's service worker (conversations.pwa, DATA_MODEL_MESSAGES.md §32,
// phase 6), served from /sw.js and registered for /chat/. It only shows the
// pushes conversations.push sends and opens the chat when one is tapped: no
// caching, no offline pages.
"use strict";

self.addEventListener("install", function () {
  self.skipWaiting();
});

self.addEventListener("activate", function (event) {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", function (event) {
  var data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (error) {
    data = { body: event.data ? event.data.text() : "" };
  }
  event.waitUntil(
    self.registration.showNotification(data.title || "CoderDojo", {
      body: data.body || "",
      tag: data.tag || undefined,
      renotify: Boolean(data.tag),
      icon: "{% static 'core/img/app/icon-192.png' %}",
      badge: "{% static 'core/img/favicon-32x32.png' %}",
      data: { url: data.url || "/chat/" },
    })
  );
});

self.addEventListener("notificationclick", function (event) {
  event.notification.close();
  var target = (event.notification.data && event.notification.data.url) || "/chat/";
  var url = new URL(target, self.location.origin);
  if (url.origin !== self.location.origin) url = new URL("/chat/", self.location.origin);
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (windows) {
      for (var i = 0; i < windows.length; i++) {
        if (windows[i].url === url.href && "focus" in windows[i]) return windows[i].focus();
      }
      return self.clients.openWindow(url.href);
    })
  );
});
