"use client";

import { useEffect, useRef, useState, useImperativeHandle, forwardRef } from "react";
import type { CollabSession, PresenceState } from "@/lib/collab";

/**Collaborative text editor bound to a Yjs Y.Text via a plain textarea.
 *
 * The editor keeps the textarea value in sync with the shared Y.Text:
 * local edits update the Y.Text (which propagates to other clients via
 * the y-websocket provider), and remote updates from the Y.Text are
 * written back to the textarea.
 *
 * Live cursors (VAL-COLLAB-003) are rendered as an overlay above the
 * textarea. Each remote user's cursor is shown as a colored vertical
 * bar with their name label. Cursor positions are broadcast via the
 * Yjs awareness protocol.
 *
 * CRDT merge correctness (VAL-COLLAB-009) is handled by Yjs itself:
 * concurrent edits to the same Y.Text are merged without conflicts.
 * The textarea-to-Y.Text binding uses insert/delete deltas (not full
 * text replacement) so concurrent edits don't overwrite each other.
 *
 * Graceful disconnection (VAL-COLLAB-010): when a remote user
 * disconnects, their cursor disappears from the overlay automatically
 * (the awareness protocol removes their state on disconnect).
 */

export interface CollaborativeEditorHandle {
  /**Focus the textarea.*/
  focus: () => void;
  /**Insert text at the current cursor position (used by tests).*/
  insertAtCursor: (text: string) => void;
  /**Get the current text content.*/
  getValue: () => string;
}

interface CollaborativeEditorProps {
  session: CollabSession;
  /**Label for the textarea (accessibility).*/
  label?: string;
  /**HTML id for the textarea element.*/
  id?: string;
  /**Placeholder text.*/
  placeholder?: string;
  /**Number of rows for the textarea.*/
  rows?: number;
  /**Optional className override.*/
  className?: string;
  /**Called whenever the text content changes (local or remote).*/
  onChange?: (value: string) => void;
}

export const CollaborativeEditor = forwardRef<
  CollaborativeEditorHandle,
  CollaborativeEditorProps
>(function CollaborativeEditor(
  { session, label, id, placeholder, rows = 12, className, onChange },
  ref,
) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [value, setValue] = useState<string>(() => session.text.toString());
  const [remoteCursors, setRemoteCursors] = useState<
    Map<number, PresenceState>
  >(() => new Map());
  // Track the last selection we sent to awareness to avoid spamming.
  const lastSentSelectionRef = useRef<string>("");

  // Initial sync: write the current Y.Text content to the textarea.
  useEffect(() => {
    setValue(session.text.toString());
  }, [session]);

  // Subscribe to Y.Text changes and update the textarea (unless we
  // initiated the change locally).
  useEffect(() => {
    const handler = () => {
      const newText = session.text.toString();
      setValue(newText);
      onChange?.(newText);
    };
    session.text.observe(handler);
    return () => {
      session.text.unobserve(handler);
    };
  }, [session, onChange]);

  // Subscribe to awareness changes to update the cursor overlay.
  useEffect(() => {
    const unsub = session.onPresenceChange(() => {
      const states = session.getPresenceStates();
      // Only show remote cursors (not the local user's own cursor).
      const remote = new Map<number, PresenceState>();
      for (const [clientId, state] of states.entries()) {
        if (state.user.id !== session.user.id) {
          remote.set(clientId, state);
        }
      }
      setRemoteCursors(remote);
    });
    // Poll briefly as a fallback.
    const interval = setInterval(() => {
      const states = session.getPresenceStates();
      const remote = new Map<number, PresenceState>();
      for (const [clientId, state] of states.entries()) {
        if (state.user.id !== session.user.id) {
          remote.set(clientId, state);
        }
      }
      setRemoteCursors(remote);
    }, 1000);
    return () => {
      unsub();
      clearInterval(interval);
    };
  }, [session]);

  // Compute character coordinates (in pixels) from a character index
  // in the textarea, for cursor overlay positioning.
  function getCaretCoordinates(
    textarea: HTMLTextAreaElement,
    charIndex: number,
  ): { x: number; y: number; height: number } {
    // Mirror div technique: clone the textarea's content up to the
    // caret into a hidden div with identical typography, then measure
    // the caret position. This is the standard approach for computing
    // caret pixel coordinates in a textarea.
    const mirror = document.createElement("div");
    const style = window.getComputedStyle(textarea);
    const props = [
      "boxSizing",
      "width",
      "height",
      "overflowX",
      "overflowY",
      "borderTopWidth",
      "borderRightWidth",
      "borderBottomWidth",
      "borderLeftWidth",
      "paddingTop",
      "paddingRight",
      "paddingBottom",
      "paddingLeft",
      "fontStyle",
      "fontVariant",
      "fontWeight",
      "fontStretch",
      "fontSize",
      "fontSizeAdjust",
      "lineHeight",
      "fontFamily",
      "textAlign",
      "textTransform",
      "textIndent",
      "textDecoration",
      "letterSpacing",
      "wordSpacing",
      "whiteSpace",
      "wordBreak",
      "tabSize",
    ];
    for (const prop of props) {
      // @ts-expect-error: indexing CSSStyleDeclaration by string
      mirror.style[prop] = style[prop];
    }
    mirror.style.position = "absolute";
    mirror.style.visibility = "hidden";
    mirror.style.whiteSpace = "pre-wrap";
    mirror.style.wordWrap = "break-word";
    mirror.style.top = "0";
    mirror.style.left = "0";
    const text = textarea.value.slice(0, charIndex);
    mirror.textContent = text;
    const span = document.createElement("span");
    span.textContent = textarea.value.slice(charIndex) || ".";
    mirror.appendChild(span);
    document.body.appendChild(mirror);
    const rect = textarea.getBoundingClientRect();
    const mirrorRect = mirror.getBoundingClientRect();
    const spanRect = span.getBoundingClientRect();
    const x = spanRect.left - mirrorRect.left;
    const y = spanRect.top - mirrorRect.top;
    const height = parseFloat(style.lineHeight) || spanRect.height;
    document.body.removeChild(mirror);
    void rect;
    return { x, y, height };
  }

  function handleSelect(e: React.SyntheticEvent<HTMLTextAreaElement>) {
    const textarea = e.currentTarget;
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    const selKey = `${start}:${end}`;
    if (selKey === lastSentSelectionRef.current) return;
    lastSentSelectionRef.current = selKey;
    session.setCursor(start, start !== end ? { start, end } : null);
  }

  function handleFocus() {
    session.setEditing(true);
  }

  function handleBlur() {
    session.setEditing(false);
    session.setCursor(null);
    lastSentSelectionRef.current = "";
  }

  function handleChange(e: React.ChangeEvent<HTMLTextAreaElement>) {
    const textarea = e.currentTarget;
    const newValue = textarea.value;
    const oldValue = session.text.toString();
    // Compute the minimal diff and apply it to the Y.Text. This
    // preserves concurrent edits from other users (CRDT merge).
    const newStart = textarea.selectionStart;
    // Find the common prefix length.
    let prefixLen = 0;
    const minLen = Math.min(oldValue.length, newValue.length);
    while (
      prefixLen < minLen &&
      oldValue[prefixLen] === newValue[prefixLen]
    ) {
      prefixLen++;
    }
    // Find the common suffix length.
    let suffixLen = 0;
    while (
      suffixLen < minLen - prefixLen &&
      oldValue[oldValue.length - 1 - suffixLen] ===
        newValue[newValue.length - 1 - suffixLen]
    ) {
      suffixLen++;
    }
    const deletedText = oldValue.slice(
      prefixLen,
      oldValue.length - suffixLen,
    );
    const insertedText = newValue.slice(
      prefixLen,
      newValue.length - suffixLen,
    );
    // Apply the diff to the Y.Text in a single transaction.
    session.doc.transact(() => {
      if (deletedText.length > 0) {
        session.text.delete(prefixLen, deletedText.length);
      }
      if (insertedText.length > 0) {
        session.text.insert(prefixLen, insertedText);
      }
    }, session.user.id);
    // Restore the cursor position (transact may have moved it).
    try {
      textarea.setSelectionRange(newStart, newStart);
    } catch {
      // ignore
    }
    // Update local state immediately for responsive UI.
    setValue(newValue);
    onChange?.(newValue);
    // Notify presence that we're editing.
    session.setEditing(true);
    session.setCursor(newStart);
  }

  useImperativeHandle(ref, () => ({
    focus: () => textareaRef.current?.focus(),
    insertAtCursor: (text: string) => {
      const textarea = textareaRef.current;
      if (!textarea) return;
      const start = textarea.selectionStart;
      const end = textarea.selectionEnd;
      const newValue =
        value.slice(0, start) + text + value.slice(end);
      session.doc.transact(() => {
        session.text.delete(start, end - start);
        session.text.insert(start, text);
      }, session.user.id);
      setValue(newValue);
      onChange?.(newValue);
      requestAnimationFrame(() => {
        textarea.setSelectionRange(start + text.length, start + text.length);
        textarea.focus();
      });
    },
    getValue: () => session.text.toString(),
  }));

  // Compute cursor overlay positions for remote users.
  const cursorOverlays = (() => {
    if (!textareaRef.current) return [];
    const items: Array<{
      key: string;
      x: number;
      y: number;
      height: number;
      name: string;
      color: string;
      hasSelection: boolean;
    }> = [];
    for (const [clientId, state] of remoteCursors.entries()) {
      if (state.cursor == null) continue;
      const coords = getCaretCoordinates(textareaRef.current, state.cursor);
      items.push({
        key: String(clientId),
        x: coords.x,
        y: coords.y,
        height: coords.height,
        name: state.user.name,
        color: state.user.color,
        hasSelection:
          state.selection != null &&
          state.selection.start !== state.selection.end,
      });
    }
    return items;
  })();

  return (
    <div className="relative">
      {label && (
        <label
          htmlFor={id}
          className="mb-1 block text-sm font-medium text-neutral-200"
        >
          {label}
        </label>
      )}
      <div className="relative">
        <textarea
          ref={textareaRef}
          id={id}
          value={value}
          onChange={handleChange}
          onSelect={handleSelect}
          onFocus={handleFocus}
          onBlur={handleBlur}
          placeholder={placeholder}
          rows={rows}
          aria-label={label ?? "Collaborative text editor"}
          className={`w-full rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 font-mono text-sm text-neutral-100 placeholder:text-neutral-600 focus:border-orange-500 focus:outline-none focus:ring-1 focus:ring-orange-500 ${
            className ?? ""
          }`}
        />
        {/* Live cursor overlay (VAL-COLLAB-003) */}
        {cursorOverlays.map((c) => (
          <div
            key={c.key}
            className="pointer-events-none absolute"
            style={{
              left: `${c.x + 12}px`, // +12 for textarea padding
              top: `${c.y + 8}px`, // +8 for textarea padding
              height: `${c.height}px`,
            }}
            aria-hidden
          >
            <div
              className="w-0.5 animate-pulse"
              style={{
                height: "100%",
                backgroundColor: c.color,
              }}
            />
            <div
              className="absolute -top-4 left-0 whitespace-nowrap rounded px-1 text-[10px] font-medium text-white"
              style={{ backgroundColor: c.color }}
            >
              {c.name}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
});
