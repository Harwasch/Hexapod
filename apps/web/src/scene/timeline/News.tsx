import { X } from "lucide-react";
import { MarkIcon } from "./icons";
import type { Mark } from "./marks";
import { clock } from "./times";

/** An alert just happened. Pressing it goes there on the line. */
export function News({
  mark,
  camera,
  onOpen,
  onClose,
}: {
  mark: Mark;
  camera?: string;
  onOpen: () => void;
  onClose: () => void;
}) {
  return (
    <div className="line-news" role="status">
      <button className="open" onClick={onOpen}>
        <MarkIcon icon={mark.icon} />
        <span>
          <strong>{mark.text}</strong>
          {[clock(mark.t), camera].filter(Boolean).join(" · ")}
        </span>
      </button>
      <button aria-label="Dismiss" onClick={onClose}>
        <X />
      </button>
    </div>
  );
}
