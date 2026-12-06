"use client";

import { useEffect, useMemo, useState } from "react";
import MemoryMobile from "@/components/MemoryMobile";
import { api } from "@/lib/api";
import { type MeetingRecord } from "@/lib/records";
import { groupPhotos, type Photo } from "@/lib/photos";
import "./memories.css";

/**
 * 추억 화면 (그룹 안): 피그마 시안대로 사진 · 기록 · 추억 지도 탭으로 나눠 보여 준다 (PC·모바일 공통).
 * 사진·기록 목록을 불러와 MemoryMobile 에 넘긴다. 날짜별로 보고 싶으면 상단의 "전체 보기"(사진 페이지)로 간다.
 */
export default function MemoryHome({ groupId, onApiError }: { groupId: string; onApiError: (e: unknown) => string }) {
  const [photos, setPhotos] = useState<Photo[] | null>(null);
  const [records, setRecords] = useState<MeetingRecord[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    api<Photo[]>(`/groups/${groupId}/photos`)
      .then((l) => !cancelled && setPhotos(l))
      .catch((e) => {
        if (cancelled) return;
        setError(onApiError(e));
        setPhotos([]);
      });
    api<MeetingRecord[]>(`/groups/${groupId}/records`)
      .then((l) => !cancelled && setRecords(l))
      .catch(() => !cancelled && setRecords([]));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [groupId]);

  const groups = useMemo(() => groupPhotos(photos ?? []), [photos]);

  return (
    <MemoryMobile
      groupId={groupId}
      groups={groups}
      records={records}
      photosReady={photos !== null}
      error={error}
      onRecordRemoved={(id) => setRecords((cur) => (cur ? cur.filter((x) => x.id !== id) : cur))}
    />
  );
}
