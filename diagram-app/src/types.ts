export interface StructureNode {
  id: string;
  type: string;
  label: string;
  start_line: number;
  end_line: number;
  parent: string | null;
  is_external?: boolean;
}

export interface StructureEdge {
  from: string;
  to: string;
  type: "contains" | "calls";
  call_id?: string;
}

export interface ExternalCall {
  name: string;
  line: number;
  caller: string;
  call_id: string;
}

export interface StructureModel {
  is_out_of_date: boolean;
  nodes: StructureNode[];
  edges: StructureEdge[];
  external_calls: ExternalCall[];
}

export interface NotepadWindowInfo {
  handle: number;
  title: string;
}

export type HelperMessage =
  | { type: "status"; message: string }
  | { type: "error"; message: string }
  | {
      type: "model";
      title: string;
      tab_changed: boolean;
      model: StructureModel;
    };
