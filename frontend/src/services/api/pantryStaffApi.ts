/**
 * Assigning pantry managers and attendants to pantries (API mode).
 * Admins assign anyone; a pantry manager assigns attendants at their own pantries.
 */
import { api } from '@/services/apiClient';
import { toApiId, toId } from '@/services/api/backend2Api';

export type PantryStaffRole = 'pantry_manager' | 'attendant';

interface StaffDto {
  user_id: number;
  name: string;
  email: string;
  role: PantryStaffRole;
  is_active: boolean;
  pantries: { pantry_id: number; code: string; name: string }[];
}

export interface PantryStaffMember {
  id: string;
  name: string;
  email: string;
  role: PantryStaffRole;
  isActive: boolean;
  pantryIds: string[];
}

function toStaff(dto: StaffDto): PantryStaffMember {
  return {
    id: toId(dto.user_id),
    name: dto.name,
    email: dto.email,
    role: dto.role,
    isActive: dto.is_active,
    pantryIds: dto.pantries.map((p) => toId(p.pantry_id)),
  };
}

const path = (userId: string, pantryId: string) =>
  `/admin/pantry-staff/${toApiId(userId)}/pantries/${toApiId(pantryId)}`;

export const pantryStaffApi = {
  async list(): Promise<PantryStaffMember[]> {
    return (await api.get<StaffDto[]>('/admin/pantry-staff')).map(toStaff);
  },
  async assign(userId: string, pantryId: string): Promise<PantryStaffMember> {
    return toStaff(await api.put<StaffDto>(path(userId, pantryId)));
  },
  async unassign(userId: string, pantryId: string): Promise<PantryStaffMember> {
    return toStaff(await api.delete<StaffDto>(path(userId, pantryId)));
  },
};
