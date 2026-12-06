"use client";

import PhotoShell from "@/components/PhotoShell";
import MemoryHome from "@/components/MemoryHome";

export default function MemoriesPage() {
  return (
    <PhotoShell active="memories">
      {({ groupId, onApiError }) => (
        <>
          <MemoryHome groupId={groupId} onApiError={onApiError} />
        </>
      )}
    </PhotoShell>
  );
}
