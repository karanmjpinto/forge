import Link from "next/link";
import { NAV_SECTIONS } from "@/lib/nav-sections";

/**Forge dashboard / home. Loads without auth (VAL-CROSS-018) and
 * identifies the app as Forge with links to all six major sections.*/

export default function Home() {
  return (
    <div className="flex flex-col gap-8">
      <section className="rounded-lg border border-neutral-800 bg-gradient-to-br from-neutral-900 to-neutral-950 p-8">
        <h1 className="text-3xl font-bold tracking-tight">Forge</h1>
        <p className="mt-2 max-w-2xl text-neutral-400">
          AI-native software factory. Turn business intent into governed,
          auditable, production-grade code through a pipeline of Requirements,
          Blueprints, Work Orders, Multi-Agent Execution, and Validation — all
          grounded in a persistent knowledge graph.
        </p>
        <div className="mt-6 flex flex-wrap gap-3">
          <Link
            href="/requirements"
            className="inline-flex h-10 items-center justify-center rounded-md bg-orange-500 px-5 text-sm font-medium text-white transition-colors hover:bg-orange-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950"
          >
            Open Requirements
          </Link>
          <Link
            href="/tasks"
            className="inline-flex h-10 items-center justify-center rounded-md border border-neutral-700 px-5 text-sm font-medium text-neutral-200 transition-colors hover:border-neutral-600 hover:bg-neutral-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950"
          >
            Task Board
          </Link>
        </div>
      </section>

      <section>
        <h2 className="mb-4 text-lg font-semibold">Sections</h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {NAV_SECTIONS.map((section) => (
            <Link
              key={section.href}
              href={section.href}
              className="group rounded-lg border border-neutral-800 bg-neutral-900 p-5 transition-colors hover:border-orange-500/50 hover:bg-neutral-800/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950"
            >
              <div className="flex items-center justify-between">
                <span className="font-medium">{section.label}</span>
                <span
                  aria-hidden
                  className="text-neutral-600 transition-transform group-hover:translate-x-0.5 group-hover:text-orange-400"
                >
                  →
                </span>
              </div>
              <p className="mt-1 text-sm text-neutral-500">
                {section.href === "/requirements"
                  ? "Create and manage PRDs."
                  : section.href === "/audit"
                    ? "Traceability, approval gates, scanner provenance."
                    : "Not yet implemented — placeholder."}
              </p>
            </Link>
          ))}
        </div>
      </section>
    </div>
  );
}
