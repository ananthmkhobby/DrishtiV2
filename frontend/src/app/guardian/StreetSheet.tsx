"use client";
import { BuddyEditor } from "@/components/BuddyEditor";
import { ChildProfileEditor } from "@/components/ChildProfileEditor";
import { LearningProfiles } from "@/components/LearningProfile";
import type { Child } from "@/lib/api";
import { Sheet } from "./ui";
import type { Notify } from "./shared";

/**
 * Everything a parent sets so a child can play on the street: the learning-profile consent, interests and school code,
 * and the buddies (children from the same school whose parents both said yes) they can race and challenge.
 */
export function StreetSheet({ kid, notify, onClose, onSaved }: { kid: Child; notify: Notify; onClose: () => void; onSaved: () => void }) {
  return (
    <Sheet title={`${kid.name}'s street`} sub="Learning profile, interests, classmates and buddies" onClose={onClose}>
      <div className="space-y-5">
        <LearningProfiles kids={[kid]} />
        <ChildProfileEditor child={kid} onSaved={(m) => { notify(m); onSaved(); }} />
        <BuddyEditor child={kid} />
      </div>
    </Sheet>
  );
}
