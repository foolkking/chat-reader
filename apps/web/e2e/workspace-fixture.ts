import type { Page } from "@playwright/test";

export const tabletUserId = "00000000-0000-4000-8000-00000000000a";
export const tabletSession = {
  authenticated: true, principal_id: `user:${tabletUserId}`, user_id: tabletUserId,
  inactivity_expires_at: "2099-01-01T00:00:00Z", auth_mode: "multi_account",
  email: "reader@example.test", display_name: "Test reader", role: "USER",
  registration_mode: "CLOSED", password_reset_available: false,
};

export async function mockWorkspace(page: Page) {
  await page.route("**/api/**", async (route) => {
    const pathname = new URL(route.request().url()).pathname;
    if (pathname === "/api/auth/session") return route.fulfill({ json: tabletSession });
    if (pathname === "/api/auth/setup/status") return route.fulfill({ json: { setup_required: false, registration_mode: "CLOSED" } });
    if (pathname === "/api/offline/catalog") return route.fulfill({ json: { conversations: [], projects: [], catalog_revision: "synthetic" } });
    if (pathname === "/api/preferences") return route.fulfill({ json: {
      theme_mode: "light", locale_mode: "en-US", reader_width_mode: "standard",
      reader_density_mode: "comfortable", reader_font_size_px: 17, section_toc_mode: "visible",
      conversation_sort_mode: "recent_read", conversation_sort_direction: "desc",
      project_sort_mode: "custom", project_sort_direction: "asc",
      created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
    } });
    if (["/api/conversations", "/api/projects", "/api/recent-items", "/api/tasks/active", "/api/content-cleanup/scans/pending"].includes(pathname)) return route.fulfill({ json: [] });
    return route.fulfill({ json: {} });
  });
}
