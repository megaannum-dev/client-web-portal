/** Account-allocation panel. Mirrors GET /api/mobo/account-allocations. */

export interface AllocPairDTO {
  order_ref: string;
  ib_account: string;
  quantity: number | null;
  avg_price: number | null;
  commission_usd: number | null;
  client_ref: string | null;
  model_code: string | null;
  broken: boolean;
  pc_quantity: number | null;
  ib_quantity: number | null;
}

export interface AccountAllocationsDTO {
  day: string;
  split_differs: number;
  orders: number;
  quantity_filled: number;
  client_accounts: number;
  pairs: AllocPairDTO[];
}
