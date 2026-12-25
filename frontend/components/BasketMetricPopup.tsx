"use client";
import { tradingViewText } from "@/components/shared/TradingViewSymbolLink";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Menu, X, ArrowLeft } from "lucide-react";
import { BasketResizeHandles } from "./BasketResizeHandles";
import styles from "./BasketMetricPopup.module.css";
export type BasketMetricSummary = {
  label: string; value: string; subtitle: string;
  metrics: { label: string; value: string }[];
  notice: string; warning?: boolean; status?: "loading" | "error";
};
export function CredxPopup({ title, eyebrow, onClose, children, footer, footerExtra, tools, footerNote = "Display only · Orders unchanged", covered = false, details = false, wide = false, portalTarget, returnFocusTo }: {
  title: string; eyebrow: string; onClose: () => void; children: ReactNode;
  footer: ReactNode; footerNote?: ReactNode; footerExtra?: ReactNode; tools?: ReactNode; covered?: boolean; details?: boolean; wide?: boolean;
  portalTarget?: HTMLElement | null; returnFocusTo?: HTMLElement;
}) {
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    const opener = returnFocusTo ?? document.activeElement as HTMLElement | null;
    panel.current?.focus();
    return () => { if (opener?.isConnected) opener.focus(); };
  }, [returnFocusTo]);
  useEffect(() => {
    if (!covered && panel.current && !panel.current.contains(document.activeElement)) {
      (panel.current.querySelector<HTMLElement>('[aria-haspopup="dialog"]') ?? panel.current).focus();
    }
  }, [covered]);
  return createPortal(
    <div className={`${styles.overlay} ${details ? styles.secondary : ""}`} inert={covered || undefined} aria-hidden={covered || undefined}
      onClick={event => { event.stopPropagation(); if (!covered) onClose(); }}
      onKeyDown={event => {
        event.stopPropagation();
        if (covered) return;
        if (event.key === "Escape") { event.preventDefault(); onClose(); }
        if (event.key !== "Tab") return;
        const nodes = Array.from(panel.current?.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], input:not(:disabled), [tabindex="0"]') ?? []);
        const first = nodes[0], last = nodes[nodes.length - 1];
        if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) { event.preventDefault(); last?.focus(); }
        else if (!event.shiftKey && (document.activeElement === last || document.activeElement === panel.current)) { event.preventDefault(); first?.focus(); }
      }}>
      <section role="dialog" aria-modal={covered ? undefined : true} aria-label={title} tabIndex={-1} ref={panel}
        className={`${styles.panel} ${wide ? styles.widePanel : ""} ${details ? styles.detailPanel : ""}`} onClick={event => event.stopPropagation()}>
        <header className={styles.header}>
          <div><p className={styles.eyebrow}>{tradingViewText(eyebrow)}</p><h2>{title}</h2></div>
          <div className={styles.actions}>{tools}<button type="button" className={styles.iconButton} aria-label={details ? "Close calculation details" : "Close metric summary"} onClick={onClose}><X size={19} aria-hidden="true" /></button></div>
        </header>
        <div className={styles.body}>{children}</div>
        <BasketResizeHandles panelRef={panel} label={title} />
        <footer className={`${styles.footer} ${footerExtra ? styles.footerWithExtra : ""}`}>
          <div className={styles.footerMain}><span>{footerNote}</span>{footer}</div>
          {footerExtra ? <div className={styles.footerExtra}>{footerExtra}</div> : null}
        </footer>
      </section>
    </div>, portalTarget ?? document.body,
  );
}
/** Presentation only: values and audit detail come from the existing calculation. */
export function BasketMetricPopup({ title, eyebrow, summary, children, onClose, wide = false, calculation, covered = false, portalTarget, returnFocusTo }: {
  title: string; eyebrow: string; summary: BasketMetricSummary; children: ReactNode; onClose: () => void; wide?: boolean; calculation?: ReactNode; covered?: boolean;
  portalTarget?: HTMLElement | null; returnFocusTo?: HTMLElement;
}) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  return <>
    <CredxPopup title={title} eyebrow={eyebrow} onClose={onClose} covered={detailsOpen || covered} wide={wide} portalTarget={portalTarget} returnFocusTo={returnFocusTo}
      tools={<button type="button" className={`${styles.iconButton} ${styles.menuButton}`} aria-label="Calculation details" title="Calculation details" aria-haspopup="dialog" aria-expanded={detailsOpen} onClick={() => setDetailsOpen(true)}><Menu size={21} aria-hidden="true" /></button>}
      footer={<button type="button" className={styles.button} onClick={onClose}>Done</button>}>
      <div className={styles.hero} aria-live="polite">
        <p className={styles.label}>{summary.label}</p><p className={styles.value}>{summary.value}</p><p className={styles.subtitle}>{summary.subtitle}</p>
      </div>
      <dl className={styles.metrics}>{summary.metrics.map(item => <div key={item.label}><dt>{item.label}</dt><dd>{item.value}</dd></div>)}</dl>
      <p className={`${styles.notice} ${summary.warning ? styles.warning : ""}`} role={summary.status === "error" ? "alert" : summary.status === "loading" ? "status" : undefined}>{summary.notice}</p>
      {calculation && <div className={styles.calculation}>{calculation}</div>}
    </CredxPopup>
    {detailsOpen && <CredxPopup title="Behind the number" eyebrow={`${eyebrow} / ${title}`} covered={covered} details portalTarget={portalTarget} onClose={() => setDetailsOpen(false)}
      footer={<button type="button" className={styles.button} onClick={() => setDetailsOpen(false)}><ArrowLeft size={16} aria-hidden="true" />Back to summary</button>}>
      <div className={styles.detailHeading}>Calculation & source history</div>
      <div className={styles.details}>{children}</div>
    </CredxPopup>}
  </>;
}

export { CredxPopup as BasketModalLayer };
