import { useEffect, useRef, useState } from "react";

/** A confirmation that only enables its action once the exact phrase is typed. */
export function ConfirmDialog({ open, title, body, phrase, action, danger, onConfirm, onClose, error }: {
  open: boolean; title: string; body: string; phrase: string; action: string; danger?: boolean;
  onConfirm: (phrase: string) => void; onClose: () => void; error?: string | null;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [typed, setTyped] = useState("");
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) { setTyped(""); d.showModal?.(); }
    if (!open && d.open) d.close?.();
  }, [open]);
  return (
    <dialog ref={ref} onClose={onClose} aria-labelledby="confirm-title">
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); if (typed === phrase) onConfirm(typed); }}>
        <div className="body">
          <h2 id="confirm-title">{title}</h2>
          <p>{body}</p>
          <label className="field">
            Type <strong style={{ color: "var(--ink)" }}>{phrase}</strong> to confirm
            <input autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Confirmation phrase" />
          </label>
          {error && <p className="neg" role="alert">{error}</p>}
        </div>
        <footer>
          <button type="button" className="btn quiet" onClick={onClose}>Cancel</button>
          <button type="submit" className={`btn ${danger ? "danger" : ""}`} disabled={typed !== phrase}>{action}</button>
        </footer>
      </form>
    </dialog>
  );
}
