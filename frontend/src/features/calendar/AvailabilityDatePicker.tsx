"use client";

import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import type { GroupMember } from "@/hooks/useGroupContext";
import css from "./availabilityDatePicker.module.css";

type Row = {
  user_id: number;
  day: string;
  status: "available" | "unavailable";
  period?: "all" | "am" | "pm";
};

const DOW = ["일", "월", "화", "수", "목", "금", "토"];
const pad = (n: number) => String(n).padStart(2, "0");
const ymd = (d: Date) =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const PERIOD = { all: "종일", am: "오전", pm: "오후" } as const;

/**
 * 약속 날짜·시간 고르기: 그룹 멤버들이 표시해 둔 "가능 / 불가능" 달력을 보면서 날짜를 고른다.
 * value / onChange 는 `YYYY-MM-DDTHH:mm` (DateTimePicker 와 같은 모양)
 *  - 칸 색: 모두 가능(진한 색) / 일부 가능(연한 색) / 불가능이 있는 날(빨간 점)
 *  - 날짜를 누르면 그날 누가 가능·불가능한지 이름으로 보여 준다
 */
export default function AvailabilityDatePicker({
  groupId,
  members,
  nameOf,
  value,
  onChange,
  onClose,
}: {
  groupId: number;
  members: GroupMember[];
  nameOf: (m: GroupMember) => string;
  value: string;
  onChange: (v: string) => void;
  onClose: () => void;
}) {
  const initial = value ? new Date(value) : new Date();
  const base = Number.isNaN(initial.getTime()) ? new Date() : initial;
  const [month, setMonth] = useState(
    () => new Date(base.getFullYear(), base.getMonth(), 1),
  );
  const [date, setDate] = useState(value ? value.slice(0, 10) : "");
  const [hour, setHour] = useState(
    value ? String(Number(value.slice(11, 13))) : "",
  );
  const [minute, setMinute] = useState(
    value ? pad(Number(value.slice(14, 16))) : "",
  );
  const [error, setError] = useState("");
  const [rows, setRows] = useState<Row[]>([]);
  const [loaded, setLoaded] = useState(false);

  const year = month.getFullYear();
  const monthIdx = month.getMonth();
  const startOffset = new Date(year, monthIdx, 1).getDay();
  const daysInMonth = new Date(year, monthIdx + 1, 0).getDate();
  const weeks = Math.ceil((startOffset + daysInMonth) / 7);
  const cells = Array.from({ length: weeks * 7 }, (_, i) => {
    const d = new Date(year, monthIdx, 1 - startOffset + i);
    return { key: ymd(d), date: d, inMonth: d.getMonth() === monthIdx };
  });
  const rangeStart = ymd(new Date(year, monthIdx, 1 - startOffset));
  const rangeEnd = ymd(
    new Date(year, monthIdx, 1 - startOffset + weeks * 7 - 1),
  );

  useEffect(() => {
    let cancelled = false;
    setLoaded(false);
    api<Row[]>(
      `/groups/${groupId}/availability?start=${rangeStart}&end=${rangeEnd}`,
    )
      .then((r) => {
        if (!cancelled) {
          setRows(r);
          setLoaded(true);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setRows([]); // 못 불러와도 날짜는 고를 수 있다
          setLoaded(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [groupId, rangeStart, rangeEnd]);

  // 날짜 → 사람별 상태
  const byDay = useMemo(() => {
    const m = new Map<string, Row[]>();
    for (const r of rows) {
      const list = m.get(r.day) ?? [];
      list.push(r);
      m.set(r.day, list);
    }
    return m;
  }, [rows]);

  const total = members.length;
  const todayKey = ymd(new Date());

  function summary(day: string) {
    const list = byDay.get(day) ?? [];
    const avail = new Set(
      list.filter((r) => r.status === "available").map((r) => r.user_id),
    );
    const unavail = new Set(
      list.filter((r) => r.status === "unavailable").map((r) => r.user_id),
    );
    return { avail: avail.size, unavail: unavail.size };
  }

  const detail = useMemo(() => {
    if (!date) return null;
    const list = byDay.get(date) ?? [];
    const rowOf = new Map<number, Row>();
    for (const r of list) rowOf.set(r.user_id, r);
    const yes: string[] = [];
    const no: string[] = [];
    const none: string[] = [];
    for (const m of members) {
      const r = rowOf.get(m.user_id);
      const name = nameOf(m);
      if (!r) none.push(name);
      else if (r.status === "available") {
        const p =
          r.period && r.period !== "all" ? ` (${PERIOD[r.period]})` : "";
        yes.push(name + p);
      } else no.push(name);
    }
    return { yes, no, none };
  }, [date, byDay, members, nameOf]);

  function apply() {
    const h = Number(hour);
    const m = minute === "" ? 0 : Number(minute);
    if (!date) return setError("날짜를 골라 주세요.");
    if (hour === "" || !Number.isInteger(h) || h < 0 || h > 23)
      return setError("시는 0~23 사이로 적어 주세요. (오후 6시 → 18)");
    if (!Number.isInteger(m) || m < 0 || m > 59)
      return setError("분은 0~59 사이로 적어 주세요.");
    onChange(`${date}T${pad(h)}:${pad(m)}`);
    onClose();
  }

  const shift = (d: number) => setMonth(new Date(year, monthIdx + d, 1));

  return (
    <div
      className={css.back}
      role="dialog"
      aria-modal="true"
      aria-label="날짜·시간 선택"
      onClick={onClose}
    >
      <div className={css.box} onClick={(e) => e.stopPropagation()}>
        <div className={css.head}>
          <div>
            <small>PICK A DAY</small>
            <b>날짜 · 시간</b>
          </div>
          <button
            type="button"
            className={css.x}
            aria-label="닫기"
            onClick={onClose}
          >
            ✕
          </button>
        </div>

        <div className={css.body}>
          <div className={css.nav}>
            <button
              type="button"
              onClick={() => shift(-1)}
              aria-label="이전 달"
            >
              ‹
            </button>
            <strong>
              {year}년 {monthIdx + 1}월
            </strong>
            <button type="button" onClick={() => shift(1)} aria-label="다음 달">
              ›
            </button>
          </div>

          <div className={css.grid} role="grid" aria-label="멤버 가능 일정">
            {DOW.map((d, i) => (
              <span
                key={d}
                className={`${css.dow} ${i === 0 ? css.sun : ""} ${i === 6 ? css.sat : ""}`}
              >
                {d}
              </span>
            ))}
            {cells.map((c) => {
              const s = summary(c.key);
              const all = total > 0 && s.avail === total;
              const some = s.avail > 0 && !all;
              const cls = [
                css.day,
                !c.inMonth ? css.out : "",
                all ? css.all : some ? css.some : "",
                c.key === date ? css.picked : "",
                c.key < todayKey ? css.past : "",
              ].join(" ");
              return (
                <button
                  key={c.key}
                  type="button"
                  className={cls}
                  aria-pressed={c.key === date}
                  onClick={() => {
                    setDate(c.key);
                    setError("");
                    if (!c.inMonth)
                      setMonth(
                        new Date(c.date.getFullYear(), c.date.getMonth(), 1),
                      );
                  }}
                >
                  <span>{c.date.getDate()}</span>
                  {s.avail > 0 && <em>{s.avail}명</em>}
                  {s.unavail > 0 && (
                    <i
                      className={css.dot}
                      aria-label={`불가능 ${s.unavail}명`}
                    />
                  )}
                </button>
              );
            })}
          </div>

          <div className={css.legend}>
            <span>
              <i className={css.lAll} />
              모두 가능
            </span>
            <span>
              <i className={css.lSome} />
              일부 가능
            </span>
            <span>
              <i className={css.dot} />
              불가능 있음
            </span>
            {!loaded && <span className={css.loading}>불러오는 중…</span>}
          </div>

          <div className={css.detail} aria-live="polite">
            {!date ? (
              <p className={css.hintText}>날짜를 눌러 누가 되는지 확인해요.</p>
            ) : (
              <>
                <p className={css.detailDate}>
                  {Number(date.slice(5, 7))}월 {Number(date.slice(8, 10))}일 (
                  {DOW[new Date(date).getDay()]})
                </p>
                {detail && (
                  <ul>
                    <li>
                      <b className={css.yes}>가능 {detail.yes.length}</b>
                      <span>{detail.yes.join(", ") || "아직 없어요"}</span>
                    </li>
                    <li>
                      <b className={css.no}>불가능 {detail.no.length}</b>
                      <span>{detail.no.join(", ") || "없어요"}</span>
                    </li>
                    {detail.none.length > 0 && (
                      <li>
                        <b className={css.none}>미응답 {detail.none.length}</b>
                        <span>{detail.none.join(", ")}</span>
                      </li>
                    )}
                  </ul>
                )}
              </>
            )}
          </div>

          <div className={css.timeRow}>
            <label>시간 (24시간)</label>
            <div>
              <input
                className="input"
                inputMode="numeric"
                maxLength={2}
                placeholder="시"
                aria-label="시"
                value={hour}
                onChange={(e) => setHour(e.target.value.replace(/\D/g, ""))}
                onKeyDown={(e) => e.key === "Enter" && apply()}
              />
              <span>시</span>
              <input
                className="input"
                inputMode="numeric"
                maxLength={2}
                placeholder="분"
                aria-label="분"
                value={minute}
                onChange={(e) => setMinute(e.target.value.replace(/\D/g, ""))}
                onKeyDown={(e) => e.key === "Enter" && apply()}
              />
              <span>분</span>
            </div>
          </div>
          {error && (
            <p className={css.err} role="alert">
              {error}
            </p>
          )}
        </div>

        <div className={css.foot}>
          <button type="button" className="btn secondary" onClick={onClose}>
            취소
          </button>
          <button type="button" className="btn" onClick={apply}>
            이 날짜로 정하기
          </button>
        </div>
      </div>
    </div>
  );
}
