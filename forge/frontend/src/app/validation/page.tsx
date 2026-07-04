import { PlaceholderSection } from "@/components/placeholder";

export const metadata = { title: "Validation — Forge" };

/**Placeholder for the Validator/Feedback Loop (M5). Reachable from main nav.*/

export default function ValidationPage() {
  return (
    <PlaceholderSection
      title="Validation"
      milestone="M5 — Validator / Feedback Loop"
      description="Automated validation runs unit/integration tests, lint, typecheck, deterministic SAST (Bandit + ESLint security), and Playwright QA. Failures auto-generate follow-up Work Orders."
    />
  );
}
