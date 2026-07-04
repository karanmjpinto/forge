"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { NAV_SECTIONS } from "@/lib/nav-sections";

/**The six major Forge sections. Each must be reachable from the main nav
 * (VAL-CROSS-019) and keyboard accessible (VAL-CROSS-022). Placeholder
 * pages exist for sections not yet implemented.*/

export function MainNav() {
  const pathname = usePathname();
  const isActive = (href: string) =>
    pathname === href || pathname.startsWith(`${href}/`);

  return (
    <nav
      aria-label="Main navigation"
      className="flex items-center gap-1 overflow-x-auto"
    >
      {NAV_SECTIONS.map((section) => {
        const active = isActive(section.href);
        return (
          <Link
            key={section.href}
            href={section.href}
            aria-current={active ? "page" : undefined}
            className={[
              "rounded-md px-3 py-1.5 text-sm font-medium transition-colors",
              "focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-1 focus-visible:ring-offset-neutral-900",
              active
                ? "bg-orange-500/15 text-orange-300"
                : "text-neutral-300 hover:bg-neutral-800 hover:text-white",
            ].join(" ")}
          >
            {section.label}
          </Link>
        );
      })}
    </nav>
  );
}
