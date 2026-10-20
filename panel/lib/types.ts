/**
 * Tipos TypeScript espejo de los schemas Pydantic reales del backend
 * (ver `interfaces/http/admin/schemas.py` y cada `*_router.py` del repo
 * raíz). Una sola fuente de verdad por tipo — si el contrato del backend
 * cambia, este archivo es el único que debe cambiar en el panel.
 */

export interface ServiceResponse {
  id: string;
  name: string;
  duration_minutes: number;
  price_cents: number;
  cal_com_event_type_id: string | null;
  is_active: boolean;
}

export interface StaffResponse {
  id: string;
  full_name: string;
  cal_com_user_id: string | null;
  is_active: boolean;
}

export interface AppointmentResponse {
  id: string;
  staff_id: string;
  customer_id: string;
  service_id: string;
  starts_at: string;
  ends_at: string;
  status: AppointmentStatus;
  cal_com_booking_uid: string | null;
}

export type AppointmentStatus =
  | "pending_provider"
  | "confirmed"
  | "cancelled"
  | "completed"
  | "no_show"
  | "failed";

export const APPOINTMENT_STATUSES: AppointmentStatus[] = [
  "pending_provider",
  "confirmed",
  "cancelled",
  "completed",
  "no_show",
  "failed",
];

export interface AppointmentListResponse {
  items: AppointmentResponse[];
  next_cursor: string | null;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface LoginResponse {
  business_id: string;
  business_name: string;
}

export interface MeResponse {
  business_id: string;
  business_name: string;
  owner_contact_email: string | null;
}

export interface PasswordResetRequestRequest {
  email: string;
}

export interface PasswordResetConfirmRequest {
  token: string;
  new_password: string;
}

export interface ReminderSettingsResponse {
  reminders_24h_enabled: boolean;
  reminders_2h_enabled: boolean;
}

export interface UpdateReminderSettingsRequest {
  reminders_24h_enabled?: boolean;
  reminders_2h_enabled?: boolean;
}

export interface CreateServiceRequest {
  name: string;
  duration_minutes: number;
  price_cents?: number | null;
}

export interface UpdateServiceRequest {
  name?: string;
  duration_minutes?: number;
  price_cents?: number | null;
  is_active?: boolean;
}

export interface CreateStaffRequest {
  full_name: string;
  cal_com_user_id?: string | null;
}

export interface UpdateStaffRequest {
  full_name?: string;
  cal_com_user_id?: string | null;
  is_active?: boolean;
}

export interface ReplaceStaffServicesRequest {
  service_ids: string[];
}
