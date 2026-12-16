import type { DraftSchemaWarning } from "./allocationReport";
import bundledSchema from "./allocation_report_v1.0.schema.json";

export type { DraftSchemaWarning };

const WIRE_ONLY_ROOT_FIELDS = new Set([
  "pc",
  "approved_by_name",
  "schemaWarnings",
]);

const SIGN_TIME_FIELDS = new Set([
  "report_id",
  "as_of",
  "approved_by",
  "integrity",
]);

const FIELD_LABELS: Record<string, string> = {
  ib_account: "Account",
  client_ref: "Client Ref",
  model_code: "Model",
  status: "Status",
  change: "Change",
  capital_usd: "Capital",
  account_value_usd: "Value at IB",
  cash_date: "Cash Date",
  mandate_ok: "Mandate",
  permissions: "Permissions",
  effective_from: "Effective From",
  note: "Note",
  capital_total_usd: "Capital Total",
  account_count: "Account Count",
};

const ISO_DATE_TIME_RE =
  /^(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:[Zz]|([+-])(\d{2}):(\d{2}))$/;

const ACCOUNT_PATH_RE =
  /^accounts\[(\d+)\](?:\.([A-Za-z0-9_]+)(?:\[\d+\])?)?$/;
const MODEL_PATH_RE = /^models\[(\d+)\](?:\.([A-Za-z0-9_]+))?$/;

function isValidIsoDateTime(value: string): boolean {
  const match = ISO_DATE_TIME_RE.exec(value);
  if (!match) {
    return false;
  }

  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const hour = Number(match[4]);
  const minute = Number(match[5]);
  const second = Number(match[6]);
  const offsetHour = match[8] !== undefined ? Number(match[8]) : 0;
  const offsetMinute = match[9] !== undefined ? Number(match[9]) : 0;

  if (month < 1 || month > 12) return false;
  const daysInMonth = new Date(Date.UTC(year, month, 0)).getUTCDate();
  if (day < 1 || day > daysInMonth) return false;
  if (hour > 23 || minute > 59 || second > 59) return false;
  if (offsetHour > 23 || offsetMinute > 59) return false;

  return !Number.isNaN(Date.parse(value));
}

function deepEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) {
    return true;
  }
  if (
    typeof a !== "object" ||
    a === null ||
    typeof b !== "object" ||
    b === null
  ) {
    return false;
  }
  if (Array.isArray(a) !== Array.isArray(b)) {
    return false;
  }
  if (Array.isArray(a) && Array.isArray(b)) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
      if (!deepEqual(a[i], b[i])) return false;
    }
    return true;
  }
  const objA = a as Record<string, unknown>;
  const objB = b as Record<string, unknown>;
  const keysA = Object.keys(objA);
  const keysB = Object.keys(objB);
  if (keysA.length !== keysB.length) return false;
  for (const key of keysA) {
    if (!Object.prototype.hasOwnProperty.call(objB, key)) return false;
    if (!deepEqual(objA[key], objB[key])) return false;
  }
  return true;
}

function joinProp(base: string, prop: string): string {
  return base ? `${base}.${prop}` : prop;
}

function joinIndex(base: string, index: number): string {
  return `${base}[${index}]`;
}

function matchesSchemaType(value: unknown, expectedType: string): boolean {
  switch (expectedType) {
    case "object":
      return typeof value === "object" && value !== null && !Array.isArray(value);
    case "array":
      return Array.isArray(value);
    case "string":
      return typeof value === "string";
    case "number":
      return typeof value === "number" && Number.isFinite(value);
    case "integer":
      return typeof value === "number" && Number.isInteger(value);
    case "boolean":
      return typeof value === "boolean";
    default:
      return true;
  }
}

function validateNode(
  value: unknown,
  nodeSchema: Record<string, unknown>,
  currentPath: string,
  warnings: DraftSchemaWarning[]
): void {
  const pathLabel = currentPath || "$";

  if (typeof nodeSchema.type === "string") {
    if (!matchesSchemaType(value, nodeSchema.type)) {
      warnings.push({
        path: pathLabel,
        message: `Expected type "${nodeSchema.type}"`,
      });
      return;
    }
  }

  if ("const" in nodeSchema) {
    if (!deepEqual(value, nodeSchema.const)) {
      warnings.push({
        path: pathLabel,
        message: `Must equal ${JSON.stringify(nodeSchema.const)}`,
      });
    }
  }

  if (Array.isArray(nodeSchema.enum)) {
    const matched = nodeSchema.enum.some((candidate) =>
      deepEqual(value, candidate)
    );
    if (!matched) {
      warnings.push({
        path: pathLabel,
        message: `Must be one of: ${nodeSchema.enum
          .map((item) => JSON.stringify(item))
          .join(", ")}`,
      });
    }
  }

  if (typeof value === "object" && value !== null && !Array.isArray(value)) {
    const obj = value as Record<string, unknown>;
    const isRoot = currentPath === "";
    const propsSchema =
      typeof nodeSchema.properties === "object" && nodeSchema.properties !== null
        ? (nodeSchema.properties as Record<string, Record<string, unknown>>)
        : {};

    if (Array.isArray(nodeSchema.required)) {
      for (const reqKey of nodeSchema.required) {
        if (typeof reqKey !== "string") continue;
        if (isRoot && SIGN_TIME_FIELDS.has(reqKey) && obj[reqKey] === undefined) {
          continue;
        }
        if (!(reqKey in obj) || obj[reqKey] === undefined) {
          warnings.push({
            path: joinProp(currentPath, reqKey),
            message: `Missing required property "${reqKey}"`,
          });
        }
      }
    }

    if (nodeSchema.additionalProperties === false) {
      for (const [key, propVal] of Object.entries(obj)) {
        if (propVal === undefined) continue;
        if (isRoot && WIRE_ONLY_ROOT_FIELDS.has(key)) continue;
        if (!Object.prototype.hasOwnProperty.call(propsSchema, key)) {
          warnings.push({
            path: joinProp(currentPath, key),
            message: `Unexpected property "${key}"`,
          });
        }
      }
    }

    for (const [propKey, propSchema] of Object.entries(propsSchema)) {
      const propVal = obj[propKey];
      if (propVal === undefined) continue;
      validateNode(
        propVal,
        propSchema,
        joinProp(currentPath, propKey),
        warnings
      );
    }
  }

  if (Array.isArray(value)) {
    if (
      typeof nodeSchema.minItems === "number" &&
      value.length < nodeSchema.minItems
    ) {
      warnings.push({
        path: pathLabel,
        message: `Must contain at least ${nodeSchema.minItems} item(s)`,
      });
    }

    if (nodeSchema.uniqueItems === true) {
      let hasDuplicate = false;
      for (let i = 0; i < value.length && !hasDuplicate; i++) {
        for (let j = i + 1; j < value.length; j++) {
          if (deepEqual(value[i], value[j])) {
            hasDuplicate = true;
            break;
          }
        }
      }
      if (hasDuplicate) {
        warnings.push({
          path: pathLabel,
          message: "Array items must be unique",
        });
      }
    }

    if (
      typeof nodeSchema.items === "object" &&
      nodeSchema.items !== null &&
      !Array.isArray(nodeSchema.items)
    ) {
      const itemSchema = nodeSchema.items as Record<string, unknown>;
      for (let i = 0; i < value.length; i++) {
        validateNode(value[i], itemSchema, joinIndex(currentPath, i), warnings);
      }
    }
  }

  if (typeof value === "string") {
    if (
      typeof nodeSchema.maxLength === "number" &&
      [...value].length > nodeSchema.maxLength
    ) {
      warnings.push({
        path: pathLabel,
        message: `Must be at most ${nodeSchema.maxLength} characters`,
      });
    }

    if (typeof nodeSchema.pattern === "string") {
      const regex = new RegExp(nodeSchema.pattern);
      if (!regex.test(value)) {
        warnings.push({
          path: pathLabel,
          message: `Must match pattern ${nodeSchema.pattern}`,
        });
      }
    }

    if (nodeSchema.format === "date-time" && !isValidIsoDateTime(value)) {
      warnings.push({
        path: pathLabel,
        message: "Must be a valid ISO 8601 date-time with timezone offset",
      });
    }
  }

  if (typeof value === "number" && Number.isFinite(value)) {
    if (
      typeof nodeSchema.minimum === "number" &&
      value < nodeSchema.minimum
    ) {
      warnings.push({
        path: pathLabel,
        message: `Must be >= ${nodeSchema.minimum}`,
      });
    }
  }
}

function getAccountLabel(
  draft: Record<string, unknown>,
  accountIndex: number
): string {
  if (!Array.isArray(draft.accounts)) {
    return `Row ${accountIndex + 1}`;
  }
  const raw = draft.accounts[accountIndex];
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    return `Row ${accountIndex + 1}`;
  }
  const ibAccount = (raw as Record<string, unknown>).ib_account;
  return typeof ibAccount === "string" && ibAccount.trim() !== ""
    ? ibAccount.trim()
    : `Row ${accountIndex + 1}`;
}

function getModelLabel(
  draft: Record<string, unknown>,
  modelIndex: number
): string {
  if (!Array.isArray(draft.models)) {
    return String(modelIndex + 1);
  }
  const raw = draft.models[modelIndex];
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    return String(modelIndex + 1);
  }
  const modelCode = (raw as Record<string, unknown>).model_code;
  return typeof modelCode === "string" && modelCode.trim() !== ""
    ? modelCode.trim()
    : String(modelIndex + 1);
}

function enrichWarning(
  warning: DraftSchemaWarning,
  draft: Record<string, unknown>
): DraftSchemaWarning {
  const accountMatch = ACCOUNT_PATH_RE.exec(warning.path);
  if (accountMatch) {
    const accountIndex = Number(accountMatch[1]);
    const field = accountMatch[2];
    const acctLabel = getAccountLabel(draft, accountIndex);
    if (field) {
      const fieldLabel = FIELD_LABELS[field] ?? field;
      return {
        ...warning,
        accountIndex,
        field,
        refLabel: `${acctLabel} · ${fieldLabel}`,
      };
    }
    return {
      ...warning,
      accountIndex,
      refLabel: acctLabel,
    };
  }

  if (warning.path === "models") {
    return {
      ...warning,
      refLabel: "Model Allocation",
    };
  }

  const modelMatch = MODEL_PATH_RE.exec(warning.path);
  if (modelMatch) {
    const modelIndex = Number(modelMatch[1]);
    const field = modelMatch[2];
    const modelLabel = getModelLabel(draft, modelIndex);
    if (field) {
      const fieldLabel = FIELD_LABELS[field] ?? field;
      return {
        ...warning,
        field,
        refLabel: `Model ${modelLabel} · ${fieldLabel}`,
      };
    }
    return {
      ...warning,
      refLabel: `Model ${modelLabel}`,
    };
  }

  if (warning.path === "accounts") {
    return {
      ...warning,
      refLabel: "Accounts",
    };
  }

  if (warning.path === "$") {
    return {
      ...warning,
      refLabel: "Report",
    };
  }

  return {
    ...warning,
    field: warning.path,
    refLabel: FIELD_LABELS[warning.path] ?? warning.path,
  };
}

export function validateAllocationDraftCore(
  draft: Record<string, unknown>,
  schema: Record<string, unknown> = bundledSchema as Record<string, unknown>
): DraftSchemaWarning[] {
  const rawWarnings: DraftSchemaWarning[] = [];
  validateNode(draft, schema, "", rawWarnings);

  const warnings = rawWarnings.map((w) => enrichWarning(w, draft));

  if (Array.isArray(draft.accounts)) {
    const modelCodes = Array.isArray(draft.models)
      ? new Set(
          draft.models
            .filter(
              (m): m is Record<string, unknown> =>
                typeof m === "object" && m !== null && !Array.isArray(m)
            )
            .map((m) => m.model_code)
            .filter((c): c is string => typeof c === "string")
        )
      : null;

    const existingPaths = new Set(warnings.map((w) => w.path));

    for (let i = 0; i < draft.accounts.length; i++) {
      const rawAcct = draft.accounts[i];
      if (
        typeof rawAcct !== "object" ||
        rawAcct === null ||
        Array.isArray(rawAcct)
      ) {
        continue;
      }
      const acct = rawAcct as Record<string, unknown>;
      const acctLabel = getAccountLabel(draft, i);

      if (acct.mandate_ok === false) {
        warnings.push({
          path: `accounts[${i}].mandate_ok`,
          accountIndex: i,
          field: "mandate_ok",
          refLabel: `${acctLabel} · ${FIELD_LABELS.mandate_ok}`,
          message:
            "Discretionary mandate is missing — verify signed mandate before approval.",
        });
      }

      const modelCodePath = `accounts[${i}].model_code`;
      if (
        modelCodes !== null &&
        typeof acct.model_code === "string" &&
        !modelCodes.has(acct.model_code) &&
        !existingPaths.has(modelCodePath)
      ) {
        warnings.push({
          path: modelCodePath,
          accountIndex: i,
          field: "model_code",
          refLabel: `${acctLabel} · ${FIELD_LABELS.model_code}`,
          message: `Model "${acct.model_code || "(none)"}" is not in the Model Allocation section.`,
        });
      }
    }
  }

  return warnings;
}
