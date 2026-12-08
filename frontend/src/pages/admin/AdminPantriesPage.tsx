import React, { useEffect, useState } from 'react';
import { Clock, Edit2, MapPin, Plus, QrCode, Trash2 } from 'lucide-react';
import { UNIVERSITIES } from '@/data/mockData';
import { Pantry } from '@/types';
import { useAppStore } from '@/store/useAppStore';
import { isApiMode, normalizeApiError } from '@/services/apiClient';
import { attendantsApi, PantryAttendant } from '@/services/api/attendantsApi';
import { Badge } from '@/components/common/Badge';
import { Button } from '@/components/common/Button';
import { Card } from '@/components/common/Card';
import { EmptyState } from '@/components/common/EmptyState';
import { Modal } from '@/components/common/Modal';
import { QrCodeView } from '@/components/common/QrCodeView';
import { PantryFormModal } from '@/components/admin/PantryFormModal';
import { PantryAttendants } from '@/components/admin/PantryAttendants';

export const AdminPantriesPage: React.FC = () => {
  const pantries = useAppStore((s) => s.pantries);
  const addPantry = useAppStore((s) => s.addPantry);
  const updatePantry = useAppStore((s) => s.updatePantry);
  const deletePantry = useAppStore((s) => s.deletePantry);

  const [formOpen, setFormOpen] = useState(false);
  const [editingPantry, setEditingPantry] = useState<Pantry | null>(null);
  const [qrModalPantry, setQrModalPantry] = useState<Pantry | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const apiMode = isApiMode();
  const [attendants, setAttendants] = useState<PantryAttendant[]>([]);
  const [attendantError, setAttendantError] = useState<string | null>(null);
  const [busyPantryId, setBusyPantryId] = useState<string | null>(null);

  useEffect(() => {
    if (!apiMode) return;
    attendantsApi
      .list()
      .then(setAttendants)
      .catch((err) => setAttendantError(normalizeApiError(err).message));
  }, [apiMode]);

  const changeAssignment = async (pantry: Pantry, attendantId: string, assign: boolean) => {
    const name = attendants.find((a) => a.id === attendantId)?.name ?? 'Attendant';
    setBusyPantryId(pantry.id);
    setAttendantError(null);
    try {
      const updated = assign
        ? await attendantsApi.assign(attendantId, pantry.id)
        : await attendantsApi.unassign(attendantId, pantry.id);
      setAttendants((list) => list.map((a) => (a.id === updated.id ? updated : a)));
      setActionMessage(assign ? `${name} assigned to ${pantry.name}.` : `${name} removed from ${pantry.name}.`);
    } catch (err) {
      setAttendantError(normalizeApiError(err).message);
    } finally {
      setBusyPantryId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-extrabold text-ink-primary">Campus Pantries & QR Posters</h2>
          <p className="text-sm text-ink-secondary">
            Manage hostel/campus pantry nodes, operating hours, status, and generate counter QR codes
          </p>
        </div>
        <Button
          leftIcon={<Plus className="h-4 w-4" />}
          onClick={() => {
            setEditingPantry(null);
            setFormOpen(true);
          }}
        >
          Add Campus Pantry
        </Button>
      </div>
      {attendantError && <p role="alert" className="rounded-control border border-status-danger/25 bg-status-danger-bg px-3 py-2 text-sm font-medium text-status-danger">{attendantError}</p>}
      {actionMessage && <p role="status" aria-live="polite" className="rounded-control border border-status-success/20 bg-status-success-bg px-3 py-2 text-sm font-medium text-status-success">{actionMessage}</p>}

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {pantries.length === 0 ? <EmptyState title="No campus pantries configured" description="Add a pantry to manage its counter location, operating hours and QR poster." actionLabel="Add Campus Pantry" onAction={() => { setEditingPantry(null); setFormOpen(true); }} /> : pantries.map((pantry) => {
          const uni = UNIVERSITIES.find((u) => u.id === pantry.universityId);
          const hostel = uni?.hostels.find((item) => item.id === pantry.hostelId);
          return (
            <Card key={pantry.id} className="flex flex-col justify-between p-5">
              <div>
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <span className="font-mono text-xs font-bold text-brand-orange-hover">
                      {pantry.code}
                    </span>
                    <h3 className="mt-0.5 text-base font-extrabold text-ink-primary">
                      {pantry.name}
                    </h3>
                  <p className="text-xs font-medium text-ink-muted">{uni?.name}{hostel ? ' · ' + hostel.name : ''}</p>
                  </div>
                  <Badge
                    variant={
                      pantry.status === 'open'
                        ? 'success'
                        : pantry.status === 'maintenance'
                          ? 'warning'
                          : 'danger'
                    }
                  >
                    {pantry.status}
                  </Badge>
                </div>

                <div className="mt-4 space-y-1.5 text-xs text-ink-secondary">
                  <p className="flex items-center gap-1.5">
                    <MapPin className="h-3.5 w-3.5 text-ink-muted" />
                    {pantry.location}
                  </p>
                  <p className="flex items-center gap-1.5">
                    <Clock className="h-3.5 w-3.5 text-ink-muted" />
                    {pantry.operatingHours}
                  </p>
                  {!apiMode && (
                    <p className="text-[11px] text-ink-muted">
                      Attendant: {pantry.attendantName}
                    </p>
                  )}
                </div>
                {apiMode && (
                  <PantryAttendants
                    pantryId={pantry.id}
                    pantryName={pantry.name}
                    attendants={attendants}
                    busy={busyPantryId === pantry.id}
                    onAssign={(id) => void changeAssignment(pantry, id, true)}
                    onUnassign={(id) => void changeAssignment(pantry, id, false)}
                  />
                )}
              </div>

              <div className="mt-5 flex flex-wrap gap-2 border-t border-surface-border pt-4">
                <Button
                  size="sm"
                  onClick={() => setQrModalPantry(pantry)}
                  leftIcon={<QrCode className="h-3.5 w-3.5" />}
                >
                  Generate QR
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setEditingPantry(pantry);
                    setFormOpen(true);
                  }}
                  leftIcon={<Edit2 className="h-3.5 w-3.5" />}
                >
                  Edit
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() =>
                    {
                      const nextStatus = pantry.status === 'open' ? 'closed' : 'open';
                      void updatePantry(pantry.id, { status: nextStatus }).then((ok) => {
                        if (ok) setActionMessage(pantry.name + (nextStatus === 'open' ? ' reopened.' : ' closed.'));
                      });
                    }
                  }
                >
                  {pantry.status === 'open' ? 'Close' : 'Reopen'}
                </Button>
                <button
                  type="button"
                  aria-label={`Delete ${pantry.name}`}
                  onClick={() => {
                    const question = isApiMode()
                      ? 'Deactivate ' + pantry.name + '? Students will no longer see it; its stock and order history are kept.'
                      : 'Delete ' + pantry.name + '? Its inventory and active cart items will also be removed.';
                    if (window.confirm(question)) {
                      void deletePantry(pantry.id).then((ok) => {
                        if (ok) setActionMessage(pantry.name + (isApiMode() ? ' deactivated.' : ' deleted.'));
                      });
                    }
                  }}
                  className="touch-target rounded-lg text-ink-muted hover:bg-status-danger-bg hover:text-status-danger"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            </Card>
          );
        })}
      </div>

      <PantryFormModal
        isOpen={formOpen}
        onClose={() => setFormOpen(false)}
        editingPantry={editingPantry}
        onSave={(data) => {
          if (editingPantry) {
            void updatePantry(editingPantry.id, data).then((ok) => {
              if (ok) setActionMessage(data.name + ' updated.');
            });
          } else {
            void addPantry(data).then((ok) => {
              if (ok) setActionMessage(data.name + ' created.');
            });
          }
        }}
      />

      <Modal
        isOpen={Boolean(qrModalPantry)}
        onClose={() => setQrModalPantry(null)}
        title={qrModalPantry ? `Pantry QR Poster — ${qrModalPantry.name}` : ''}
        subtitle="Print or display this QR code at the physical pantry entrance"
      >
        {qrModalPantry && (
          <div className="flex flex-col items-center space-y-4 text-center">
            <QrCodeView
              value={qrModalPantry.qrValue}
              size={220}
              label={qrModalPantry.code}
            />
            <div>
              <p className="text-sm font-bold text-ink-primary">{qrModalPantry.location}</p>
              <p className="mt-0.5 font-mono text-xs text-ink-muted">
                Payload: {qrModalPantry.qrValue}
              </p>
            </div>
            <Button variant="outline" onClick={() => window.print()}>
              Print Pantry Poster
            </Button>
          </div>
        )}
      </Modal>
    </div>
  );
};
