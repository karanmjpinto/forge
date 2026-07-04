import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MainNav } from "../nav";
import { NAV_SECTIONS } from "@/lib/nav-sections";

// usePathname is mocked in vitest.setup.ts to return "/". For active-state
// tests we override per-test via vi.mocked.
vi.mock("next/navigation", () => ({
  usePathname: () => "/requirements",
  useRouter: () => ({ push: vi.fn(), back: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

describe("MainNav", () => {
  it("renders all six major sections as links", () => {
    render(<MainNav />);
    for (const section of NAV_SECTIONS) {
      const link = screen.getByRole("link", { name: section.label });
      expect(link).toBeInTheDocument();
      expect(link).toHaveAttribute("href", section.href);
    }
    expect(NAV_SECTIONS).toHaveLength(6);
  });

  it("marks the active section with aria-current=page", () => {
    render(<MainNav />);
    const active = screen.getByRole("link", { name: "Requirements" });
    expect(active).toHaveAttribute("aria-current", "page");
  });

  it("renders a nav landmark with an accessible label", () => {
    render(<MainNav />);
    expect(screen.getByRole("navigation")).toHaveAttribute(
      "aria-label",
      "Main navigation",
    );
  });

  it("each nav link is keyboard focusable (anchor tag)", () => {
    render(<MainNav />);
    const links = screen.getAllByRole("link");
    for (const link of links) {
      expect(link.tagName).toBe("A");
      // Anchors are natively focusable via tab unless tabindex=-1
      expect(link).not.toHaveAttribute("tabindex", "-1");
    }
  });
});
