import fs from "node:fs";
import path from "node:path";
import { describe, expect, it, vi } from "vitest";
import {
  loadAllocationSchema,
  validateAllocationDraft,
} from "@/lib/pm/validateAllocationDraft";

function makeValidUnsignedDraft(): Record<string, unknown> {
  return {
    schema_version: "1.0",
    report_type: "allocation_report",
    sequence: 1,
    trade_date: "2026-12-14",
    fa_master: "F9999999",
    prepared_by: "crm",
    models: [
      {
        model_code: "GROWTH1",
        capital_total_usd: 250000,
        account_count: 1,
      },
    ],
    accounts: [
      {
        ib_account: "U1234567",
        client_ref: "CLI-001",
        model_code: "GROWTH1",
        capital_usd: 250000,
        account_value_usd: 255000,
        status: "active",
        effective_from: "2026-12-01",
        permissions: ["stocks", "options"],
        mandate_ok: true,
        change: "none",
      },
    ],
  };
}

describe("validateAllocationDraft", () => {
  it("keeps bundled schema and loadAllocationSchema() in parity with api-backend schema", () => {
    const backendSchemaPath = path.resolve(
      process.cwd(),
      "../api-backend/app/core/schemas/allocation_report_v1.0.schema.json"
    );
    const bundledSchemaPath = path.resolve(
      process.cwd(),
      "lib/pm/allocation_report_v1.0.schema.json"
    );

    const backendSchema = JSON.parse(
      fs.readFileSync(backendSchemaPath, "utf8")
    ) as Record<string, unknown>;
    const bundledSchema = JSON.parse(
      fs.readFileSync(bundledSchemaPath, "utf8")
    ) as Record<string, unknown>;

    expect(bundledSchema).toEqual(backendSchema);
    expect(loadAllocationSchema()).toEqual(backendSchema);

    const existsSpy = vi.spyOn(fs, "existsSync").mockReturnValueOnce(false);
    expect(loadAllocationSchema()).toEqual(bundledSchema);
    existsSpy.mockRestore();
  });

  it("returns zero warnings for a valid live unsigned draft with sign-time and optional fields omitted or undefined", () => {
    const omittedDraft = makeValidUnsignedDraft();
    expect(validateAllocationDraft(omittedDraft)).toEqual([]);

    const undefinedFieldsDraft: Record<string, unknown> = {
      ...makeValidUnsignedDraft(),
      report_id: undefined,
      as_of: undefined,
      approved_by: undefined,
      integrity: undefined,
      accounts: [
        {
          ...(makeValidUnsignedDraft().accounts as Record<string, unknown>[])[0],
          note: undefined,
          cash_date: undefined,
        },
      ],
    };
    expect(validateAllocationDraft(undefinedFieldsDraft)).toEqual([]);
  });

  it("flags missing non-sign-time required fields with their exact paths", () => {
    const missingRootDraft = makeValidUnsignedDraft();
    delete missingRootDraft.fa_master;
    const rootWarnings = validateAllocationDraft(missingRootDraft);
    expect(rootWarnings.some((w) => w.path === "fa_master")).toBe(true);

    const missingAccountFieldDraft = makeValidUnsignedDraft();
    const accounts = missingAccountFieldDraft.accounts as Record<
      string,
      unknown
    >[];
    delete accounts[0].client_ref;
    const accountWarnings = validateAllocationDraft(missingAccountFieldDraft);
    expect(
      accountWarnings.some((w) => w.path === "accounts[0].client_ref")
    ).toBe(true);
  });

  it("validates sign-time fields when present and flags invalid values", () => {
    const invalidSignTimeDraft: Record<string, unknown> = {
      ...makeValidUnsignedDraft(),
      report_id: "not-a-uuid",
      approved_by: "x",
      as_of: "not-a-datetime",
      integrity: {
        body_sha256: "a".repeat(64),
        key_id: "crm-key-1",
      },
    };

    const warnings = validateAllocationDraft(invalidSignTimeDraft);
    const paths = warnings.map((w) => w.path);
    expect(paths).toContain("report_id");
    expect(paths).toContain("approved_by");
    expect(paths).toContain("as_of");
    expect(paths).toContain("integrity.signature");

    const validSignedDraft: Record<string, unknown> = {
      ...makeValidUnsignedDraft(),
      report_id: "123e4567-e89b-12d3-a456-426614174000",
      approved_by: "pm.approver",
      as_of: "2026-12-14T09:30:00+08:00",
      integrity: {
        body_sha256: "a".repeat(64),
        key_id: "crm-key-1",
        signature: "base64sig==",
      },
    };
    expect(validateAllocationDraft(validSignedDraft)).toEqual([]);
  });

  it("ignores root wire-only fields (pc, approved_by_name, schemaWarnings) on SnapshotView objects while flagging genuinely unknown properties", () => {
    const withWireFields: Record<string, unknown> = {
      ...makeValidUnsignedDraft(),
      pc: {
        status: "accepted",
        errors: [],
        warnings: [],
        checkedAt: "2026-12-14T10:00:00Z",
      },
      approved_by_name: "Dana Okafor",
      schemaWarnings: [
        { path: "accounts[0].cash_date", message: "Example warning" },
      ],
    };
    expect(validateAllocationDraft(withWireFields)).toEqual([]);

    const withRootExtra: Record<string, unknown> = {
      ...makeValidUnsignedDraft(),
      foo: 1,
    };
    const rootExtraWarnings = validateAllocationDraft(withRootExtra);
    expect(rootExtraWarnings.some((w) => w.path === "foo")).toBe(true);

    const withAccountExtra = makeValidUnsignedDraft();
    (withAccountExtra.accounts as Record<string, unknown>[])[0].extra = true;
    const accountExtraWarnings = validateAllocationDraft(withAccountExtra);
    expect(
      accountExtraWarnings.some((w) => w.path === "accounts[0].extra")
    ).toBe(true);
  });

  it("flags empty models array against minItems: 1", () => {
    const emptyModelsDraft: Record<string, unknown> = {
      ...makeValidUnsignedDraft(),
      models: [],
    };
    const warnings = validateAllocationDraft(emptyModelsDraft);
    expect(warnings.some((w) => w.path === "models")).toBe(true);
  });

  it("flags pattern, minimum, maxLength, enum, uniqueItems, integer, and null type violations on models and accounts", () => {
    const cases: Array<{
      mutate: (draft: Record<string, unknown>) => void;
      expectedPath: string;
    }> = [
      {
        mutate: (d) => {
          (d.models as Record<string, unknown>[])[0].model_code = "bad_code";
        },
        expectedPath: "models[0].model_code",
      },
      {
        mutate: (d) => {
          (d.models as Record<string, unknown>[])[0].account_count = 1.5;
        },
        expectedPath: "models[0].account_count",
      },
      {
        mutate: (d) => {
          (d.accounts as Record<string, unknown>[])[0].ib_account = "BAD";
        },
        expectedPath: "accounts[0].ib_account",
      },
      {
        mutate: (d) => {
          (d.accounts as Record<string, unknown>[])[0].client_ref = "";
        },
        expectedPath: "accounts[0].client_ref",
      },
      {
        mutate: (d) => {
          (d.accounts as Record<string, unknown>[])[0].capital_usd = -10;
        },
        expectedPath: "accounts[0].capital_usd",
      },
      {
        mutate: (d) => {
          (d.accounts as Record<string, unknown>[])[0].permissions = [
            "stocks",
            "stocks",
          ];
        },
        expectedPath: "accounts[0].permissions",
      },
      {
        mutate: (d) => {
          (d.accounts as Record<string, unknown>[])[0].permissions = ["crypto"];
        },
        expectedPath: "accounts[0].permissions[0]",
      },
      {
        mutate: (d) => {
          (d.accounts as Record<string, unknown>[])[0].permissions = [
            "stocks",
            "crypto",
          ];
        },
        expectedPath: "accounts[0].permissions[1]",
      },
      {
        mutate: (d) => {
          d.schema_version = "2.0";
        },
        expectedPath: "schema_version",
      },
      {
        mutate: (d) => {
          (d.accounts as Record<string, unknown>[])[0].note = "x".repeat(201);
        },
        expectedPath: "accounts[0].note",
      },
      {
        mutate: (d) => {
          (d.accounts as Record<string, unknown>[])[0].cash_date = "12/14/2026";
        },
        expectedPath: "accounts[0].cash_date",
      },
      {
        mutate: (d) => {
          (d.accounts as Record<string, unknown>[])[0].cash_date =
            null as unknown as string;
        },
        expectedPath: "accounts[0].cash_date",
      },
    ];

    for (const { mutate, expectedPath } of cases) {
      const draft = makeValidUnsignedDraft();
      mutate(draft);
      const warnings = validateAllocationDraft(draft);
      expect(
        warnings.some((w) => w.path === expectedPath && w.message.length > 0),
        `Expected warning for path "${expectedPath}", got: ${JSON.stringify(warnings)}`
      ).toBe(true);
    }
  });
});
