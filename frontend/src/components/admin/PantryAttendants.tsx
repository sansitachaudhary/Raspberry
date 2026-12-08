import React from 'react';
import { UserCheck, X } from 'lucide-react';
import { PantryAttendant } from '@/services/api/attendantsApi';

interface PantryAttendantsProps {
  pantryId: string;
  pantryName: string;
  attendants: PantryAttendant[];
  busy: boolean;
  onAssign: (attendantId: string) => void;
  onUnassign: (attendantId: string) => void;
}

/** API mode: who works this pantry's counter, with controls to assign or remove attendants. */
export const PantryAttendants: React.FC<PantryAttendantsProps> = ({
  pantryId,
  pantryName,
  attendants,
  busy,
  onAssign,
  onUnassign,
}) => {
  const assigned = attendants.filter((a) => a.pantryIds.includes(pantryId));
  const available = attendants.filter((a) => a.isActive && !a.pantryIds.includes(pantryId));

  return (
    <div className="mt-3 space-y-2 rounded-control border border-surface-border bg-surface-canvas p-3">
      <p className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-ink-muted">
        <UserCheck className="h-3.5 w-3.5" /> Attendants
      </p>
      {assigned.length === 0 ? (
        <p className="text-xs text-ink-muted">Nobody assigned. Only admins and pantry managers can run this counter.</p>
      ) : (
        <ul className="flex flex-wrap gap-1.5">
          {assigned.map((a) => (
            <li
              key={a.id}
              className="flex items-center gap-1 rounded-full border border-surface-border bg-white py-0.5 pl-2.5 pr-1 text-xs font-semibold text-ink-primary"
            >
              {a.name}
              <button
                type="button"
                disabled={busy}
                aria-label={`Remove ${a.name} from ${pantryName}`}
                onClick={() => onUnassign(a.id)}
                className="rounded-full p-1 text-ink-muted hover:bg-status-danger-bg hover:text-status-danger disabled:opacity-50"
              >
                <X className="h-3 w-3" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {available.length > 0 && (
        <select
          aria-label={`Assign an attendant to ${pantryName}`}
          value=""
          disabled={busy}
          onChange={(e) => {
            if (e.target.value) onAssign(e.target.value);
          }}
          className="min-h-9 w-full rounded-control border border-surface-border bg-white px-2 text-xs text-ink-primary focus:border-brand-orange-strong focus:outline-none focus:ring-2 focus:ring-brand-orange/20 disabled:opacity-50"
        >
          <option value="">Assign an attendant…</option>
          {available.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name} ({a.email})
            </option>
          ))}
        </select>
      )}
      {attendants.length === 0 && (
        <p className="text-xs text-ink-muted">There are no attendant accounts yet.</p>
      )}
    </div>
  );
};
