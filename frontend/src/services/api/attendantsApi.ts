/** Assigning attendants to pantries (admins and pantry managers, API mode). */
import { api } from '@/services/apiClient';
import { toApiId, toId } from '@/services/api/backend2Api';

interface AttendantDto {
  user_id: number;
  name: string;
  email: string;
  is_active: boolean;
  pantries: { pantry_id: number; code: string; name: string }[];
}

export interface PantryAttendant {
  id: string;
  name: string;
  email: string;
  isActive: boolean;
  pantryIds: string[];
}

function toAttendant(dto: AttendantDto): PantryAttendant {
  return {
    id: toId(dto.user_id),
    name: dto.name,
    email: dto.email,
    isActive: dto.is_active,
    pantryIds: dto.pantries.map((p) => toId(p.pantry_id)),
  };
}

const path = (attendantId: string, pantryId: string) =>
  `/admin/attendants/${toApiId(attendantId)}/pantries/${toApiId(pantryId)}`;

export const attendantsApi = {
  async list(): Promise<PantryAttendant[]> {
    return (await api.get<AttendantDto[]>('/admin/attendants')).map(toAttendant);
  },
  async assign(attendantId: string, pantryId: string): Promise<PantryAttendant> {
    return toAttendant(await api.put<AttendantDto>(path(attendantId, pantryId)));
  },
  async unassign(attendantId: string, pantryId: string): Promise<PantryAttendant> {
    return toAttendant(await api.delete<AttendantDto>(path(attendantId, pantryId)));
  },
};
