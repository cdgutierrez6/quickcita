import type { Metadata } from "next";

import { describeError } from "@/lib/error-messages";
import { serverFetch } from "@/lib/server-api";
import type { ServiceResponse, StaffResponse } from "@/lib/types";

import { StaffClient } from "./StaffClient";

export const metadata: Metadata = { title: "Profesionales — QuickCita" };

export default async function StaffPage() {
  let staff: StaffResponse[] = [];
  let activeServices: ServiceResponse[] = [];
  let loadError: string | null = null;

  try {
    // En paralelo: son dos lecturas independientes del mismo negocio.
    [staff, activeServices] = await Promise.all([
      serverFetch<StaffResponse[]>("/api/v1/staff"),
      serverFetch<ServiceResponse[]>("/api/v1/services?include_inactive=false"),
    ]);
  } catch (err) {
    loadError = describeError(err);
  }

  return (
    <StaffClient initialStaff={staff} activeServices={activeServices} loadError={loadError} />
  );
}
