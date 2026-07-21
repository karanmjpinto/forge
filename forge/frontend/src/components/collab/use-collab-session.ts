"use client";

import { useEffect, useRef, useState } from "react";
import { createCollabSession, type CollabSession } from "@/lib/collab";

/**React hook that creates a CollabSession for the given document name
 * and destroys it on unmount.
 *
 * The session is created once per `docName` and kept stable across
 * re-renders. When the component unmounts (or `docName` changes), the
 * previous session is destroyed (closing the WebSocket connection and
 * freeing Yjs resources — graceful disconnection, VAL-COLLAB-010).
 */

export function useCollabSession(
  docName: string | null,
  options: { textKey?: string } = {},
): CollabSession | null {
  const [session, setSession] = useState<CollabSession | null>(null);
  const sessionRef = useRef<CollabSession | null>(null);

  useEffect(() => {
    if (!docName) {
      if (sessionRef.current) {
        sessionRef.current.destroy();
        sessionRef.current = null;
        setSession(null);
      }
      return;
    }
    // Avoid recreating the session if docName hasn't changed.
    if (sessionRef.current && sessionRef.current.docName === docName) {
      return;
    }
    // Destroy any previous session.
    if (sessionRef.current) {
      sessionRef.current.destroy();
      sessionRef.current = null;
    }
    const s = createCollabSession(docName, { textKey: options.textKey });
    sessionRef.current = s;
    setSession(s);
    return () => {
      if (sessionRef.current) {
        sessionRef.current.destroy();
        sessionRef.current = null;
        setSession(null);
      }
    };
  }, [docName, options.textKey]);

  return session;
}
