export type CalculationField = {
  label: string;
  unit: "price" | "amount" | "shares" | "ratio" | "%" | "number";
};

export type CalculationRule = {
  label: string;
  share: number;
  expression: string;
  keys: string[];
  bounds: [number, number] | null;
  unit: "percent" | "currency" | "number" | "ratio";
  rule: string | null;
};

export type CsvCalculationMethods = {
  fields: Record<string, CalculationField>;
  factors: Record<string, CalculationRule[]>;
};

export type CsvCalculationFactor = {
  id: string;
  label: string;
  score: number;
  weight: number;
  contribution: number;
  components?: Array<CalculationRule & { value: number | null; score: number; decision: string | null }>;
};

export type CsvCalculation = {
  listing: string;
  company: string;
  attempt_id: number;
  score: number;
  unrounded_score: number;
  currency: "INR" | "USD";
  input_source: string;
  data_as_of: string | null;
  factors: CsvCalculationFactor[];
  inputs: Record<string, CalculationField & { value: number | null }>;
};
