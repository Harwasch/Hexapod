export interface Sample {
  topic: string;
  ms: number;
  received: number;
  drawn: number;
  pose?: number[];
  provenance?: string;
  version?: number;
}
