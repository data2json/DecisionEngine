/**
 * Typed TypeScript client for DecisionEngine REST API.
 */

export interface DecisionRequest {
  state: string | Record<string, unknown>;
  questions: Record<string, unknown>;
  images?: string[];
}

export interface DecisionResponse {
  model: string;
  decisions: Record<string, unknown>;
  probabilities: Record<string, Record<string, number>>;
  log_odds?: Record<string, Record<string, number>>;
  timing?: Record<string, number>;
  calibration?: Record<string, unknown>;
}

export interface RecalibrateResponse {
  num_fields: number;
  current_temperature: number;
  fitted_temperature: number;
  before: { nll: number; brier: number; ece: number };
  after: { nll: number; brier: number; ece: number };
  applied_model?: string | null;
}

export class DecisionEngineClient {
  private readonly baseUrl: string;
  private readonly apiKey?: string;

  constructor(baseUrl = "http://localhost:8000", apiKey?: string) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.apiKey = apiKey;
  }

  private async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (this.apiKey) headers["X-API-Key"] = this.apiKey;

    const res = await fetch(`${this.baseUrl}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      throw new Error(`DecisionEngine ${method} ${path} failed (${res.status}): ${await res.text()}`);
    }
    return (await res.json()) as T;
  }

  health(): Promise<{ status: string; model_ready: boolean }> {
    return this.request("GET", "/health");
  }

  predict(req: DecisionRequest): Promise<DecisionResponse> {
    return this.request("POST", "/predict", req);
  }

  runPipeline(name: string, state: string | Record<string, unknown>): Promise<Record<string, unknown>> {
    return this.request("POST", `/pipelines/${encodeURIComponent(name)}/run`, { state });
  }

  recalibrate(applyToActiveModel = false, datasetName?: string): Promise<RecalibrateResponse> {
    return this.request("POST", "/eval/recalibrate", {
      dataset_name: datasetName ?? null,
      apply_to_active_model: applyToActiveModel,
    });
  }
}
