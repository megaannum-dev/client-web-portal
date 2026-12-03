import type { BookAccount } from "@/lib/onboarding/types";

export interface SubscriptionDTO {
  model: string;
  status: string; // raw ModelStatus value from the backend: "live" | "draft"
  accounts: BookAccount[];
}

export interface ClientListItemDTO {
  id: string;
  name: string | null;
  phone: string | null;
  assigned_rm: string | null;
  address: string | null;
  country_of_residence: string | null;
  authorized_person: string | null;
  initiate_method: string | null;
  ib_account: string | null;
  email: string | null;
  subscriptions?: SubscriptionDTO[]; // only populated on the single-client route
  id_type?: string | null;               // NEW (FE-4) — ClientListItemOut widening, §7.1
  id_number?: string | null;             // NEW (FE-4)
  authorized_by_name?: string | null;    // NEW (FE-4) — resolved display name of users.authorized_by
  // Latest daily allocation snapshot, only populated on the single-client route.
  // Decimal fields arrive over JSON as strings (see lib/pm/models.ts's Number()
  // coercion), null when no snapshot covers this client's accounts yet.
  initial_capital?: string | null;
  net_amount_value?: string | null;
  // NEW — "Further Information" fields, write-once-at-onboarding until now,
  // read (and now edited) via GET/PATCH /api/rm/clients/{client_id}.
  occupation?: string | null;
  date_of_birth?: string | null; // date as YYYY-MM-DD, read-only
  anniversary?: string | null; // date as YYYY-MM-DD
  spouse_name?: string | null;
  children?: string | null;
  personal_interests?: string | null;
  communication_preferences?: string | null;
  gift_hospitality_preferences?: string | null;
  relationship_notes?: string | null;
  assigned_rm_uid?: string | null; // raw room-member uids, for the Client Room composer
  asst_rm_uid?: string | null;
}

/** Partial-update body for PATCH /api/rm/clients/{client_id} -- any subset of
 * these 11 fields; omitted keys are left unchanged server-side. Same
 * snake_case field names as ClientListItemDTO since this rides the wire as-is. */
export type ClientPatchReq = Partial<{
  address: string | null;
  country_of_residence: string | null;
  authorized_person: string | null;
  occupation: string | null;
  anniversary: string | null;
  spouse_name: string | null;
  children: string | null;
  personal_interests: string | null;
  communication_preferences: string | null;
  gift_hospitality_preferences: string | null;
  relationship_notes: string | null;
}>;

export interface ClientListDTO {
  items: ClientListItemDTO[];
}

/** UI-facing shape — camelCase, used by client-info/page.tsx + client-info/[id]/page.tsx. */
export interface ClientRow {
  id: string;
  name: string | null;
  phone: string | null;
  assignedRm: string | null;
  address: string | null;
  countryOfResidence: string | null;
  authorizedPerson: string | null;
  initiateMethod: string | null;
  ibAccount: string | null;
  email: string | null;
  subscriptions: SubscriptionDTO[];
  idType: string | null;             // NEW (FE-4)
  idNumber: string | null;           // NEW (FE-4)
  authorizedByName: string | null;   // NEW (FE-4)
  initialCapital: number | null;
  netAmountValue: number | null;
  // NEW -- "Further Information" fields (see ClientListItemDTO above).
  occupation: string | null;
  dateOfBirth: string | null;
  anniversary: string | null;
  spouseName: string | null;
  children: string | null;
  personalInterests: string | null;
  communicationPreferences: string | null;
  giftHospitalityPreferences: string | null;
  relationshipNotes: string | null;
  rmUid: string | null;
  armUid: string | null;
}

export function dtoToRow(d: ClientListItemDTO): ClientRow {
  return {
    id: d.id,
    name: d.name,
    phone: d.phone,
    assignedRm: d.assigned_rm,
    address: d.address,
    countryOfResidence: d.country_of_residence,
    authorizedPerson: d.authorized_person,
    initiateMethod: d.initiate_method,
    ibAccount: d.ib_account,
    email: d.email,
    subscriptions: d.subscriptions ?? [],
    idType: d.id_type ?? null,
    idNumber: d.id_number ?? null,
    authorizedByName: d.authorized_by_name ?? null,
    initialCapital: d.initial_capital != null ? Number(d.initial_capital) : null,
    netAmountValue: d.net_amount_value != null ? Number(d.net_amount_value) : null,
    occupation: d.occupation ?? null,
    dateOfBirth: d.date_of_birth ?? null,
    anniversary: d.anniversary ?? null,
    spouseName: d.spouse_name ?? null,
    children: d.children ?? null,
    personalInterests: d.personal_interests ?? null,
    communicationPreferences: d.communication_preferences ?? null,
    giftHospitalityPreferences: d.gift_hospitality_preferences ?? null,
    relationshipNotes: d.relationship_notes ?? null,
    rmUid: d.assigned_rm_uid ?? null,
    armUid: d.asst_rm_uid ?? null,
  };
}

export const dtoListToRows = (dto: ClientListDTO): ClientRow[] => dto.items.map(dtoToRow);
