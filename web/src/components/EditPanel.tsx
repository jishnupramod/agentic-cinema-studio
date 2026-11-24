import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api";
import type { EditField, EditResponse } from "../types";
import { ErrorBanner } from "./ErrorBanner";

type Row = [string, string];
type FormValue = string | string[] | Row[];

const asNull = (v: unknown) => (v === undefined ? null : v);

function toForm(field: EditField, value: unknown): FormValue {
  switch (field.kind) {
    case "number":
      return value == null ? "" : String(value);
    case "multiselect":
      return Array.isArray(value) ? value.map(String) : [];
    case "map":
      return value && typeof value === "object" ? Object.entries(value as Record<string, unknown>).map(([k, v]) => [k, String(v ?? "")] as Row) : [];
    default:
      return value == null ? "" : String(value);
  }
}

function toWire(field: EditField, form: FormValue): unknown {
  switch (field.kind) {
    case "number": {
      const s = (form as string).trim();
      return s === "" ? null : Number(s);
    }
    case "multiselect":
      return form;
    case "map":
      return Object.fromEntries((form as Row[]).filter(([k]) => k.trim() !== ""));
    default:
      return form === "" && field.nullable ? null : form;
  }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const show = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));

interface Props<D> {
  fields: EditField[];
  path: string;
  onSaved: (r: EditResponse<D>) => void;
  onCancel: () => void;
  onDirtyChange?: (dirty: boolean) => void;
}

export function EditPanel<D>({ fields, path, onSaved, onCancel, onDirtyChange }: Props<D>) {
  // Seeded once: a later `fields` prop (a refresh) must not overwrite what the user typed.
  const [specs] = useState(fields);
  const [base, setBase] = useState<Record<string, unknown>>(() => Object.fromEntries(fields.map((f) => [f.path, asNull(f.value)])));
  const [form, setForm] = useState<Record<string, FormValue>>(() => Object.fromEntries(fields.map((f) => [f.path, toForm(f, f.value)])));
  const [conflict, setConflict] = useState<Record<string, unknown> | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);

  const changed = specs.filter((f) => !same(toWire(f, form[f.path]), base[f.path]));
  const dirty = changed.length > 0;
  const lastDirty = useRef(false);
  useEffect(() => {
    if (lastDirty.current !== dirty) {
      lastDirty.current = dirty;
      onDirtyChange?.(dirty);
    }
  });
  // The parent may close the panel with edits pending; its guard must not stay dirty.
  useEffect(
    () => () => {
      if (lastDirty.current) onDirtyChange?.(false);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  // The field a 422 message belongs to: its own path, or the field it is an item of ("characters.0").
  const owner = (key: string) =>
    specs.map((f) => f.path).filter((p) => key === p || key.startsWith(`${p}.`)).sort((a, b) => b.length - a.length)[0];

  const setValue = (p: string, v: FormValue) => {
    setForm((s) => ({ ...s, [p]: v }));
    setFieldErrors((e) => {
      const keys = Object.keys(e).filter((k) => owner(k) === p);
      if (keys.length === 0) return e;
      return Object.fromEntries(Object.entries(e).filter(([k]) => !keys.includes(k)));
    });
  };

  async function save(expectOverride?: Record<string, unknown>) {
    if (saving) return;
    if (!dirty) {
      setConflict(null);
      return;
    }
    const set: Record<string, unknown> = {};
    const expect: Record<string, unknown> = {};
    for (const f of changed) {
      set[f.path] = toWire(f, form[f.path]);
      expect[f.path] = expectOverride && f.path in expectOverride ? expectOverride[f.path] : base[f.path];
    }
    setSaving(true);
    setError(null);
    setFieldErrors({});
    try {
      const r = await api.patch<EditResponse<D>>(path, { set, expect });
      setConflict(null);
      const fresh = (r.detail as { edit?: EditField[] } | null)?.edit;
      if (Array.isArray(fresh)) {
        // The server may normalise values: rebase on what it now holds.
        setBase((b) => ({ ...b, ...Object.fromEntries(fresh.map((f) => [f.path, asNull(f.value)])) }));
        setForm((s) => ({ ...s, ...Object.fromEntries(fresh.filter((f) => f.path in set).map((f) => [f.path, toForm(f, f.value)])) }));
      } else {
        setBase((b) => ({ ...b, ...set }));
      }
      onSaved(r);
    } catch (e) {
      const data = e instanceof ApiError ? (e.data as { conflict?: Record<string, unknown>; fields?: Record<string, string> } | null) : null;
      if (e instanceof ApiError && e.status === 409 && data?.conflict) setConflict(data.conflict);
      else if (e instanceof ApiError && e.status === 422 && data?.fields) setFieldErrors(data.fields);
      else setError(e);
    } finally {
      setSaving(false);
    }
  }

  function useDisk() {
    if (!conflict) return;
    const byPath = new Map(specs.map((f) => [f.path, f]));
    setForm((s) => {
      const next = { ...s };
      for (const [p, v] of Object.entries(conflict)) {
        const f = byPath.get(p);
        if (f) next[p] = toForm(f, v);
      }
      return next;
    });
    setBase((b) => ({ ...b, ...conflict }));
    setConflict(null);
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      void save();
    } else if (e.key === "Escape") {
      e.preventDefault();
      onCancel();
    }
  }

  const label = (p: string) => specs.find((f) => f.path === p)?.label ?? p;

  // 422 messages: under their field, or (a key that matches no field, like "" or "expect") above the form.
  const errorsFor: Record<string, string[]> = {};
  const looseErrors: string[] = [];
  for (const [k, m] of Object.entries(fieldErrors)) {
    const o = owner(k);
    if (o) (errorsFor[o] ??= []).push(k === o ? m : `${k}: ${m}`);
    else looseErrors.push(k ? `${k}: ${m}` : m);
  }

  function control(f: EditField) {
    const id = `edit-${f.path}`;
    const v = form[f.path];
    switch (f.kind) {
      case "textarea":
        return <textarea id={id} rows={4} value={v as string} onChange={(e) => setValue(f.path, e.target.value)} />;
      case "number":
        return <input id={id} type="number" step="any" min={f.min ?? undefined} max={f.max ?? undefined} value={v as string} onChange={(e) => setValue(f.path, e.target.value)} />;
      case "select":
        return (
          <select id={id} value={v as string} onChange={(e) => setValue(f.path, e.target.value)}>
            {f.nullable && <option value="">—</option>}
            {(f.options ?? []).map((o) => (
              <option key={o} value={o}>{o}</option>
            ))}
          </select>
        );
      case "multiselect":
        return (
          <div id={id} role="group" aria-label={f.label} className="edit-checks">
            {(f.options ?? []).map((o) => (
              <label key={o}>
                <input
                  type="checkbox"
                  checked={(v as string[]).includes(o)}
                  onChange={(e) => setValue(f.path, e.target.checked ? [...(v as string[]), o] : (v as string[]).filter((x) => x !== o))}
                />
                {o}
              </label>
            ))}
          </div>
        );
      case "map": {
        const rows = v as Row[];
        const upd = (i: number, j: 0 | 1, s: string) =>
          setValue(f.path, rows.map((r, k) => (k === i ? (j === 0 ? [s, r[1]] : [r[0], s]) : r) as Row));
        return (
          <div id={id} role="group" aria-label={f.label} className="edit-map">
            {rows.map((r, i) => (
              <div key={i} className="edit-map-row">
                <input aria-label={`${f.label} key ${i + 1}`} value={r[0]} onChange={(e) => upd(i, 0, e.target.value)} />
                <input aria-label={`${f.label} value ${i + 1}`} value={r[1]} onChange={(e) => upd(i, 1, e.target.value)} />
                <button type="button" className="btn btn-secondary btn-sm" aria-label={`Remove ${f.label} ${i + 1}`} onClick={() => setValue(f.path, rows.filter((_, k) => k !== i))}>Remove</button>
              </div>
            ))}
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => setValue(f.path, [...rows, ["", ""]])}>Add</button>
          </div>
        );
      }
      default:
        return <input id={id} type="text" value={v as string} onChange={(e) => setValue(f.path, e.target.value)} />;
    }
  }

  return (
    <div className="edit-panel" onKeyDown={onKeyDown}>
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      {looseErrors.length > 0 && (
        <div className="edit-errors" role="alert">
          {looseErrors.map((m) => (
            <div key={m} className="edit-error">{m}</div>
          ))}
        </div>
      )}
      {conflict && (
        <div className="edit-conflict" role="alert">
          <strong>changed on disk since you opened it</strong>
          {Object.entries(conflict).map(([p, disk]) => {
            const spec = specs.find((f) => f.path === p);
            return (
            <div key={p} className="edit-conflict-row">
              <span>{label(p)}</span>
              <span>disk: <span className="edit-disk">{show(disk)}</span></span>
              <span>yours: <span className="edit-mine">{spec && p in form ? show(toWire(spec, form[p])) : "—"}</span></span>
            </div>
            );
          })}
          <div className="edit-actions">
            <button type="button" className="btn btn-primary btn-sm" onClick={() => void save(conflict)}>Keep mine</button>
            <button type="button" className="btn btn-secondary btn-sm" onClick={useDisk}>Use disk</button>
          </div>
        </div>
      )}
      {specs.map((f) => (
        <div key={f.path} className="edit-field">
          {f.kind === "multiselect" || f.kind === "map" ? <span className="edit-label">{f.label}</span> : <label htmlFor={`edit-${f.path}`}>{f.label}</label>}
          {control(f)}
          {f.help && <div className="edit-help">{f.help}</div>}
          {(errorsFor[f.path] ?? []).map((m) => (
            <div key={m} className="edit-error">{m}</div>
          ))}
        </div>
      ))}
      <div className="edit-actions">
        <button type="button" className="btn btn-primary btn-sm" onClick={() => void save()} disabled={!dirty || saving}>Save</button>
        <button type="button" className="btn btn-secondary btn-sm" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}
