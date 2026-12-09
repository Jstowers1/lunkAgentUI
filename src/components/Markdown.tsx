import { useMemo, type ReactNode } from "react";
import { renderMarkdown } from "./markdown";
import "./markdown.css";

export { escapeHtml, renderInline, renderMarkdown, sanitizeUrl } from "./markdown";

type Props = {
  /**Markdown source for the message.*/
  text?: string;
  /**Alias for text, handy when a message object is spread into the component.*/
  content?: string;
  children?: ReactNode;
  className?: string;
};

/**Render chat/agent markdown as safe, styled HTML.*/
export function Markdown({
  text,
  content,
  children,
  className,
}: Props) {
  const source =
    text ??
    content ??
    (typeof children === "string" ? children : "");

  const html = useMemo(() => renderMarkdown(source), [source]);

  return (
    <div
      className={"markdown-body" + (className ? ` ${className}` : "")}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

export default Markdown;
