import { PlaceholderSection } from "@/components/placeholder";

export const metadata = { title: "Audit — Forge" };

/**Placeholder for the Governance & Audit Layer (M6). Reachable from main nav.*/

export default function AuditPage() {
  return (
    <PlaceholderSection
      title="Audit"
      milestone="M6 — Governance & Audit Layer"
      description="Full traceability from PRD to merged PR, immutable audit log, configurable approval gates, Langfuse LLM tracing, and OpenTelemetry distributed tracing."
    />
  );
}
