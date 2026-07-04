import ReactMarkdown from "react-markdown";

/**Render markdown content as HTML (used in PRD detail view + live preview).*/
export function MarkdownView({ content }: { content: string }) {
  return (
    <div className="prose-forge">
      <ReactMarkdown>{content}</ReactMarkdown>
    </div>
  );
}
