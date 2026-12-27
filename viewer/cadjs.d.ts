declare module "cadjs" {
  export type CadDisplayRecord = {
    partId?: unknown;
    partName?: unknown;
  };
  export type CadModel = {
    displayRecords: CadDisplayRecord[];
    bounds: { min: [number, number, number]; max: [number, number, number] };
    root: unknown;
    runtime?: { syncScreenSpaceLineMaterials?: (width: number, height: number) => void };
    update(settings?: unknown): CadModel;
    dispose(): void;
  };
  export const CAD_DISPLAY_MODE: Record<string, string>;
  export function loadSource(input: unknown, options?: unknown): Promise<unknown>;
  export function buildModel(three: unknown, source: unknown, settings?: unknown): CadModel;
  export function applyDisplayRecordTransform(record: unknown): void;
}

declare module "cadjs/lib/viewer/explodedView.js" {
  export function createExplodedViewRecordStates(three: unknown, records: unknown[], bounds: unknown, options?: unknown): unknown[];
  export function applyExplodedViewProgress(three: unknown, states: unknown[], progress?: number): void;
}
