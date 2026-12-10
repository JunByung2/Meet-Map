"use client";

import { useEffect, useRef } from "react";

// Only the shared shell owns the mobile chat viewport; child panels use flex sizing.
export function useChatViewport(enabled: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || !enabled) return;
    const mq = window.matchMedia("(max-width: 650px)");
    const viewport = window.visualViewport;
    // iOS Home Screen apps can report a visual viewport shorter than the screen.
    // Use screen height only in portrait standalone mode, not in Safari tabs.
    const iosStandalone = /iPhone|iPad|iPod/i.test(navigator.userAgent) &&
      (window.matchMedia("(display-mode: standalone)").matches ||
       (navigator as Navigator & { standalone?: boolean }).standalone === true);
    let frame = 0;
    const fit = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!mq.matches) {
          delete el.dataset.keyboard;
          return;
        }
        const height = viewport?.height ?? window.innerHeight;
        const focused = document.activeElement;
        const editing = focused instanceof HTMLElement &&
          (focused.matches("input, textarea") || focused.isContentEditable);
        const fullHeight = Math.max(window.innerHeight, document.documentElement.clientHeight);
        const iosPortrait = iosStandalone && window.matchMedia("(orientation: portrait)").matches;
        const idleHeight = iosPortrait ? Math.max(fullHeight, window.screen.height) : fullHeight;
        const keyboard = editing && idleHeight - height > 120;
        el.dataset.keyboard = keyboard ? "open" : "closed";
        // The keyboard needs the *visual* viewport. Without it, the chat must
        // fill the Home Screen app; otherwise the bottom nav floats above a gap.
        el.style.setProperty("--chat-viewport-height",
          keyboard ? `${height}px` : iosPortrait ? `${idleHeight}px` : "100dvh");
        el.style.setProperty("--chat-viewport-top",
          keyboard ? `${viewport?.offsetTop ?? 0}px` : "0px");
      });
    };
    fit();
    window.addEventListener("resize", fit);
    viewport?.addEventListener("resize", fit);
    viewport?.addEventListener("scroll", fit);
    document.addEventListener("focusin", fit);
    document.addEventListener("focusout", fit);
    mq.addEventListener("change", fit);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", fit);
      viewport?.removeEventListener("resize", fit);
      viewport?.removeEventListener("scroll", fit);
      document.removeEventListener("focusin", fit);
      document.removeEventListener("focusout", fit);
      mq.removeEventListener("change", fit);
      delete el.dataset.keyboard;
      el.style.removeProperty("--chat-viewport-height");
      el.style.removeProperty("--chat-viewport-top");
    };
  }, [enabled]);
  return ref;
}
