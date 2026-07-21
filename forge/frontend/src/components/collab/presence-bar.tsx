"use client";

import { useEffect, useState } from "react";
import type { CollabSession, PresenceState } from "@/lib/collab";

/**Presence bar showing all users currently viewing/editing the
 * document (VAL-COLLAB-004). Each user is shown as a colored avatar
 * with their name. Users who are actively editing get an "editing"
 * label.
 *
 * The local user is always included. Remote users appear/disappear as
 * they connect/disconnect (graceful disconnect handling —
 * VAL-COLLAB-010).*/

interface PresenceBarProps {
  session: CollabSession;
}

function getInitials(name: string): string {
  const parts = name.trim().split(/[\s-]+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}

export function PresenceBar({ session }: PresenceBarProps) {
  const [presence, setPresence] = useState<Map<number, PresenceState>>(
    () => session.getPresenceStates(),
  );

  useEffect(() => {
    const unsub = session.onPresenceChange(() => {
      setPresence(session.getPresenceStates());
    });
    // Also poll briefly as a fallback in case the awareness change
    // event fires before React has mounted.
    const interval = setInterval(() => {
      setPresence(session.getPresenceStates());
    }, 2000);
    return () => {
      unsub();
      clearInterval(interval);
    };
  }, [session]);

  const users = Array.from(presence.values()).sort((a, b) =>
    a.user.id.localeCompare(b.user.id),
  );

  if (users.length === 0) {
    return (
      <div className="flex items-center gap-2 text-xs text-neutral-500">
        <span className="inline-block h-2 w-2 rounded-full bg-neutral-600" />
        No one online
      </div>
    );
  }

  return (
    <div
      className="flex flex-wrap items-center gap-2"
      role="status"
      aria-label="Online users"
    >
      <span className="inline-block h-2 w-2 rounded-full bg-green-500" aria-hidden />
      <span className="text-xs text-neutral-400">
        {users.length} online{users.length === 1 ? "" : ""}:
      </span>
      {users.map((p) => {
        const isLocal = p.user.id === session.user.id;
        return (
          <div
            key={p.user.id}
            className="flex items-center gap-1.5 rounded-full border border-neutral-700 bg-neutral-900 px-2 py-0.5"
            title={`${p.user.name}${isLocal ? " (you)" : ""}${
              p.editing ? " — editing" : ""
            }`}
          >
            <span
              className="inline-flex h-5 w-5 items-center justify-center rounded-full text-[10px] font-bold text-white"
              style={{ backgroundColor: p.user.color }}
              aria-hidden
            >
              {getInitials(p.user.name)}
            </span>
            <span className="text-xs text-neutral-200">
              {p.user.name}
              {isLocal && <span className="text-neutral-500"> (you)</span>}
            </span>
            {p.editing && (
              <span
                className="rounded bg-orange-500/20 px-1 text-[10px] font-medium text-orange-300"
                aria-label="currently editing"
              >
                editing
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}
