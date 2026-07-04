import { PrdEditor } from "@/components/prd-editor";

export const metadata = { title: "New PRD — Forge" };

/**New PRD editor page (VAL-REQ-002/003/004/005).*/

export default function NewPrdPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">New PRD</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Write a Product Requirements Document with markdown, structured
          fields, and a required title.
        </p>
      </div>
      <PrdEditor mode="create" />
    </div>
  );
}
