export type DeviceType = "R" | "C" | "L" | "V" | "I" | "NMOS" | "PMOS" | "GND" | "K";

export interface Layout {
  x: number;
  y: number;
  rot: number;
  mirror: boolean;
}

export interface ModelRef {
  library_id: string;
  model: string;
  entry_id?: string | null;
}

export interface Device {
  id: string;
  type: DeviceType;
  name: string;
  params: Record<string, string>;
  model: ModelRef | null;
  layout: Layout;
  locked: boolean;
  comment: string;
  spice_nodes?: Record<string, string>;
  source_expr?: string | null;
  raw_spice?: string | null;
}

export interface Wire {
  id: string;
  points: number[][];
  width: number;
}

export interface NetLabel {
  id: string;
  text: string;
  x: number;
  y: number;
  rot: number;
}

export interface SimSettings {
  analysis: "op" | "tran" | "ac";
  tran_step: string;
  tran_stop: string;
  tran_start: string;
  ac_dec: number;
  ac_fstart: string;
  ac_fstop: string;
  temperature: number;
  corner: string | null;
  extra_options: string;
}

export interface DeviceArray {
  id: string;
  name: string;
  device_ids: string[];
  collapsed: boolean;
}

export interface CircuitDoc {
  schema_version: number;
  name: string;
  devices: Device[];
  wires: Wire[];
  labels: NetLabel[];
  arrays?: DeviceArray[];
  notes: string;
  sim: SimSettings;
}

export interface PinRef {
  device_id: string;
  device_name: string;
  pin: string;
  x: number;
  y: number;
}

export interface NetInfo {
  id: string;
  name: string;
  spice_name: string;
  is_ground: boolean;
  pins: PinRef[];
  wire_ids: string[];
  label_ids: string[];
}

export interface Diagnostic {
  level: "error" | "warning" | "info";
  code: string;
  message: string;
  device_id?: string | null;
  wire_id?: string | null;
  net_id?: string | null;
}

export interface CircuitView {
  doc: CircuitDoc;
  nets: NetInfo[];
  pin_net: Record<string, string>;
  junctions: number[][];
  diagnostics: Diagnostic[];
  has_errors: boolean;
}

export interface RunSummary {
  run_id: string;
  created: string;
  analysis: string;
  corner: string | null;
  doc_version: number;
  electrical_hash: string;
  status: string;
  is_current: boolean;
  author: string;
}

export interface PendingReview {
  id: string;
  summary: string;
  ops: Record<string, unknown>[];
  created: string;
  author: string;
}

export interface ProjectPayload {
  project: {
    id: string;
    name: string;
    version: number;
    path: string;
    created: string;
    modified: string;
    policy: Record<string, string>;
  };
  doc: CircuitDoc;
  view: CircuitView;
  electrical_hash: string;
  runs: RunSummary[];
  pending_reviews: PendingReview[];
}

export interface ParamSpec {
  label: string;
  default?: string;
  unit?: string;
  required?: boolean;
  kind?: string;
  choices?: string[];
  group?: string;
}

export interface SymbolDef {
  label: string;
  prefix: string;
  pins: [string, number, number, string][];
  shapes: any[];
  params: Record<string, ParamSpec>;
  primary: string | null;
  spice_prefix: string | null;
  terminals: number;
  needs_model?: boolean;
  model_kind?: string;
  is_ground?: boolean;
}

export interface LibraryEntry {
  entry_id: string;
  display: string;
  symbol: string;
  model: string;
  model_kind?: string;
  params?: Record<string, string>;
  note?: string;
}

export interface Library {
  id: string;
  name: string;
  path: string;
  kind: string;
  nature: string;
  nature_label: string;
  nature_note: string;
  source_note: string;
  models: { name: string; type: string; level: string }[];
  subckts: { name: string; ports: string[] }[];
  corners: string[];
  descriptor: {
    name: string;
    corners: { name: string; include: string; section?: string | null; note?: string }[];
    devices: LibraryEntry[];
    nature: string;
    nature_note: string;
  };
}

export interface Series {
  expr: string;
  label: string;
  kind: string;
  device_id?: string | null;
  net_id?: string | null;
  complex: boolean;
  values: number[];
  re?: number[] | null;
  im?: number[] | null;
  phase?: number[] | null;
}

export interface OpData {
  nodes: Record<string, { name: string; v: number }>;
  devices: Record<string, { name: string; i?: number; vgs?: number; vds?: number; vth?: number; gm?: number }>;
}

export interface RunResult {
  run_id: string;
  analysis: string;
  mode: string;
  scale: number[];
  series: Series[];
  doc_version: number;
  doc_hash: string;
  electrical_hash: string;
  corner: string | null;
  temperature: number;
  vectors_expected: number;
  vectors_returned: number;
  op?: OpData;
  is_current?: boolean;
  current_version?: number;
}

export interface Snapshot {
  run_id: string;
  created: string;
  analysis: string;
  corner: string | null;
  doc_version: number;
  doc_hash: string;
  electrical_hash: string;
  temperature: number;
  ngspice_version: string;
  library_files: { name: string; nature: string; nature_note: string; sha256: string }[];
  settings: SimSettings;
  device_count: number;
  net_count: number;
  netlist_hash: string;
}

export interface RunInfo {
  run_id: string;
  status: "queued" | "running" | "done" | "failed" | "cancelled";
  created: string;
  elapsed: number;
  error: string;
  warnings: string[];
  exit_code: number | null;
  snapshot?: Snapshot;
}
