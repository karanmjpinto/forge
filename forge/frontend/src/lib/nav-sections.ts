/**The six major Forge sections. Shared between the server-rendered home
 * page and the client-rendered MainNav. Kept in a plain (non-client)
 * module so server components can import it.*/

export const NAV_SECTIONS = [
  { href: "/requirements", label: "Requirements" },
  { href: "/blueprints", label: "Blueprints" },
  { href: "/work-orders", label: "Work Orders" },
  { href: "/agents", label: "Agents" },
  { href: "/validation", label: "Validation" },
  { href: "/audit", label: "Audit" },
] as const;

export type NavSection = (typeof NAV_SECTIONS)[number];
