from django.http import HttpResponse, JsonResponse
from django.shortcuts import render


def manifest_view(request):
    from apps.hostels.models import SiteConfiguration

    cfg = SiteConfiguration.get_solo()
    brand = (cfg.site_name or "HostelFlow").strip()
    tagline = (cfg.tagline or "Hostel Manager").strip()
    manifest = {
        "name": f"{brand} - {tagline}",
        "short_name": brand[:24],
        "description": "Mobile-first hostel rent, room occupancy, and debtors tracker.",
        "start_url": "/dashboard/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#0F172A",
        "theme_color": "#0F766E",
        "icons": [
            {
                "src": "/static/pwa/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/static/pwa/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/static/pwa/icon.svg",
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any",
            },
        ],
    }
    return JsonResponse(manifest, content_type="application/manifest+json")


def service_worker_view(request):
    sw_js = """
const STATIC_CACHE = 'hostelflow-static-v6';
const OFFLINE_URL = '/offline/';

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(STATIC_CACHE).then((cache) => cache.addAll([
      OFFLINE_URL,
      '/static/pwa/icon.svg',
      '/static/pwa/icon-192.png',
      '/static/pwa/badge-96.png',
      '/static/pwa/splash-1284x2778.png',
    ]))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) => k !== STATIC_CACHE)
          .map((k) => caches.delete(k))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);

  // Stale-while-revalidate for static assets for instant sub-second loads
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      caches.open(STATIC_CACHE).then((cache) =>
        cache.match(request).then((cached) => {
          const networkFetch = fetch(request)
            .then((resp) => {
              if (resp.ok) cache.put(request, resp.clone());
              return resp;
            })
            .catch(() => cached);
          return cached || networkFetch;
        })
      )
    );
    return;
  }

  // Never cache authenticated HTML pages; serve offline fallback when disconnected
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request).catch(() => caches.match(OFFLINE_URL))
    );
  }
});

// True Background Web Push Notifications (VAPID) + Closed-App Icon Badge
self.addEventListener('push', (event) => {
  let data = { title: 'HostelFlow', body: 'You have a new update.', url: '/dashboard/', tag: 'hf-general', badge: 0 };
  try {
    if (event.data) {
      data = Object.assign(data, event.data.json());
    }
  } catch (e) {
    if (event.data) data.body = event.data.text();
  }
  event.waitUntil((async () => {
    await self.registration.showNotification(data.title || 'HostelFlow', {
      body: data.body || '',
      icon: '/static/pwa/icon-192.png',
      badge: '/static/pwa/badge-96.png',
      tag: data.tag || 'hf-general',
      renotify: true,
      data: { url: data.url || '/dashboard/' },
      vibrate: [100, 50, 100],
    });
    if ('setAppBadge' in self.navigator) {
      const badgeCount = Number(data.badge || 0);
      if (badgeCount > 0) {
        await self.navigator.setAppBadge(badgeCount).catch(() => {});
      } else if ('clearAppBadge' in self.navigator) {
        await self.navigator.clearAppBadge().catch(() => {});
      }
    }
  })());
});

self.addEventListener('pushsubscriptionchange', (event) => {
  event.waitUntil((async () => {
    try {
      const sub = await self.registration.pushManager.subscribe(
        event.oldSubscription ? event.oldSubscription.options : { userVisibleOnly: true }
      );
      await fetch('/notifications/push/subscribe/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify(sub.toJSON()),
      });
    } catch (e) {}
  })());
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || '/dashboard/';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if ('focus' in client) {
          client.navigate(targetUrl);
          return client.focus();
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
    })
  );
});
""".strip()
    response = HttpResponse(sw_js, content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


def offline_view(request):
    return render(request, "pwa/offline.html")
