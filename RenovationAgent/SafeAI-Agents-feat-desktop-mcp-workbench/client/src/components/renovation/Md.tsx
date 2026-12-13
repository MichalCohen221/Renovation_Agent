import ReactMarkdown from "react-markdown";

/** Markdown text whose links open in a new tab. */
export function Md({ text }: { text: string }) {
  return (
    <div className="rn-md">
      <ReactMarkdown
        components={{
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
          ),
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
