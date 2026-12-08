import React from 'react';
import { UserCheck, X } from 'lucide-react';
import { PantryStaffMember } from '@/services/api/pantryStaffApi';

interface PantryStaffProps {
  pantryId: string;
  pantryName: string;
  staff: PantryStaffMember[];
  busy: boolean;
  onAssign: (userId: string) => void;
  onUnassign: (userId: string) => void;
}

const ROLE_LABEL = { pantry_manager: 'Manager', attendant: 'Attendant' } as const;

/** API mode: who runs this pantry (managers and attendants), with controls to assign or remove them. */
export const PantryStaff: React.FC<PantryStaffProps> = ({
  pantryId,
  pantryName,
  staff,
  busy,
  onAssign,
  onUnassign,
}) => {
  const assigned = staff.filter((s) => s.pantryIds.includes(pantryId));
  const available = staff.filter((s) => s.isActive && !s.pantryIds.includes(pantryId));

  return (
    <div className="mt-3 space-y-2 rounded-control border border-surface-border bg-surface-canvas p-3">
      <p className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-ink-muted">
        <UserCheck className="h-3.5 w-3.5" /> Pantry staff
      </p>
      {assigned.length === 0 ? (
        <p className="text-xs text-ink-muted">Nobody assigned. Only admins can run this pantry.</p>
      ) : (
        <ul className="flex flex-wrap gap-1.5">
          {assigned.map((s) => (
            <li
              key={s.id}
              className="flex items-center gap-1 rounded-full border border-surface-border bg-white py-0.5 pl-2.5 pr-1 text-xs font-semibold text-ink-primary"
            >
              {s.name}
              <span className="text-[10px] font-medium text-ink-muted">{ROLE_LABEL[s.role]}</span>
              <button
                type="button"
                disabled={busy}
                aria-label={`Remove ${s.name} from ${pantryName}`}
                onClick={() => onUnassign(s.id)}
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
          aria-label={`Assign staff to ${pantryName}`}
          value=""
          disabled={busy}
          onChange={(e) => {
            if (e.target.value) onAssign(e.target.value);
          }}
          className="min-h-9 w-full rounded-control border border-surface-border bg-white px-2 text-xs text-ink-primary focus:border-brand-orange-strong focus:outline-none focus:ring-2 focus:ring-brand-orange/20 disabled:opacity-50"
        >
          <option value="">Assign a manager or attendant…</option>
          {available.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name} ({ROLE_LABEL[s.role]}, {s.email})
            </option>
          ))}
        </select>
      )}
      {staff.length === 0 && <p className="text-xs text-ink-muted">There are no staff accounts to assign yet.</p>}
    </div>
  );
};
